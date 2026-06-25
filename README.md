# Clio 2 LPG DTC Reader

Python tool for reading diagnostic trouble codes from a Renault Clio 2 through an ELM327 adapter.

The script first queries the standard OBD-II diagnostic services:

- `03`: stored trouble codes
- `07`: pending trouble codes
- `0A`: permanent trouble codes

It also includes an experimental Renault KWP2000 mode for ECUs that do not expose all LPG/GPL faults through generic OBD-II.

## Requirements

- Renault Clio 2 with OBD-II / ISO 9141-2 / ISO 14230-4 support
- ELM327 USB, Bluetooth, or serial adapter
- Python 3

On macOS, USB adapters often appear as:

```text
/dev/cu.usbserial*
/dev/cu.wchusbserial*
/dev/cu.SLAB_USBtoUART*
```

## Installation

Install the Python dependency:

```bash
python3 -m pip install pyserial
```

The script imports `pyserial` at startup, so the dependency is required even when running `--help`.

## Quick Start

Plug in the ELM327 adapter, switch the ignition on, then run:

```bash
python3 read_gpl_dtc.py
```

By default, the script tries common serial ports, baud rates, and ELM protocols:

- `0`: automatic
- `3`: ISO 9141-2
- `4`: ISO 14230-4 KWP, 5-baud initialization
- `5`: ISO 14230-4 KWP, fast initialization

## Examples

Use a specific serial port:

```bash
python3 read_gpl_dtc.py --port /dev/cu.usbserial-A800HY5Q
```

Use a specific serial port and baud rate:

```bash
python3 read_gpl_dtc.py --port /dev/cu.usbserial-A800HY5Q --baud 38400
```

Print raw adapter traffic while probing:

```bash
python3 read_gpl_dtc.py --verbose
```

Keep ELM327 response headers enabled:

```bash
python3 read_gpl_dtc.py --headers
```

Output machine-readable JSON:

```bash
python3 read_gpl_dtc.py --json
```

Try the experimental Renault KWP reader on physical targets:

```bash
python3 read_gpl_dtc.py --headers --renault-kwp-targets 79,7A
```

Send custom Renault KWP commands:

```bash
python3 read_gpl_dtc.py --renault-kwp-targets 79,7A --renault-kwp-commands 10C0,03,17FF00
```

Clear Clio fault codes through an experimental Renault KWP target:

```bash
python3 read_gpl_dtc.py --port /dev/cu.usbserial-A800HY5Q --baud 38400 --protocol 0 --headers --renault-kwp-targets 79 --renault-kwp-commands 14FF00,21A1 --verbose
```

Before clearing faults, record the current codes. Clearing can remove useful diagnostic information, and the exact behavior depends on the ECU responding at target `0x79`.

## Output

In text mode, the script prints:

- serial port and baud rate
- requested and detected vehicle protocol
- ELM327 version
- battery voltage
- responding ECU sources, when headers make them visible
- MIL status and reported DTC count
- decoded standard OBD-II trouble codes
- decoded Renault KWP trouble codes, when available
- raw responses when no standard code can be decoded

## Notes

The Renault KWP mode is experimental. The default commands used by the script are intended for reading only, with no fault clearing or configuration writes. If you pass custom commands with `--renault-kwp-commands`, the script sends them as provided to the ELM327 adapter. A command such as `14FF00` can request fault-code clearing.

Some ELM327 clone adapters are sensitive to baud rate, protocol selection, and timing. If the script does not get usable responses, run it with `--verbose` and try forcing the serial port, baud rate, or protocol.

This project is not a replacement for a manufacturer diagnostic tool. Interpret returned codes with the technical documentation matching the vehicle and ECU.

## French Version

A French README is available in [`README-FR.md`](README-FR.md).
