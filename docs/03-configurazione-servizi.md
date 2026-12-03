# 03 - Configurazione dei servizi (wiring)

Questa è la guida **manuale** alla configurazione iniziale: fai esattamente
queste cose anche se usi `scripts/bootstrap.py`, perché serve comunque
verificare il risultato. Lo script esegue automaticamente i passaggi marcati
con ⚙️.

> **Ordine obbligatorio**: qBittorrent → Radarr/Sonarr → Prowlarr → Jellyfin →
> Jellyseerr. Ogni servizio ha bisogno delle API key di quelli configurati prima.

## 3.0 Tabella degli indirizzi interni

Dentro la rete Docker i servizi si chiamano per **nome del servizio**, non per
IP. Tieni questa tabella a portata di mano:

| Da | A | URL interno |
|---|---|---|
| Radarr / Sonarr | qBittorrent | `http://gluetun:8080` |
| Prowlarr | Radarr | `http://radarr:7878` |
| Prowlarr | Sonarr | `http://sonarr:8989` |
| Prowlarr | FlareSolverr | `http://flaresolverr:8191` |
| Jellyseerr | Jellyfin | `http://jellyfin:8096` |
| Jellyseerr | Radarr | `radarr` porta `7878` |
| Jellyseerr | Sonarr | `sonarr` porta `8989` |
| Gluetun | Radarr/Sonarr (indietro) | nome o IP dei container, rete `mediastack` |

> **Perché `gluetun:8080` e non `qbittorrent:8080`?**
> qBittorrent gira con `network_mode: service:gluetun`: non ha una scheda di
> rete propria, usa quella di Gluetun. Il suo indirizzo nella rete Docker è
> quindi quello di Gluetun. La porta 8080 è già dichiarata in
> `FIREWALL_INPUT_PORTS` nel compose, altrimenti il firewall di Gluetun
> bloccherebbe Radarr e Sonarr.

## 3.1 Dove trovare le API key

| Servizio | Percorso nella WebUI |
|---|---|
| Radarr | Settings → General → *Security* → API Key |
| Sonarr | Settings → General → *Security* → API Key |
| Prowlarr | Settings → General → *Security* → API Key |
| Jellyfin | Dashboard → API Keys → `+` |
| Jellyseerr | Settings → General → API Key |

Da terminale (usato anche dagli script):

```bash
grep -oP '(?<=<ApiKey>)[^<]+' data/radarr/config.xml
grep -oP '(?<=<ApiKey>)[^<]+' data/sonarr/config.xml
grep -oP '(?<=<ApiKey>)[^<]+' data/prowlarr/config.xml
jq -r '.main.apiKey' data/jellyseerr/settings.json
```

## 3.2 qBittorrent ⚙️

**http://IP_DEL_SERVER:8080**

1. Al primo avvio Docker genera una password temporanea:

   ```bash
   docker compose logs qbittorrent | grep -i "temporary password"
   ```

   Accedi con utente `admin` e quella password.

2. **Tools → Options → WebUI**
   - *Username*: `admin`
   - *Password*: una password robusta (salvala anche in `QBIT_PASSWORD` nel `.env`)
   - *Bypass authentication for clients on localhost*: attivalo **solo** se usi
     il port forwarding (serve al comando automatico di Gluetun). È sicuro:
     vale solo per il traffico interno al container.
   - *Bypass authentication for clients in whitelisted IP subnets*: lascia disattivato.

3. **Tools → Options → Downloads**
   - *Save files to location*: `/data/downloads/complete`
   - *Keep incomplete torrents in*: `/data/downloads/incomplete`
   - *Run external program on torrent completion*: lascia vuoto (se ne occupa Radarr)

4. **Tools → Options → Downloads → Saving management**
   - *Default torrent management mode*: `Manual`
   - *Watched folder*: `/data/downloads/torrents`
   - *Pre-allocate disk space*: disattivato (più veloce sui filesystem moderni)

5. **Tools → Options → Connection**
   - *Port used for incoming connections*: `6881`
   - *Use UPnP / NAT-PMP*: disattivato
   - *Global maximum number of connections*: 300-500 (non esagerare con la VPN)

6. **Tools → Options → BitTorrent**
   - *Torrent queueing*: attivo
   - *Maximum active downloads*: 3-5 (mantieni il rapporto semi/leech sano)

> Se cambi la porta di ascolto, aggiorna anche `FIREWALL_INPUT_PORTS` e
> `QBIT_TORRENT_PORT` in `.env` e riavvia lo stack.

## 3.3 Radarr (Film) ⚙️

**http://IP_DEL_SERVER:7878**

### a) Root folder
Settings → Media Management → *Add Root Folder* → `/data/media/movies`

