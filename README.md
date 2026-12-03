# Hackflix — il tuo Netflix personale self-hosted

[![CI](https://github.com/AlleMors/hackflix/actions/workflows/ci.yml/badge.svg)](https://github.com/AlleMors/hackflix/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

> **English summary.** Hackflix is a self-hosted "personal Netflix" stack:
> Jellyseerr, Radarr, Sonarr, Prowlarr, qBittorrent, Jellyfin and Jellyseerr,
> with an optional WireGuard VPN (Gluetun) around torrent traffic. One command
> installs and wires everything on a Linux host with Docker. The full guide is
> in Italian; see *Quick start* below to get running in minutes.

Stack Docker completo che automatizza l'intero ciclo di vita dei media:
**richiedi un film o una serie → download automatico protetto da VPN → libreria
organizzata → visione in streaming su Fire TV, telefono, tablet o browser.**

Tutto gira su una singola macchina Linux (PC, mini-PC o NAS con Docker) e si
configura in tre comandi.

```
   ┌──────────────┐   richiesta   ┌──────────┐   ricerca   ┌────────────┐
   │  Jellyseerr  │ ────────────► │  Radarr  │ ──────────► │  Prowlarr  │
   │  (interfaccia│               │  Sonarr  │ ◄────────── │  (indexer) │
   │   di richiesta)              └────┬─────┘   release   └────────────┘
   └──────┬───────┘                    │
          │ catalogo                   │ magnet/torrent
          ▼                            ▼
   ┌──────────────┐            ┌─────────────────┐        ┌──────────────┐
   │   Jellyfin   │ ◄──────────│  qBittorrent    │◄───────│   Gluetun    │
   │ (media server│  hardlink  │ (dentro il ns   │ tunnel │ (VPN + kill- │
   │  + DLNA)     │            │  di rete VPN)   │        │  switch)     │
   └──────┬───────┘            └─────────────────┘        └──────────────┘
          │ streaming
          ▼
   ┌──────────────────────────────┐
   │ Fire TV: app Jellyfin o VLC  │
   └──────────────────────────────┘
```

## Componenti

| Componente | Ruolo | Porta |
|---|---|---|
| **Jellyfin** | Media server: cataloga, organizza e serve i contenuti (web, app, DLNA) | 8096 |
| **Jellyseerr** | Interfaccia di richiesta in stile Netflix per cercare film e serie | 5055 |
| **Radarr** | Gestione film: cerca le release e le invia al downloader | 7878 |
| **Sonarr** | Gestione serie TV: episodi, stagioni e monitoraggio | 8989 |
| **Prowlarr** | Gestore di indexer: centralizza i tracker e li sincronizza agli *arr | 9696 |
| **qBittorrent** | Client torrent, isolato dentro il namespace di rete della VPN | 8080 |
| **Gluetun** | Client WireGuard/OpenVPN con firewall e kill-switch (facoltativo, vedere `VPN_ENABLED`) | — |
| **FlareSolverr** | Proxy per tracker protetti da Cloudflare/DDoS-GUARD (interno) | 8191 |

## Da dove iniziare

**Guida completa e sequenziale (11 fasi, con verifiche):**
[docs/00-guida-completa.md](docs/00-guida-completa.md)

Hai già installato qualcosa e non ricordi a che punto sei?

```bash
python3 scripts/status.py        # checklist dello stato reale + prossimo passo
```

## Installa in un comando

```bash
# 1. Scarica lo script, leggi cosa fa, poi eseguilo
curl -fsSL https://raw.githubusercontent.com/AlleMors/hackflix/main/get.sh -o get.sh
less get.sh
sudo bash get.sh
```

Lo script clona la repository, chiede se vuoi la VPN, prepara l'host, avvia lo
stack e configura automaticamente i servizi. Non installa Docker: se manca,
stampa il comando da eseguire.

```bash
sudo bash get.sh --no-vpn                  # senza VPN (IP pubblico visibile ai peer)
sudo bash get.sh --target /mnt/mediastack # deploy in un'altra directory
bash get.sh --dry-run                      # mostra i passi senza eseguirli
```

> La VPN è **consigliata** (senza, il tuo IP è visibile ai peer del torrent), ma
> facoltativa. La modalità senza VPN richiede Docker Compose v2.24.4 o successivo.

## Quick start manuale

Se preferisci il controllo passo-passo:

```bash
# 1. Prepara l'host (directory, .env, permessi) e verifica i prerequisiti
sudo ./scripts/install.sh

# 2. Inserisci le chiavi VPN e le password desiderate
#    Usi Mullvad? Importa la configurazione WireGuard del tuo account:
./scripts/mullvad-setup.sh ~/Scaricati/mullvad-wireguard-config.zip
#    Poi completa a mano le password:
nano /srv/media-stack/.env

# 3. Avvia lo stack
cd /srv/media-stack && docker compose up -d

# 4. Controlla che la VPN funzioni PRIMA di scaricare qualsiasi cosa
./scripts/verify-vpn.sh

# 5. Collega automaticamente tutti i servizi tra loro (via API)
python3 scripts/bootstrap.py
```

Senza VPN (`VPN_ENABLED=false` nel `.env`, Compose v2.24.4+):

```bash
cd /srv/media-stack
docker compose -f docker-compose.yml -f docker-compose.novpn.yml up -d
python3 scripts/bootstrap.py
```

Poi apri **http://IP_DEL_SERVER:5055**, cerca un film, premi *Richiedi* e
guardalo su Jellyfin (o su VLC del Fire TV). L'unico passaggio manuale rimasto è
aggiungere i tuoi indexer in Prowlarr: verranno distribuiti da soli a Radarr e
Sonarr.

## Requisiti

- Linux x86-64 (Ubuntu/Debian, Fedora, Proxmox, Synology, Unraid, TrueNAS) con
  Docker e Docker Compose v2
- `/dev/net/tun` disponibile (per WireGuard)
- 4 GB di RAM minimo (8 GB consigliati), disco dedicato ai media
- Un account VPN con supporto WireGuard (Mullvad, ProtonVPN, NordVPN, PIA, …) —
  consigliato, non obbligatorio: senza, il tuo IP è visibile ai peer del torrent
- Python 3 per il wiring automatico (opzionale: c'è la checklist manuale)

Dettagli in [docs/01-prerequisiti.md](docs/01-prerequisiti.md).

## Struttura del progetto

```
.
├── docker-compose.yml                    # lo stack completo
├── docker-compose.hw-transcode.yml       # override per la GPU integrata
├── .env.example                          # tutte le variabili, commentate
├── Makefile                              # comandi rapidi (make help)
├── scripts/
│   ├── status.py                         # "dove sono arrivato": checklist
│   ├── install.sh                        # prepara host, directory e .env
│   ├── mullvad-setup.sh                  # importa le chiavi WireGuard di Mullvad
│   ├── bootstrap.py                      # wiring automatico delle API
│   ├── verify-vpn.sh                     # test IP/leak/kill-switch
│   ├── healthcheck.sh                    # salute di container, HTTP, storage
│   ├── backup.sh                         # backup di configurazioni e database
│   ├── update.sh                         # aggiornamento sicuro
│   ├── install-service.sh                # avvio automatico al boot (systemd)
│   └── lib/common.sh                     # funzioni condivise
├── tests/
│   └── test_bootstrap.py                 # test unitari (make test)
└── docs/
    ├── 00-guida-completa.md              # GUIDA A->Z in 11 fasi
    ├── 01-prerequisiti.md                # hardware, Docker, PUID/PGID
    ├── 02-installazione.md               # installazione passo-passo
    ├── 03-configurazione-servizi.md      # wiring manuale, servizio per servizio
    ├── 04-vpn-gluetun.md                 # provider VPN, port forwarding, diagnostica
    ├── 05-storage-hardlink.md            # hardlink, permessi, spazio
    ├── 06-vlc-fire-tv.md                 # VLC e app Jellyfin su Fire TV
    ├── 07-operazioni-manutenzione.md     # comandi, backup, troubleshooting
    └── 08-sicurezza-legale.md            # irrobustimento e note legali
```

Sul server, dopo `install.sh`, la stessa struttura vive in `/srv/media-stack`,
con `data/`, `media/`, `downloads/` e `backup/` accanto al compose.

## Comandi essenziali

```bash
make                  # elenco dei comandi disponibili
make up               # avvia lo stack
make health           # controllo completo di salute
make vpn-check        # verifica VPN e assenza di leak
make diagnose         # diagnostica Gluetun se la VPN non si alza
make status           # dove sono arrivato: checklist completa
make service          # installa l'avvio automatico al boot (systemd)
make bootstrap        # riconfigura le API dei servizi
make backup           # backup di configurazioni e database
make update           # aggiorna le immagini Docker
make logs             # log in streaming
make validate         # valida compose, script bash e python
make test             # esegue i test unitari
```

## Come funziona il flusso

1. **Jellyseerr** — cerchi «Dune - Parte due» e premi *Richiedi*.
2. **Radarr/Sonarr** — ricevono la richiesta e interrogano gli indexer.
3. **Prowlarr** — fornisce a Radarr e Sonarr gli stessi tracker, sincronizzati.
4. **qBittorrent** — riceve il magnet e scarica **solo** attraverso il tunnel VPN.
5. **Radarr** — a download finito crea un *hardlink* e rinomina il file nella
   libreria (nessuna copia: 0 byte in più, operazione istantanea).
6. **Jellyfin** — rileva il file, scarica metadati e locandine, lo rende
   disponibile per lo streaming.
7. **Fire TV** — app Jellyfin (consigliata) oppure VLC con URL diretto o DLNA.

## Verifica in 30 secondi

```bash
docker compose ps                 # tutti Up, i servizi con healthcheck healthy
./scripts/verify-vpn.sh           # nessun leak: IP del tunnel ≠ IP di casa
./scripts/healthcheck.sh          # container + HTTP + VPN + hardlink + spazio
```

Poi la prova completa: richiedi un titolo su Jellyseerr e verifica che passi da
*Pending* → *Processing* → *Available*, comparando in Jellyfin.

## Domande frequenti

**Ho un Fire TV con Vega OS (non Android): come guardo i film?**
Su Vega OS le app Android (Jellyfin, Kodi) non esistono e non si possono
installare. Si usa **VLC 4.0 per Vega OS** (dall'App Store) con due strade:
URL diretto di Jellyfin (sempre funziona) oppure server DLNA/UPnP. Guida
completa: [docs/06-vlc-fire-tv.md §6.10](docs/06-vlc-fire-tv.md#610-fire-tv-con-vega-os-non-android).

**Gluetun è "unhealthy" e qBittorrent non parte.**
Il blocco di qBittorrent è voluto (kill-switch: senza tunnel niente rete). Per
capire perché il tunnel non sale:

```bash
./scripts/diagnose-gluetun.sh
```

La causa più comune è la chiave WireGuard non ancora importata: il `.env` ha
`WIREGUARD_PRIVATE_KEY=` vuota. Risolvi con
`./scripts/mullvad-setup.sh ~/Downloads`, poi `docker compose up -d gluetun qbittorrent`.

**Dove finiscono i file? Non trovo `/srv`.**
`/srv` è una cartella **alla radice del filesystem**, non nella tua home:

```bash
ls -la /srv/media-stack        # configurazioni, media, download
```

Esiste di serie su Ubuntu/Debian ed è prevista dallo standard FHS per i dati dei
servizi. Nel file manager grafico premi `Ctrl+L` e digita `/srv` (partendo dalla
tua home non la vedi). Se preferisci un percorso diverso:
`sudo ./scripts/install.sh --target /home/tuoutente/mediastack`. Il percorso
scelto è scritto nel `.env` come `DATA_ROOT` / `MEDIA_ROOT` / `DOWNLOADS_ROOT`.

**Il mio `.env` ha `PUID=0` e `PGID=0`: è un problema?**
Sì: significherebbe container che girano come root e file scaricati di proprietà
di root. Succede se lo script viene eseguito con `sudo` senza indicare l'utente;
le versioni attuali rilevano da sole chi ha invocato `sudo`, e per correggere un
`.env` già creato basta:

```bash
sudo ./scripts/install.sh --puid $(id -u) --pgid $(id -g)
```

che aggiorna il `.env` e riapplica i permessi.

**Uso Mullvad: cosa devo fare di speciale?**
Solo importare la configurazione WireGuard del tuo account:
`./scripts/mullvad-setup.sh ~/Scaricati/mullvad-wireguard-config.zip`.
Lo script scrive le chiavi nel `.env`, svuota i campi che con Mullvad non
servono e lascia il port forwarding disattivato (Mullvad non lo offre più).
Dettagli e consigli sulle prestazioni in
[docs/04-vpn-gluetun.md](docs/04-vpn-gluetun.md#431-mullvad--procedura-consigliata-con-script).

**Devo usare per forza la VPN?**
Se scarichi via torrent, sì. Senza VPN il tuo IP è visibile a tutti i peer. Il
kill-switch è integrato: qBittorrent non ha rete se il tunnel non è attivo.

**I file occupano spazio doppio?**
No, se media e download sono sullo stesso filesystem: si usano hardlink. Lo
verifica `./scripts/healthcheck.sh`, sezione *Storage*.

**Posso usarlo senza Python?**
Sì: [docs/03-configurazione-servizi.md](docs/03-configurazione-servizi.md) è la
checklist manuale equivalente al bootstrap automatico.

**Posso accedere da fuori casa?**
Sì, ma **non** aprendo le porte sul router: usa WireGuard o Tailscale
([docs/08-sicurezza-legale.md](docs/08-sicurezza-legale.md#83-checklist-di-irrobustimento)).

**Quali tracker posso aggiungere?**
Solo quelli a cui sei legittimamente iscritto e che rispetti le regole. Vedi la
nota legale in [docs/08-sicurezza-legale.md](docs/08-sicurezza-legale.md).

**Come aggiorno tutto?**
`./scripts/backup.sh && ./scripts/update.sh && ./scripts/healthcheck.sh`.

## Avvertenza legale

Questo progetto è software di automazione generico, fornito a scopo educativo e
per la gestione di contenuti di cui possiedi i diritti o che sono liberamente
distribuibili. Scaricare e condividere opere protette da diritto d'autore senza
autorizzazione è **illegale** nella maggior parte dei Paesi, Italia compresa
(L. 633/1941, artt. 171, 171-bis, 171-ter). L'utente è l'unico responsabile
dell'uso che fa di questi strumenti. Vedi
[docs/08-sicurezza-legale.md](docs/08-sicurezza-legale.md).
