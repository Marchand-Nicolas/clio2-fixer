# Clio 2 GPL DTC Reader

Petit outil Python pour lire les codes defaut moteur via un adaptateur ELM327.

Le script interroge d'abord les services OBD-II standards de diagnostic :

- `03` : codes defaut stockes
- `07` : codes defaut en attente
- `0A` : codes defaut permanents

Il inclut aussi un mode experimental en lecture seule pour essayer des commandes Renault KWP2000, utile lorsque le calculateur GPL n'expose pas ses defauts via l'OBD-II generique.

## Materiel

- Une Renault Clio 2 compatible OBD-II / ISO 9141-2 / ISO 14230-4
- Un adaptateur ELM327 USB, Bluetooth ou serie
- Python 3

Sur macOS, les adaptateurs USB apparaissent souvent sous une forme proche de :

```text
/dev/cu.usbserial*
/dev/cu.wchusbserial*
/dev/cu.SLAB_USBtoUART*
```

## Installation

Installe la dependance Python :

```bash
python3 -m pip install pyserial
```

Le script importe `pyserial` au demarrage, donc meme l'affichage de l'aide (`--help`) necessite cette dependance.

## Utilisation rapide

Branche l'adaptateur ELM327, mets le contact, puis lance :

```bash
python3 read_gpl_dtc.py
```

Le script essaie automatiquement les ports serie courants, plusieurs debits et plusieurs protocoles ELM :

- `0` : automatique
- `3` : ISO 9141-2
- `4` : ISO 14230-4 KWP, initialisation 5 baud
- `5` : ISO 14230-4 KWP, initialisation rapide

## Exemples

Forcer un port serie :

```bash
python3 read_gpl_dtc.py --port /dev/cu.usbserial-A800HY5Q
```

Forcer un port et un debit :

```bash
python3 read_gpl_dtc.py --port /dev/cu.usbserial-A800HY5Q --baud 38400
```

Afficher les reponses brutes pendant le diagnostic :

```bash
python3 read_gpl_dtc.py --verbose
```

Conserver les en-tetes ELM327 dans les reponses :

```bash
python3 read_gpl_dtc.py --headers
```

Exporter le resultat en JSON :

```bash
python3 read_gpl_dtc.py --json
```

Essayer la lecture Renault KWP experimentale sur des cibles physiques :

```bash
python3 read_gpl_dtc.py --headers --renault-kwp-targets 79,7A
```

Personnaliser les commandes Renault KWP :

```bash
python3 read_gpl_dtc.py --renault-kwp-targets 79,7A --renault-kwp-commands 10C0,03,17FF00
```

Effacer les defauts sur une Clio via une cible Renault KWP experimentale :

```bash
python3 read_gpl_dtc.py --port /dev/cu.usbserial-A800HY5Q --baud 38400 --protocol 0 --headers --renault-kwp-targets 79 --renault-kwp-commands 14FF00,21A1 --verbose
```

Avant de lancer une commande d'effacement, note les codes defaut presents. L'effacement peut supprimer des informations utiles au diagnostic et son comportement exact depend du calculateur qui repond a la cible `0x79`.

## Sortie

En sortie texte, le script affiche notamment :

- le port et le debit utilises
- le protocole demande et le protocole detecte
- la version ELM327
- la tension batterie
- les calculateurs qui repondent, quand les en-tetes permettent de les identifier
- l'etat MIL et le nombre de codes signales
- les codes defaut OBD-II decodes
- les codes Renault KWP decodes, si le mode experimental retourne des donnees
- les reponses brutes si aucun code standard n'est decode

## Notes importantes

Le mode Renault KWP est experimental. Par defaut, les commandes proposees par le script sont prevues pour de la lecture, sans effacement de defaut ni ecriture de configuration. En revanche, si tu passes des commandes personnalisees avec `--renault-kwp-commands`, le script les envoie telles quelles a l'ELM327 : une commande comme `14FF00` peut demander un effacement des defauts.

Certains adaptateurs ELM327 clones repondent mal selon le debit, le protocole ou les temporisations. Si aucune reponse exploitable n'apparait, relance avec `--verbose` et essaie de forcer le port, le debit ou le protocole.

Ce projet ne remplace pas un outil de diagnostic constructeur. Les codes retournes doivent etre interpretes avec la documentation technique adaptee au vehicule et au calculateur.