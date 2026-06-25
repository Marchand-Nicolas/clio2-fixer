#!/usr/bin/env python3
"""
Read diagnostic trouble codes through an ELM327 adapter.

The script first asks the vehicle with standard OBD-II DTC services:

  03  current emission-related DTCs
  07  pending DTCs
  0A  permanent DTCs

On a Clio 2, the engine ECU is usually reachable through ISO 9141-2 or
ISO 14230-4/KWP2000. Some LPG/GPL ECUs are not exposed through generic
OBD-II; when that happens this script still prints the raw ELM327 answers so
the protocol/header can be adjusted without guessing.
"""

from __future__ import annotations

import argparse
import glob
import json
import re
import sys
import time
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

try:
    import serial
except ImportError as exc:  # pragma: no cover - only hit on missing dependency
    raise SystemExit("pyserial is required: python3 -m pip install pyserial") from exc


DEFAULT_BAUD_RATES = (38400, 9600, 115200, 57600)
DEFAULT_PROTOCOLS = (
    ("0", "automatic"),
    ("3", "ISO 9141-2"),
    ("4", "ISO 14230-4 KWP 5-baud init"),
    ("5", "ISO 14230-4 KWP fast init"),
)

DTC_SERVICES = {
    "03": "stored",
    "07": "pending",
    "0A": "permanent",
}


@dataclass
class CommandResult:
    command: str
    lines: List[str]


@dataclass
class ProbeResult:
    port: str
    baud: int
    protocol_id: str
    protocol_name: str
    elm_version: str = ""
    vehicle_protocol: str = ""
    battery_voltage: str = ""
    headers_enabled: bool = False
    ecu_sources: List[str] = field(default_factory=list)
    support_raw: List[str] = field(default_factory=list)
    monitor_status_raw: List[str] = field(default_factory=list)
    monitor_status: Dict[str, Dict[str, object]] = field(default_factory=dict)
    raw: Dict[str, List[str]] = field(default_factory=dict)
    renault_kwp_raw: Dict[str, Dict[str, List[str]]] = field(default_factory=dict)
    renault_kwp_dtcs: Dict[str, List[Dict[str, str]]] = field(default_factory=dict)
    dtcs: Dict[str, List[str]] = field(default_factory=lambda: {v: [] for v in DTC_SERVICES.values()})
    negative_responses: Dict[str, List[str]] = field(default_factory=dict)

    def all_codes(self) -> List[str]:
        seen = set()
        out: List[str] = []
        for codes in self.dtcs.values():
            for code in codes:
                if code not in seen:
                    seen.add(code)
                    out.append(code)
        return out

    def read_success(self) -> bool:
        line_groups = [self.support_raw, self.monitor_status_raw, *self.raw.values()]
        for lines in line_groups:
            for line in lines:
                bytes_ = diagnostic_bytes_from_line(line)
                if any(byte in (0x41, 0x43, 0x47, 0x4A) for byte in bytes_):
                    return True
        if self.renault_kwp_dtcs:
            return True
        return False

    def all_renault_codes(self) -> List[str]:
        seen = set()
        codes: List[str] = []
        for entries in self.renault_kwp_dtcs.values():
            for entry in entries:
                code = entry["code"]
                if code not in seen:
                    seen.add(code)
                    codes.append(code)
        return codes


def find_candidate_ports() -> List[str]:
    patterns = (
        "/dev/cu.usbserial*",
        "/dev/cu.wchusbserial*",
        "/dev/cu.SLAB_USBtoUART*",
        "/dev/cu.usbmodem*",
        "/dev/ttyUSB*",
        "/dev/ttyACM*",
    )
    ports: List[str] = []
    for pattern in patterns:
        ports.extend(glob.glob(pattern))
    return sorted(dict.fromkeys(ports))


def parse_baud_rates(value: Optional[str]) -> Sequence[int]:
    if not value:
        return DEFAULT_BAUD_RATES
    return [int(part.strip()) for part in value.split(",") if part.strip()]


