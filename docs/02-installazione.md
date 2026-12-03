# 02 - Installazione

Tempo stimato: 20-30 minuti, di cui la maggior parte di attesa dei container.

## 2.1 Struttura di directory

Lo stack vive tutto sotto un'unica directory (default `/srv/media-stack`):

```
/srv/media-stack/
├── docker-compose.yml
├── .env                     <- le tue credenziali (non condividerlo)
├── data/                    <- configurazioni e database dei servizi
│   ├── gluetun/  jellyfin/  jellyseerr/  prowlarr/
│   ├── qbittorrent/  radarr/  sonarr/  flaresolverr/
├── media/                   <- LIBRERIA FINALE vista da Jellyfin
│   ├── movies/              <- Film
│   └── tv/                  <- Serie TV
├── downloads/               <- area di lavoro dei torrent
│   ├── complete/            <- torrent finiti (Radarr li importa da qui)
│   ├── incomplete/          <- download in corso
│   └── torrents/            <- cartella sorvegliata: i .torrent qui partono da soli
├── backup/                  <- archivi creati da scripts/backup.sh
├── scripts/                 <- install, bootstrap, healthcheck, backup
└── docs/                    <- questa documentazione
```

### Dove si trova `/srv`

`/srv` è una directory **alla radice del filesystem**, non nella tua home:
`ls -la /srv/media-stack`. È prevista dallo standard FHS per i dati dei servizi
ed esiste di serie su Ubuntu/Debian. Nel file manager grafico premi `Ctrl+L` e
digita `/srv`. Se preferisci un altro percorso, usa `--target` (§ qui sotto).

### Installazione automatica (consigliata)

```bash
cd Hackflix
sudo ./scripts/install.sh                              # deploy in /srv/media-stack
# oppure, per un NAS o un percorso custom:
sudo ./scripts/install.sh --target /volume1/docker/mediastack --puid 1026 --pgid 100
```

Lo script verifica i prerequisiti, crea le directory, copia i file, genera `.env`
con PUID/PGID/fuso orario/IP rilevati e imposta i permessi. È idempotente:
puoi rilanciarlo senza perdere nulla. Usa `--dry-run` per vedere cosa farebbe.

> **Serve `sudo`?** Solo per creare `/srv` e applicare i permessi. Lo script
> capisce da sé chi ha invocato `sudo` (`SUDO_UID`/`SUDO_GID`) e usa **quello**
> come PUID/PGID: non metterà mai `0:0`. Se il tuo `.env` contiene già
> `PUID=0`, correggilo con `sudo ./scripts/install.sh --puid $(id -u) --pgid $(id -g)`.
> Per usare Docker senza `sudo` aggiungiti al gruppo:
> `sudo usermod -aG docker $USER && newgrp docker`.

### Installazione manuale (equivalente)

```bash
sudo mkdir -p /srv/media-stack && cd /srv/media-stack
sudo mkdir -p data/{jellyfin,jellyseerr,radarr,sonarr,prowlarr,qbittorrent,gluetun,flaresolverr}
sudo mkdir -p media/{movies,tv}
sudo mkdir -p downloads/{complete,incomplete,torrents}
sudo mkdir -p backup

# copia docker-compose.yml, .env.example, scripts/ e docs/ in questa directory
cp /percorso/Hackflix/{docker-compose.yml,.env.example,Makefile,README.md} .
cp -r /percorso/Hackflix/{scripts,docs} .

# proprietario dei dati = PUID:PGID (esempio 1000:1000)
sudo chown -R 1000:1000 data media downloads backup
```

> **Non usare `data/` come destinazione dei download.** Tenere configurazioni e
> media separati permette di fare backup leggeri e di non perdere la libreria.

## 2.2 Configurazione del file .env

```bash
cp .env.example .env
chmod 600 .env          # contiene chiavi VPN: leggibile solo da te
nano .env
```

Valori da compilare **assolutamente** prima del primo avvio:

| Variabile | Perché è importante |
|---|---|
| `PUID` / `PGID` | Proprietà dei file scaricati |
| `TZ` | Orari corretti nei log e nelle pianificazioni |
| `DATA_ROOT` / `MEDIA_ROOT` / `DOWNLOADS_ROOT` | Percorsi reali sul tuo disco |
| `LAN_SUBNET` | Permette a Gluetun di accettare connessioni dalla LAN |
| `WIREGUARD_PRIVATE_KEY` | Senza questa la VPN non parte |
| `WIREGUARD_ADDRESSES` | Indirizzo assegnato dal provider |
| `SERVER_COUNTRIES` | Paese di uscita del tunnel |
| `JELLYFIN_ADMIN_PASSWORD` | Password del tuo amministratore Jellyfin |
| `QBIT_PASSWORD` | Password che vuoi impostare per qBittorrent |

**Usi Mullvad?** Non copiare le chiavi a mano: importa la configurazione
WireGuard scaricata dal tuo account con un solo comando.

```bash
./scripts/mullvad-setup.sh ~/Scaricati/mullvad-wireguard-config.zip
```