### b) Gestione file (importante per hardlink e sottotitoli)
Settings → Media Management:
- *Show Advanced* (in alto)
- ✅ *Use Hardlinks instead of Copy*
- ✅ *Import Extra Files* — *File extensions*: `srt,sub,idx,ass,ssa`
- ✅ *Unmonitor Deleted Movies*
- ❌ *Recycle Bin* (opzionale, consuma spazio)
- *Movie Naming*: lascia il default, oppure usa lo schema
  `{Movie Title} ({Release Year}) {Quality Full}`

### c) Download client
Settings → Download Clients → `+` → **qBittorrent**
- Name: `qBittorrent`
- Host: `gluetun`
- Port: `8080`
- Username / Password: quelle della WebUI di qBittorrent (usa **Test**)
- Category: `radarr`
- *Remove Completed*: **disattivato** (lascia seminare qBittorrent)
- *Remove Failed*: attivato
- *Post-Import Category*: vuoto

> Non serve alcun **Remote Path Mapping**: i percorsi dentro Radarr e
> qBittorrent sono identici (`/data/downloads/...`), quindi l'import è diretto.

### d) Indexer
Normalmente **non si configurano qui**: li aggiunge Prowlarr (§3.5).
Se preferisci il controllo manuale, Settings → Indexers → `+` (sconsigliato:
perdi la sincronizzazione automatica).

### e) Profilo di qualità e lingua
Settings → Profiles:
- Profilo consigliato per iniziare: `HD-1080p` (o `Ultra-HD` se hai banda e
  spazio per il 4K). Personalizzalo seguendo i criteri di qualità che preferisci.
- *Languages*: `Italian` (o `Original`) per evitare release in lingue indesiderate.

## 3.4 Sonarr (Serie TV) ⚙️

**http://IP_DEL_SERVER:8989** — stessi passaggi di Radarr, con queste differenze:

| Impostazione | Valore |
|---|---|
| Root folder | `/data/media/tv` |
| Download client | qBittorrent, host `gluetun`, porta `8080` |
| Category | `sonarr` |
| Media Management | ✅ Hardlink, ✅ Import Extra Files |
| Naming | `{Series Title} - S{season:00}E{episode:00} - {Episode Title}` |
| Profilo | `HD-1080p` (o `WEB-DL 1080p`) |

Consiglio: attiva *Series → Seasons → Monitor: Future Episodes* per le serie in
corso, così i nuovi episodi vengono scaricati automaticamente.

## 3.5 Prowlarr (Indexer) ⚙️

**http://IP_DEL_SERVER:9696**

### a) Proxy FlareSolverr (solo se serve)
Settings → Indexer Proxies → `+` → **FlareSolverr**
- Name: `FlareSolverr`
- Tags: crea il tag `flaresolverr` e assegnalo
- Host: `http://flaresolverr:8191`
- Request Timeout: `60`

Poi, nell'indexer che richiede Cloudflare, aggiungi il tag `flaresolverr` nel
campo *Tags*: Prowlarr userà il proxy solo per quello.

### b) Indexer
Indexers → `Add Indexer` → cerca il tracker → credenziali → **Test** → Save.
Ripeti per ogni tracker a cui sei iscritto.

### c) Collegamento a Radarr e Sonarr (il cuore del sistema)
Settings → Apps → `+`:

**Radarr**
- Prowlarr Server: `http://prowlarr:9696`
- Radarr Server: `http://radarr:7878`
- API Key: quella di Radarr (§3.1)
- Sync Level: `Full Sync`
- Test → Save

**Sonarr**
- Prowlarr Server: `http://prowlarr:9696`
- Sonarr Server: `http://sonarr:8989`
- API Key: quella di Sonarr
- Sync Level: `Full Sync`
- Test → Save

Da questo momento ogni indexer aggiunto in Prowlarr compare automaticamente in
Radarr e Sonarr (Categories e *Sync Categories* vengono mappate da sole).

### d) Verifica
Settings → Apps → *Test All*. In Radarr/Sonarr → Settings → Indexers devono
comparire gli stessi tracker, con la dicitura "Added from Prowlarr".

## 3.6 Jellyfin ⚙️

**http://IP_DEL_SERVER:8096**

### a) Procedura guidata
1. Lingua: **Italiano**
2. Utente amministratore: nome + password robusta (le stesse che hai messo in
   `JELLYFIN_ADMIN_USER` / `JELLYFIN_ADMIN_PASSWORD`)
3. *Enable remote connections*: puoi lasciarlo attivo, tanto la porta non è
   esposta su Internet

### b) Librerie
Dashboard → Libraries → *Add Media Library*:

| Nome | Tipo | Cartella |
|---|---|---|
| Film | Movies | `/data/media/movies` |
| Serie TV | Shows | `/data/media/tv` |