def parse_protocols(value: Optional[str]) -> Sequence[Tuple[str, str]]:
    if not value:
        return DEFAULT_PROTOCOLS
    protocols = []
    known = dict(DEFAULT_PROTOCOLS)
    for part in value.split(","):
        pid = part.strip()
        if pid:
            protocols.append((pid, known.get(pid, f"ELM protocol {pid}")))
    return protocols


def parse_csv(value: Optional[str]) -> List[str]:
    if not value:
        return []
    return [part.strip() for part in value.split(",") if part.strip()]


def normalize_hex_byte(value: str) -> str:
    stripped = value.strip().upper()
    if stripped.startswith("0X"):
        stripped = stripped[2:]
    normalized = normalize_for_compare(stripped)
    if len(normalized) != 2 or not all(ch in "0123456789ABCDEF" for ch in normalized):
        raise ValueError(f"Expected one hex byte, got {value!r}")
    return normalized


class Elm327:
    def __init__(self, port: str, baud: int, timeout: float, verbose: bool = False):
        self.port = port
        self.baud = baud
        self.verbose = verbose
        self.ser = serial.Serial(
            port=port,
            baudrate=baud,
            timeout=0.08,
            write_timeout=1.0,
            dsrdtr=False,
            rtscts=False,
        )
        self.read_timeout = timeout

    def close(self) -> None:
        self.ser.close()

    def _read_until_prompt(self, timeout: Optional[float] = None) -> str:
        deadline = time.monotonic() + (timeout if timeout is not None else self.read_timeout)
        chunks: List[bytes] = []
        while time.monotonic() < deadline:
            chunk = self.ser.read(256)
            if chunk:
                chunks.append(chunk)
                if b">" in chunk:
                    break
            else:
                time.sleep(0.02)
        return b"".join(chunks).decode("ascii", errors="replace")

    def command(self, command: str, delay: float = 0.05, timeout: Optional[float] = None) -> CommandResult:
        self.ser.reset_input_buffer()
        self.ser.write((command.strip() + "\r").encode("ascii"))
        self.ser.flush()
        time.sleep(delay)
        raw = self._read_until_prompt(timeout)
        lines = clean_response_lines(raw, command)
        if self.verbose:
            print(f">>> {command}")
            for line in lines:
                print(f"<<< {line}")
        return CommandResult(command=command, lines=lines)


def clean_response_lines(raw: str, command: str) -> List[str]:
    text = raw.replace("\r", "\n").replace(">", "\n")
    lines: List[str] = []
    command_norm = normalize_for_compare(command)
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        if normalize_for_compare(line) == command_norm:
            continue
        if line.upper() == "SEARCHING...":
            continue
        lines.append(line)
    return lines


def normalize_for_compare(value: str) -> str:
    return re.sub(r"[^A-Fa-f0-9]", "", value).upper()


def has_prompt_or_elm(lines: Iterable[str]) -> bool:
    return any("ELM" in line.upper() or line.upper() == "OK" for line in lines)


def hex_bytes_from_line(line: str) -> List[int]:
    return [int(match, 16) for match in re.findall(r"(?<![A-Fa-f0-9])([A-Fa-f0-9]{2})(?![A-Fa-f0-9])", line)]


def diagnostic_bytes_from_line(line: str) -> List[int]:
    bytes_ = hex_bytes_from_line(line)
    if len(bytes_) >= 5 and bytes_[0] & 0xF0 == 0x80:
        # KWP/ISO 14230 physical responses with ATH1 look like:
        #   87 F1 7A 43 00 00 00 00 00 00 35
        # where 0x87 means seven diagnostic bytes follow the 3-byte
        # header, and the final byte is the KWP checksum.
        length = bytes_[0] & 0x3F
        end = 3 + length
        if length and len(bytes_) >= end + 1:
            return bytes_[3:end]
    return bytes_