Lo script compila `WIREGUARD_PRIVATE_KEY` e `WIREGUARD_ADDRESSES`, **svuota** i
campi che con Mullvad non servono (`WIREGUARD_PUBLIC_KEY`, `WIREGUARD_ENDPOINT_IP`)
e lascia `VPN_PORT_FORWARDING=off`. Vedi
[04-vpn-gluetun.md](04-vpn-gluetun.md#431-mullvad--procedura-consigliata-con-script).

Equivalente manuale:

```dotenv
VPN_SERVICE_PROVIDER=mullvad
VPN_TYPE=wireguard
WIREGUARD_PRIVATE_KEY=AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=
WIREGUARD_ADDRESSES=10.64.222.21/32
SERVER_COUNTRIES=Sweden
```

Se il disco dei media è diverso da quello di sistema, usa percorsi assoluti:

```dotenv
DATA_ROOT=/srv/media-stack/data
MEDIA_ROOT=/mnt/media
DOWNLOADS_ROOT=/mnt/media/downloads
```

> `MEDIA_ROOT` e `DOWNLOADS_ROOT` devono stare sullo **stesso filesystem**.
> Verifica dopo l'avvio con `./scripts/healthcheck.sh` (sezione Storage).

## 2.3 Avvio dello stack

```bash
docker compose up -d
docker compose ps              # tutti i servizi devono risultare Up / healthy
```

> **Senza VPN** (`VPN_ENABLED=false` nel `.env`): lo stack si avvia con
> `docker compose -f docker-compose.yml -f docker-compose.novpn.yml up -d`.
> `get.sh` e `install.sh` lo fanno da soli; per il comando manuale vedi
> [04-vpn-gluetun.md §4.6.1](04-vpn-gluetun.md#461-senza-vpn). Richiede Docker
> Compose v2.24.4 o successivo.

Ordine di avvio atteso (con VPN):

1. **gluetun** parte per primo e diventa `healthy` (10-30 s). Finché non è
   healthy, qBittorrent resta fermo: è il kill-switch che funziona.
2. **qbittorrent** si avvia dentro il namespace di rete di Gluetun.
3. **radarr / sonarr / prowlarr** diventano `healthy` in 20-40 s.
4. **jellyfin** impiega 30-60 s al primo avvio (crea il database).
5. **jellyseerr** 20-40 s.
6. **flaresolverr** è pronto in pochi secondi.

Segui l'avvio in tempo reale:

```bash
docker compose logs -f gluetun        # il più importante da controllare
```

Cosa deve apparire nei log di Gluetun:

```
[info] connecting to VPN server ...
[info] public IP address is 89.x.x.x (Sweden, ...)
[info] VPN is CONNECTED
```

Se compare `VPN is not connected` o il container si riavvia in loop, salta a
[04-vpn-gluetun.md](04-vpn-gluetun.md#47-diagnostica).

## 2.4 Verifica immediata della VPN

> Con `VPN_ENABLED=false` non c'è un tunnel da verificare: `verify-vpn.sh` salta
> i controlli con un avviso ed esce con codice 0.

**Non scaricare nulla prima di questo controllo.**

```bash
./scripts/verify-vpn.sh
```

Output atteso:

```
✔ gluetun: running (health: healthy)
✔ qBittorrent usa la rete di Gluetun: senza VPN non ha connettività
  IP pubblico host (senza VPN): 93.xx.xx.xx
  IP pubblico via Gluetun      : 89.xx.xx.xx
✔ nessun leak: il traffico esce con un IP diverso
✔ Verifica VPN superata.
```

Se compare `LEAK`, ferma subito lo stack (`docker compose down`) e correggi la
configurazione VPN.

## 2.5 Wiring automatico dei servizi

Con lo stack avviato:

```bash
python3 scripts/bootstrap.py
```

Lo script, nell'ordine:

1. configura le cartelle di download e le credenziali di **qBittorrent**;
2. aggiunge la root folder e il client di download a **Radarr** e **Sonarr**,
   attivando hardlink e importazione dei sottotitoli;
3. collega **Prowlarr** a Radarr e Sonarr (+ proxy FlareSolverr);
4. completa la procedura guidata di **Jellyfin**, crea le librerie *Film* e
   *Serie TV* e una API key (utile per VLC);
5. inizializza **Jellyseerr** con il tuo account Jellyfin e lo collega a Radarr
   e Sonarr scegliendo da solo profilo di qualità e cartella radice.

Opzioni utili:

```bash
python3 scripts/bootstrap.py --list                 # elenca le fasi
python3 scripts/bootstrap.py --only=jellyfin        # esegui una sola fase
python3 scripts/bootstrap.py --skip=jellyseerr      # salta una fase
python3 scripts/bootstrap.py --dry-run              # non scrive nulla
python3 scripts/bootstrap.py --wait 300             # più pazienza sui servizi lenti
```

Se non hai Python, esegui la stessa configurazione a mano seguendo
[03-configurazione-servizi.md](03-configurazione-servizi.md).

## 2.6 Aggiungere gli indexer (unico passo manuale)

Nessun automatismo può indovinare i tracker a cui sei iscritto. Apri Prowlarr:

```
http://IP_DEL_SERVER:9696
```

1. **Indexers → Add Indexer**: cerca il tracker, inserisci le credenziali
   (passkey/API key). Se il tracker è protetto da Cloudflare, attiva
   *"Use FlareSolverr"* come proxy: è già configurato su `http://flaresolverr:8191`.
2. Premi **Test** e poi **Save**.
3. Prowlarr sincronizza automaticamente l'indexer verso Radarr e Sonarr
   (verifica in Radarr → Settings → Indexers).

Aggiungi solo tracker a cui sei legittimamente iscritto e rispetta le regole del
sito. Vedi [08-sicurezza-legale.md](08-sicurezza-legale.md).

## 2.7 Opzioni avanzate

### Transcodifica hardware (Intel/AMD iGPU)

```bash
ls -l /dev/dri                                     # deve mostrare card0 e renderD128
getent group render | cut -d: -f3                  # annota il GID
echo "RENDER_GID=989" >> .env
docker compose -f docker-compose.yml -f docker-compose.hw-transcode.yml up -d
```

### Accesso solo dalla LAN (irrobustimento)

Se vuoi che le interfacce web rispondano **solo** alla rete locale, sostituisci
nei `ports` del compose `"7878:7878"` con `"IP_DEL_SERVER:7878:7878"`.

### Firewall dell'host (ufw)

```bash
sudo ufw allow from 192.168.1.0/24 to any port 5055,8096,7878,8989,9696,8080 proto tcp
sudo ufw enable
```

Non aprire queste porte su Internet.

## 2.8 Avvio automatico al boot

Ci sono **due livelli**, entrambi consigliati.

### Livello 1 — politiche di riavvio dei container (già attivo)

Tutti i servizi hanno `restart: unless-stopped`: se un container va in crash,
Docker lo riavvia; al boot li riavvia insieme al demone. Verifica che Docker sia
abilitato:

```bash
systemctl is-enabled docker        # deve dire "enabled"
sudo systemctl enable --now docker # se non lo è
```

### Livello 2 — servizio systemd per l'intero stack (consigliato)

```bash
cd ~/Hackflix
sudo ./scripts/install-service.sh
```

Crea `/etc/systemd/system/mediastack.service` e lo abilita. Cosa aggiunge
rispetto al livello 1:

| | Senza servizio | Con `mediastack.service` |
|---|---|---|
| Container riavviati al boot | ✅ | ✅ |
| **Attende il mount del RAID** | ❌ | ✅ `RequiresMountsFor` |
| Ordine con healthcheck (`depends_on`) | ❌ | ✅ (esegue `compose up -d`) |
| `systemctl start/stop/status` per tutto lo stack | ❌ | ✅ |
| Log dell'avvio in journald | ❌ | ✅ |

La dipendenza dal mount è la parte importante: se il RAID non viene montato,
Docker creerebbe una cartella **vuota** sull'SSD al posto della libreria. Con
`RequiresMountsFor` l'avvio dello stack fallisce in modo evidente invece di
mostrare una libreria "sparita".

Comandi:

```bash
systemctl status mediastack      # stato dell'intero stack
systemctl restart mediastack     # riavvia tutto
systemctl stop mediastack        # ferma tutto (i dati restano)
journalctl -u mediastack -n 50   # log dell'ultimo avvio
sudo ./scripts/install-service.sh --uninstall   # rimuove il servizio
./scripts/install-service.sh --print            # mostra l'unità senza installarla
```

Dopo un riavvio verifica sempre che la VPN sia attiva:

```bash
./scripts/healthcheck.sh && ./scripts/verify-vpn.sh
python3 scripts/status.py
```

## 2.9 Disinstallazione

```bash
docker compose down            # ferma e rimuove i container (i dati restano)
# per rimuovere tutto, comprese le configurazioni:
sudo rm -rf /srv/media-stack   # ATTENZIONE: irreversibile
```

I media in `media/` non vengono mai toccati da `docker compose down`.

## 2.10 Problemi frequenti al primo avvio

| Sintomo | Causa | Soluzione |
|---|---|---|
| `Pool overlaps with other one on this address space` | `STACK_SUBNET` già usata | cambia `STACK_SUBNET` in `.env` (es. `172.29.0.0/16`) |
| `qbittorrent` non parte | Gluetun non diventa healthy | controlla `docker compose logs gluetun` |
| qBittorrent mostra "non autorizzato" | password temporanea | `docker compose logs qbittorrent \| grep -i temporary` |
| Radarr non vede qBittorrent | firewall di Gluetun | verifica `FIREWALL_INPUT_PORTS=8080` in `.env` |
| Jellyfin non legge i media | PUID/PGID errati | `sudo chown -R 1000:1000 media downloads` |
| Le pagine web non si aprono | `LAN_SUBNET` errata | correggi in `.env` e `docker compose up -d` |
| Tutto lento/pesante | transcodifica software | abilita la transcodifica hardware (§2.7) |

Continua con [03-configurazione-servizi.md](03-configurazione-servizi.md).