Impostazioni consigliate per la libreria Film:
- *Preferred metadata language*: `Italian` (o `English` per locandine più ricche)
- *Enable real time monitoring*: ✅
- *Enable chapter image extraction*: ❌ (rallenta la scansione)
- *Download images in advance*: ✅

Per la libreria Serie TV:
- ✅ *Season folders*, ✅ *Real time monitoring*
- Language: `Italian`

### c) Riproduzione
Dashboard → Playback:
- *Transcoding*: se hai una GPU, abilita l'accelerazione hardware
  (vedi [02-installazione.md §2.7](02-installazione.md#27-opzioni-avanzate))
- *Streaming → Internet streaming bitrate limit*: `100 Mbps` se sei in LAN
- *Transcoding thread count*: `Auto`

Dashboard → DLNA:
- Abilita **DLNA server** se vuoi usare VLC su Fire TV tramite UPnP
  (vedi [06-vlc-fire-tv.md](06-vlc-fire-tv.md))

### d) API key (per VLC o per collegamenti manuali) ⚙️
Dashboard → API Keys → `+` → nome `VLC` → copia il token: serve per costruire gli
URL di streaming diretto (vedi [06-vlc-fire-tv.md](06-vlc-fire-tv.md)).

> **Jellyseerr non ha bisogno di questa chiave**: al primo accesso crea da solo
> una API key Jellyfin chiamata `Seerr` e la salva nelle proprie impostazioni.

## 3.7 Jellyseerr (interfaccia di richieste) ⚙️

**http://IP_DEL_SERVER:5055**

### a) Configurazione iniziale
1. *Sign in with Jellyfin*
2. **Jellyfin URL**: `jellyfin` — il modulo mostra già il prefisso `http://`,
   quindi **non** digitare `http://jellyfin` (otterresti `http://http://jellyfin`)
3. **Port**: `8096` — *Use SSL*: ❌ — *URL Base*: vuoto
4. Username: `admin` (il tuo amministratore Jellyfin) — Password: la stessa
5. *Sign In* → *Finish Setup*

Jellyseerr crea in un solo passaggio l'utente amministratore, la sessione, la
API key Jellyfin e la configurazione del server. Non serve incollare nulla.

### b) Librerie Jellyfin
Settings → Jellyfin: premi *Sync Libraries* e abilita le librerie **Film** e
**Serie TV**. Serve a far comparire correttamente lo stato *Available* e la
sezione *Recently Added*.

### c) Radarr
Settings → Services → Radarr → *Add Radarr Server*:
- Default Server: ✅
- Server Name: `Radarr`
- Hostname: `radarr` — Port: `7878`
- *Use SSL*: ❌ — *URL Base*: vuoto
- API Key: quella di Radarr
- Quality Profile: `HD-1080p`
- Root Folder: `/data/media/movies`
- Minimum Availability: `Released`
- Tags: `radarr` (opzionale, utile per le richieste 4K)

### d) Sonarr
Settings → Services → Sonarr → *Add Sonarr Server*:
- Default Server: ✅
- Server Name: `Sonarr`
- Hostname: `sonarr` — Port: `8989`
- API Key: quella di Sonarr
- Quality Profile: `HD-1080p`
- Root Folder: `/data/media/tv`
- Language Profile: `Italian` (solo Sonarr v3; v4 non la richiede)
- Tags: `sonarr`

### e) Utenti e permessi
Settings → Users → *Import Jellyfin Users*: importa gli utenti di Jellyfin e
decidi chi può solo richiedere e chi può anche amministrare.

### f) Notifiche (opzionale)
Settings → Notifications: aggiungi Webhook/Discord/Telegram per sapere quando un
titolo è disponibile.

## 3.8 Verifica finale del wiring

```bash
./scripts/healthcheck.sh      # container, HTTP, VPN, storage
python3 scripts/bootstrap.py --only=prowlarr,jellyfin,jellyseerr   # controlla che sia tutto a posto
```

Poi fai la **prova completa**:

1. Jellyseerr → cerca un film → *Richiedi*.
2. Jellyseerr → *Requests*: stato `Pending` → `Processing` → `Available`.
3. Radarr → *Activity → Queue*: il torrent appare in download.
4. qBittorrent → il torrent scarica (controlla che l'IP pubblico sia quello VPN).
5. A fine download Radarr importa il file in `/data/media/movies`.
6. Jellyfin → *Libraries* → il film appare entro pochi secondi.
7. Riproduci da browser, app Jellyfin o VLC.

Se un passaggio non funziona, la tabella diagnostica è in
[07-operazioni-manutenzione.md](07-operazioni-manutenzione.md#75-il-flusso-si-interrompe-diagnosi-a-ritroso).