def kwp_source_from_line(line: str) -> Optional[str]:
    bytes_ = hex_bytes_from_line(line)
    if len(bytes_) >= 4 and bytes_[0] & 0xF0 == 0x80:
        return f"0x{bytes_[2]:02X}"
    return None


def collect_kwp_sources(lines: Iterable[str]) -> List[str]:
    seen = set()
    sources: List[str] = []
    for line in lines:
        source = kwp_source_from_line(line)
        if source and source not in seen:
            seen.add(source)
            sources.append(source)
    return sources


def response_payload(lines: Sequence[str], request_mode: str) -> Tuple[List[int], List[str]]:
    positive = int(request_mode, 16) + 0x40
    payload: List[int] = []
    negatives: List[str] = []

    for line in lines:
        bytes_ = diagnostic_bytes_from_line(line)
        if len(bytes_) >= 3 and bytes_[0] == 0x7F and bytes_[1] == int(request_mode, 16):
            negatives.append(line)
            continue
        try:
            idx = bytes_.index(positive)
        except ValueError:
            continue
        payload.extend(bytes_[idx + 1 :])

    return payload, negatives


def parse_monitor_status(lines: Sequence[str]) -> Dict[str, Dict[str, object]]:
    statuses: Dict[str, Dict[str, object]] = {}
    for index, line in enumerate(lines, start=1):
        bytes_ = diagnostic_bytes_from_line(line)
        source = kwp_source_from_line(line) or f"response_{index}"
        for pos in range(0, max(0, len(bytes_) - 5)):
            if bytes_[pos] == 0x41 and bytes_[pos + 1] == 0x01:
                first_status_byte = bytes_[pos + 2]
                statuses[source] = {
                    "mil_on": bool(first_status_byte & 0x80),
                    "dtc_count": first_status_byte & 0x7F,
                    "raw": line,
                }
                break
    return statuses


def decode_dtc_pair(first: int, second: int) -> Optional[str]:
    if first == 0 and second == 0:
        return None
    system = "PCBU"[(first & 0xC0) >> 6]
    first_digit = (first & 0x30) >> 4
    second_digit = first & 0x0F
    third_digit = (second & 0xF0) >> 4
    fourth_digit = second & 0x0F
    return f"{system}{first_digit}{second_digit:X}{third_digit:X}{fourth_digit:X}"


def decode_dtcs(lines: Sequence[str], request_mode: str) -> Tuple[List[str], List[str]]:
    payload, negatives = response_payload(lines, request_mode)
    codes: List[str] = []
    seen = set()

    if payload and len(payload) % 2:
        # Some adapters include an ISO-TP length byte before 43/47/4A when headers
        # are enabled. The positive response search above normally avoids that,
        # but dropping a final odd byte is safer than inventing a half-DTC.
        payload = payload[:-1]

    for idx in range(0, len(payload), 2):
        code = decode_dtc_pair(payload[idx], payload[idx + 1])
        if code and code not in seen:
            seen.add(code)
            codes.append(code)

    return codes, negatives


def decode_kwp_17_dtcs(lines: Sequence[str]) -> List[Dict[str, str]]:
    entries: List[Dict[str, str]] = []
    seen = set()

    for line in lines:
        bytes_ = diagnostic_bytes_from_line(line)
        try:
            idx = bytes_.index(0x57)
        except ValueError:
            continue
        body = bytes_[idx + 1 :]
        if not body:
            continue

        declared_count = body[0]
        dtc_bytes = body[1:]
        if declared_count and len(dtc_bytes) >= declared_count * 3:
            triplets = declared_count
        else:
            triplets = len(dtc_bytes) // 3

        for offset in range(0, triplets * 3, 3):
            high, low, status = dtc_bytes[offset : offset + 3]
            raw = f"{high:02X}{low:02X}"
            code = decode_dtc_pair(high, low) or raw
            key = (raw, status)
            if key in seen:
                continue
            seen.add(key)
            entries.append(
                {
                    "code": code,
                    "raw": raw,
                    "status": f"{status:02X}",
                    "source": line,
                }
            )

    return entries


def command_byte_length(command: str) -> int:
    normalized = normalize_for_compare(command)
    if len(normalized) % 2:
        raise ValueError(f"Odd-length hex command: {command}")
    return len(normalized) // 2


def kwp_header_command(target: str, command: str) -> str:
    size = command_byte_length(command)
    if not 1 <= size <= 0x0F:
        raise ValueError(f"KWP short header supports 1..15 bytes, got {size}")
    return f"AT SH {0x80 + size:02X} {target} F1"


def renault_kwp_read_only_probe(
    elm: Elm327,
    targets: Sequence[str],
    commands: Sequence[str],
    verbose: bool,
) -> Dict[str, Dict[str, List[str]]]:
    raw_by_target: Dict[str, Dict[str, List[str]]] = {}

    for target in targets:
        target_byte = normalize_hex_byte(target)
        target_raw: Dict[str, List[str]] = {}

        setup_commands = (
            f"AT SH 81 {target_byte} F1",
            "AT SW 96",
            f"AT WM 81 {target_byte} F1 3E",
            "AT IB10",
            "AT ST FF",
            "AT AT 0",
            "AT SP 5",
            "AT FI",
            "AT AT 1",
            "ATH1",
        )
        for command in setup_commands:
            target_raw[f"setup:{command}"] = elm.command(command, timeout=4.0).lines

        start_session = "81"
        elm.command(kwp_header_command(target_byte, start_session), timeout=2.0)
        target_raw[start_session] = elm.command(start_session, timeout=5.0).lines

        for command in commands:
            elm.command(kwp_header_command(target_byte, command), timeout=2.0)
            target_raw[command] = elm.command(command, timeout=6.0).lines

        raw_by_target[f"0x{target_byte}"] = target_raw
        if verbose:
            print(f"# Renault KWP target 0x{target_byte}")
            for command, lines in target_raw.items():
                print(f"# {command}: {' | '.join(lines) if lines else '(vide)'}")

    return raw_by_target


def initialize_elm(elm: Elm327, protocol_id: str, headers: bool) -> ProbeResult:
    reset = elm.command("ATZ", delay=1.1, timeout=4.0)
    if not reset.lines:
        # Clones sometimes need a second poke after the USB serial port opens.
        reset = elm.command("ATZ", delay=1.1, timeout=4.0)
    if not reset.lines:
        raise RuntimeError("No answer from ELM327")

    init_commands = (
        "ATE0",
        "ATL0",
        "ATS1",
        "ATH0",
        "ATAT1",
        "ATST64",
        f"ATSP{protocol_id}",
    )
    for command in init_commands:
        elm.command(command, timeout=2.0)

    protocol_name = dict(DEFAULT_PROTOCOLS).get(protocol_id, f"ELM protocol {protocol_id}")
    result = ProbeResult(port=elm.port, baud=elm.baud, protocol_id=protocol_id, protocol_name=protocol_name)
    result.headers_enabled = headers
    result.elm_version = " ".join(reset.lines)
    result.battery_voltage = " ".join(elm.command("ATRV", timeout=2.0).lines)
    return result


def read_dtcs(elm: Elm327, result: ProbeResult) -> ProbeResult:
    warmup = elm.command("0100", timeout=6.0)
    if result.headers_enabled:
        elm.command("ATH1", timeout=2.0)
        support = elm.command("0100", timeout=6.0)
    else:
        support = warmup
    result.support_raw = support.lines
    result.vehicle_protocol = " ".join(elm.command("ATDP", timeout=2.0).lines)
    result.ecu_sources = collect_kwp_sources(result.support_raw)

    monitor_status = elm.command("0101", timeout=6.0)
    result.monitor_status_raw = monitor_status.lines
    result.monitor_status = parse_monitor_status(monitor_status.lines)
    for source in collect_kwp_sources(monitor_status.lines):
        if source not in result.ecu_sources:
            result.ecu_sources.append(source)

    for mode, label in DTC_SERVICES.items():
        answer = elm.command(mode, timeout=8.0)
        result.raw[label] = answer.lines
        for source in collect_kwp_sources(answer.lines):
            if source not in result.ecu_sources:
                result.ecu_sources.append(source)
        codes, negatives = decode_dtcs(answer.lines, mode)
        result.dtcs[label] = codes
        if negatives:
            result.negative_responses[label] = negatives

    return result


def try_probe(
    ports: Sequence[str],
    baud_rates: Sequence[int],
    protocols: Sequence[Tuple[str, str]],
    timeout: float,
    verbose: bool,
    headers: bool,
    renault_kwp_targets: Sequence[str],
    renault_kwp_commands: Sequence[str],
) -> List[ProbeResult]:
    results: List[ProbeResult] = []
    errors: List[str] = []

    for port in ports:
        for baud in baud_rates:
            for protocol_id, _protocol_name in protocols:
                elm: Optional[Elm327] = None
                try:
                    elm = Elm327(port, baud, timeout=timeout, verbose=verbose)
                    result = initialize_elm(elm, protocol_id, headers=headers)
                    result = read_dtcs(elm, result)
                    if renault_kwp_targets:
                        targets = renault_kwp_targets
                        result.renault_kwp_raw = renault_kwp_read_only_probe(
                            elm=elm,
                            targets=targets,
                            commands=renault_kwp_commands,
                            verbose=verbose,
                        )
                        result.renault_kwp_dtcs = {
                            target: decode_kwp_17_dtcs(commands.get("17FF00", []))
                            for target, commands in result.renault_kwp_raw.items()
                        }
                    results.append(result)
                    if result.all_codes() or result.all_renault_codes():
                        return results
                except Exception as exc:
                    errors.append(f"{port} @ {baud} protocol {protocol_id}: {exc}")
                    if verbose:
                        print(f"! {errors[-1]}", file=sys.stderr)
                finally:
                    if elm is not None:
                        elm.close()

    if verbose and errors:
        print("\nProbe errors:", file=sys.stderr)
        for error in errors:
            print(f"- {error}", file=sys.stderr)
    return results


def print_human(results: Sequence[ProbeResult]) -> None:
    if not results:
        print("Aucune réponse exploitable de l'ELM327.")
        return

    best = next(
        (result for result in results if result.all_codes()),
        next((result for result in results if result.read_success()), results[-1]),
    )
    print(f"Port: {best.port}")
    print(f"Débit: {best.baud}")
    print(f"Protocole demandé: {best.protocol_id} ({best.protocol_name})")
    if best.vehicle_protocol:
        print(f"Protocole véhicule: {best.vehicle_protocol}")
    if best.elm_version:
        print(f"ELM327: {best.elm_version}")
    if best.battery_voltage:
        print(f"Tension: {best.battery_voltage}")
    print(f"En-têtes: {'activés' if best.headers_enabled else 'désactivés'}")
    if best.ecu_sources:
        print(f"Calculateurs répondants: {', '.join(best.ecu_sources)}")
    if best.monitor_status:
        print("\nÉtat MIL / compteur DTC:")
        for source, status in best.monitor_status.items():
            mil = "allumé" if status["mil_on"] else "éteint"
            print(f"- {source}: MIL {mil}, {status['dtc_count']} code(s) signalé(s)")

    all_codes = best.all_codes()
    renault_codes = best.all_renault_codes()
    if all_codes:
        print("\nCodes défaut trouvés:")
        for label, codes in best.dtcs.items():
            if codes:
                print(f"- {label}: {', '.join(codes)}")
    if renault_codes:
        print("\nCodes défaut Renault KWP trouvés:")
        for target, entries in best.renault_kwp_dtcs.items():
            if not entries:
                continue
            formatted = ", ".join(
                f"{entry['code']} (brut {entry['raw']}, statut {entry['status']})" for entry in entries
            )
            print(f"- cible {target}: {formatted}")
    if not all_codes and not renault_codes:
        print("\nAucun code défaut OBD-II standard décodé.")
        print("Réponses brutes:")
        for label, lines in best.raw.items():
            printable = " | ".join(lines) if lines else "(vide)"
            print(f"- {label}: {printable}")
        if best.monitor_status_raw:
            print(f"- monitor 0101: {' | '.join(best.monitor_status_raw)}")
        if best.support_raw:
            print(f"- support 0100: {' | '.join(best.support_raw)}")
        if best.negative_responses:
            print("Réponses négatives:")
            for label, lines in best.negative_responses.items():
                print(f"- {label}: {' | '.join(lines)}")
    if best.renault_kwp_raw:
        print("\nLecture Renault KWP expérimentale (brut):")
        for target, commands in best.renault_kwp_raw.items():
            print(f"- cible {target}:")
            for command, lines in commands.items():
                printable = " | ".join(lines) if lines else "(vide)"
                print(f"  {command}: {printable}")


def result_to_json(results: Sequence[ProbeResult]) -> str:
    return json.dumps(
        [
            {
                "port": result.port,
                "baud": result.baud,
                "protocol_id": result.protocol_id,
                "protocol_name": result.protocol_name,
                "vehicle_protocol": result.vehicle_protocol,
                "elm_version": result.elm_version,
                "battery_voltage": result.battery_voltage,
                "headers_enabled": result.headers_enabled,
                "ecu_sources": result.ecu_sources,
                "support_raw": result.support_raw,
                "monitor_status_raw": result.monitor_status_raw,
                "monitor_status": result.monitor_status,
                "raw": result.raw,
                "renault_kwp_raw": result.renault_kwp_raw,
                "renault_kwp_dtcs": result.renault_kwp_dtcs,
                "dtcs": result.dtcs,
                "negative_responses": result.negative_responses,
                "all_codes": result.all_codes(),
                "all_renault_codes": result.all_renault_codes(),
            }
            for result in results
        ],
        ensure_ascii=False,
        indent=2,
    )


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Read OBD-II DTCs through an ELM327 adapter.")
    parser.add_argument("--port", help="Serial port, for example /dev/cu.usbserial-A800HY5Q")
    parser.add_argument("--baud", help="Comma-separated baud rates to try. Default: 38400,9600,115200,57600")
    parser.add_argument("--protocol", help="Comma-separated ELM protocol IDs to try. Default: 0,3,4,5")
    parser.add_argument("--timeout", type=float, default=3.0, help="Serial read timeout per command in seconds")
    parser.add_argument("--json", action="store_true", help="Print machine-readable JSON")
    parser.add_argument("--verbose", action="store_true", help="Print raw command traffic while probing")
    parser.add_argument("--headers", action="store_true", help="Keep ELM327 response headers enabled")
    parser.add_argument(
        "--renault-kwp-targets",
        help="Experimental read-only Renault KWP physical targets, for example 79,7A",
    )
    parser.add_argument(
        "--renault-kwp-commands",
        default="10C0,03,17FF00,1800FF00,18FF00,1902AF",
        help="Comma-separated read-only diagnostic commands for --renault-kwp-targets",
    )
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_arg_parser().parse_args(argv)
    ports = [args.port] if args.port else find_candidate_ports()
    if not ports:
        print("Aucun port série ELM327 trouvé. Branche le câble puis relance le script.", file=sys.stderr)
        return 2

    results = try_probe(
        ports=ports,
        baud_rates=parse_baud_rates(args.baud),
        protocols=parse_protocols(args.protocol),
        timeout=args.timeout,
        verbose=args.verbose,
        headers=args.headers,
        renault_kwp_targets=parse_csv(args.renault_kwp_targets),
        renault_kwp_commands=parse_csv(args.renault_kwp_commands),
    )

    if args.json:
        print(result_to_json(results))
    else:
        print_human(results)

    return 0 if any(result.read_success() for result in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
