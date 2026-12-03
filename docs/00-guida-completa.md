# 00 - Guida completa: da zero a "Netflix personale" funzionante

Questa è la guida **unica e sequenziale**: 11 fasi, ognuna con il comando da
eseguire e il modo per verificare che sia andata a buon fine. Se hai perso il
filo, salta all'[Appendice A](#appendice-a--dove-sono-arrivato) per sapere a che
punto sei.

Valori usati negli esempi (sostituisci con i tuoi):

| Voce | Valore di esempio |
|---|---|
| Directory dello stack | `/srv/media-stack` |
| IP del server | `192.168.1.50` |
| Utente/proprietario dei file | `1000:1000` (il tuo `id`) |

---

## Fase 0 - Mappa del sistema

```
   ┌──────────────┐  richiesta   ┌──────────┐   ricerca   ┌────────────┐
   │  Jellyseerr  │ ───────────► │  Radarr  │ ──────────► │  Prowlarr  │
   │  :5055       │              │  :7878   │ ◄────────── │  :9696     │
   └──────┬───────┘              │  Sonarr  │   release   └────────────┘
          │                      │  :8989   │
          │ catalogo             └────┬─────┘
          ▼                           │ magnet
   ┌──────────────┐            ┌──────▼──────────┐      ┌──────────────┐
   │   Jellyfin   │ ◄──────────│   qBittorrent   │◄─────│   Gluetun    │
   │   :8096      │  hardlink  │ (rete di Gluetun)│tunnel│ (VPN+kill-   │
   └──────┬───────┘            └─────────────────┘      │  switch)     │
          │ streaming                                   └──────────────┘
          ▼
   ┌─────────────────────────────┐
   │ Fire TV: app Jellyfin / VLC │
   └─────────────────────────────┘
```

Percorsi sul disco (tutti sotto `/srv/media-stack`, che è **alla radice del
filesystem**, non nella tua home):

```
/srv/media-stack/
├── .env                      <- le tue chiavi e password (mai in Git)
├── docker-compose.yml
├── data/                     <- configurazioni e database dei servizi
├── media/movies  media/tv    <- LIBRERIA FINALE (Jellyfin legge da qui)
├── downloads/complete|incomplete|torrents
└── scripts/  docs/
```

---

## Fase 1 - Requisiti

```bash
docker compose version                 # deve rispondere v2.x
ls -l /dev/net/tun                     # necessario per la VPN
groups | grep -o docker                # se manca: vedi sotto
```

Se `docker` richiede `sudo` ogni volta:

```bash
sudo usermod -aG docker $USER && newgrp docker
```

**Verifica**: `docker ps` funziona senza `sudo`.

---

## Fase 2 - Installazione dei file

```bash
cd ~/Hackflix
sudo ./scripts/install.sh --puid "$(id -u)" --pgid "$(id -g)"
```

Crea la struttura, copia i file, genera `.env` e imposta i permessi.
È idempotente: se lo stack è già installato **aggiorna solo i file
dell'infrastruttura** (conservando un `.bak`), non tocca mai `.env` né
`docker-compose.override.yml`.

**Verifica**:

```bash
ls /srv/media-stack                 # docker-compose.yml, .env, data, media, downloads, scripts, docs
grep -E '^(PUID|PGID)=' /srv/media-stack/.env    # devono essere il tuo utente, NON 0
```

> Se `PUID` o `PGID` sono `0`: `sudo ./scripts/install.sh --puid "$(id -u)" --pgid "$(id -g)"`

---

## Fase 3 - Chiavi VPN (Mullvad)

1. <https://mullvad.net/it/account/wireguard-config> → genera → scarica lo ZIP
2. Importa:

```bash
cd /srv/media-stack
./scripts/mullvad-setup.sh ~/Downloads
```

Accetta lo ZIP, un `.json`, un `.conf` o una **directory** (cerca dentro).
Imposta `WIREGUARD_PRIVATE_KEY`, `WIREGUARD_ADDRESSES` (solo IPv4), svuota i
campi che con Mullvad non servono e disattiva il port forwarding.

**Verifica**:

```bash
grep -E '^WIREGUARD_' /srv/media-stack/.env      # chiave di 44 caratteri e indirizzo /32
```

---

## Fase 4 - Le quattro variabili del `.env` che contano

```bash
nano /srv/media-stack/.env
```

| Variabile | Cosa metterci |
|---|---|
| `PUID` / `PGID` | il tuo `id -u` : `id -g` |
| `QBIT_PASSWORD` | la password che vuoi per qBittorrent |
| `JELLYFIN_ADMIN_USER` | **il nome utente che hai creato in Jellyfin** (es. `tuoutente`, non `admin`) |
| `JELLYFIN_ADMIN_PASSWORD` | la password di quell'utente Jellyfin |

> `JELLYFIN_ADMIN_USER` è la variabile che si sbaglia più spesso: se non
> corrisponde a un utente **amministratore** reale di Jellyfin, il wiring
> automatico non potrà creare le librerie né inizializzare Jellyseerr.

**Verifica**: `grep -E '^(QBIT_PASSWORD|JELLYFIN_ADMIN_USER|JELLYFIN_ADMIN_PASSWORD)=' /srv/media-stack/.env`

---

## Fase 5 - Avvio dello stack

> **Regola d'oro: esegui sempre `docker compose` da `/srv/media-stack`.**
> Se lo esegui dalla cartella del repository (che ha il `docker-compose.yml` ma
> non il `.env`) il container viene ricreato con variabili **vuote** e Gluetun si
> ferma con `private key is not set`.

```bash
cd /srv/media-stack
docker compose up -d
docker compose ps
```

Ordine atteso: `gluetun` diventa `healthy` (10-30 s) → `qbittorrent` parte
(subordinato a Gluetun) → gli altri in 20-60 s.

**Verifica**: in `docker compose ps` tutti `Up`; i servizi con healthcheck
`healthy`.

---

## Fase 6 - Verifica della VPN (consigliata prima di scaricare)

> Con `VPN_ENABLED=false` non c'è un tunnel da verificare: lo script salta i
> controlli con un avviso. Vedi
> [04-vpn-gluetun.md §4.6.1](04-vpn-gluetun.md#461-senza-vpn).

```bash
cd /srv/media-stack
./scripts/verify-vpn.sh
```

Deve stampare che l'IP del tunnel è **diverso** da quello di casa.

Se Gluetun non è `healthy`:

```bash
./scripts/diagnose-gluetun.sh
```

**Dopo ogni modifica al `.env`**: le variabili si applicano alla **creazione**
del container, quindi serve

```bash
cd /srv/media-stack && docker compose up -d --force-recreate gluetun qbittorrent
```

(`docker compose restart` non basta.)

---

## Fase 7 - Wiring automatico dei servizi

```bash
python3 scripts/bootstrap.py
```

In un solo passaggio:

1. **qBittorrent** → cartella download `/data/downloads/complete`, incompleti
   `/data/downloads/incomplete`, cartella sorvegliata `/data/downloads/torrents`,
   password della WebUI;
2. **Radarr** → root folder `/data/media/movies`, client qBittorrent
   (`http://gluetun:8080`), hardlink e importazione sottotitoli;
3. **Sonarr** → root folder `/data/media/tv`, client qBittorrent, hardlink;
4. **Prowlarr** → collega Radarr e Sonarr (sync degli indexer) + proxy FlareSolverr;
5. **Jellyfin** → procedura guidata (se serve), librerie *Film* e *Serie TV*;
6. **Jellyseerr** → inizializzazione, Jellyfin collegato, Radarr e Sonarr aggiunti.

### Se usi Jellyfin 10.12 o 12

Da Jellyfin 10.12 in poi `EnableLegacyAuthorization` è `false` per default: i
client che usano il vecchio header di autorizzazione (fra cui **Jellyseerr
2.7.3**) non riescono più ad autenticarsi, con errori generici tipo *"Something
went wrong"*. Due soluzioni, entrambe supportate da questo stack:

```bash
# A) immagine aggiornata del progetto rinominato Seerr (consigliata)
echo 'JELLYSEERR_IMAGE=ghcr.io/seerr-team/seerr' >> /srv/media-stack/.env
cd /srv/media-stack && docker compose pull jellyseerr && docker compose up -d jellyseerr

# B) oppure abilita l'autorizzazione legacy in Jellyfin (utile anche per altre app datate)
python3 scripts/bootstrap.py --fix-jellyfin-legacy-auth
```

Il comando B ferma Jellyfin, imposta `<EnableLegacyAuthorization>true</...>` in
`system.xml` (con backup), riavvia e verifica il login.

### Se la password dell'amministratore Jellyfin non è più quella nel `.env`

Prima cosa, la diagnosi esatta (prova il login dal vivo, senza Docker):

```bash
python3 scripts/status.py
```

- **`password di 'X' ERRATA (HTTP 401)`** → `JELLYFIN_ADMIN_PASSWORD` non è la
  password dell'utente Jellyfin. Due strade:
  - **azzerare Jellyfin** (veloce se non hai ancora librerie né cronologia: la
    configurazione viene *spostata* in un backup, i media non si toccano):
    ```bash
    python3 scripts/bootstrap.py --reset-jellyfin
    python3 scripts/bootstrap.py --only=jellyfin,jellyseerr
    ```
    `--only=jellyfin` rifà la procedura guidata creando l'utente
    `JELLYFIN_ADMIN_USER` con la password del `.env`, e crea le librerie.
  - **reimpostarla dal web** (se vuoi conservare utenti e cronologia): apri
    Jellyfin, nella pagina di login usa *Password dimenticata*; essendo nella
    rete locale Jellyfin permette il cambio (in alternativa crea
    `data/jellyfin/passwordreset.txt` e usa il PIN che vi è scritto). Poi
    aggiorna `JELLYFIN_ADMIN_PASSWORD` nel `.env`.
- **`Jellyfin rifiuta l'header legacy (HTTP 400/404)`** → è il caso Jellyfin
  10.12+/12: usa `JELLYSEERR_IMAGE=ghcr.io/seerr-team/seerr` (già il default)
  oppure `python3 scripts/bootstrap.py --fix-jellyfin-legacy-auth`.
- **`login Jellyfin riuscito`** → le credenziali sono giuste: se il wiring
  fallisce ancora, il problema è altrove.

### Se la password della WebUI di qBittorrent non è più quella nel `.env` (o
qBittorrent ha bannato l'IP dopo troppi tentativi), c'è un comando di recupero:

```bash
python3 scripts/bootstrap.py --reset-qbit-password   # riscrive l'hash della password nel
                                                     # file di qBittorrent e verifica il login
python3 scripts/bootstrap.py --only=radarr,sonarr    # riallinea le credenziali negli *arr
```

Il reset **non dipende dai log**: calcola l'hash della password con gli stessi
parametri di qBittorrent (PBKDF2-HMAC-SHA512, 100000 iterazioni, 64 byte) e lo
scrive in `qBittorrent.conf` con un backup. Il container viene fermato prima e
riavviato dopo, e il login viene verificato.

È idempotente: rilanciarlo non duplica nulla. Fasi singole:

```bash
python3 scripts/bootstrap.py --only=qbittorrent
python3 scripts/bootstrap.py --only=jellyfin
python3 scripts/bootstrap.py --only=jellyseerr
python3 scripts/bootstrap.py --dry-run          # mostra senza scrivere
```

**Verifica**: `python3 scripts/status.py` → tutte le voci verdi tranne gli indexer.

---

## Fase 8 - Indexer in Prowlarr (unico passaggio manuale)

Nessun automatismo può conoscere i tracker a cui sei iscritto.

1. Apri `http://192.168.1.50:9696`
2. **Indexers → Add Indexer** → cerca il tracker → inserisci le credenziali
   (passkey/API key) → **Test** → **Save**
3. Se il tracker è protetto da Cloudflare serve FlareSolverr, e serve **il tag
   su entrambi i lati**: il proxy si applica *solo* agli indexer che portano lo
   stesso tag. Senza tag il proxy **non viene mai usato** e l'indexer continua a
   fallire con `blocked by CloudFlare Protection` (nei log di Prowlarr la parola
   `flaresolverr` non compare affatto).

   ```bash
   # 1. assegna il tag 'flaresolverr' al proxy (idempotente)
   python3 scripts/bootstrap.py --only=prowlarr

   # 2. aggiungi lo stesso tag all'indexer: Indexers -> il tuo tracker -> Tags
   ```

   **Come verificare che il proxy venga davvero usato**:

   ```bash
   grep -ic flaresolverr /srv/media-stack/data/prowlarr/logs/prowlarr.debug.txt
   docker compose logs --tail=40 flaresolverr    # deve mostrare la richiesta e l'esito
   ```

   Se dopo il fix l'indexer funziona, `flaresolverr` compare nei log di Prowlarr.
   Se compare ma il test fallisce ancora, il problema è nel challenge di
   Cloudflare: guarda i log di FlareSolverr (a volte serve più RAM: il browser
   headless ne consuma molta) e valuta un indexer diverso — alcuni tracker
   pubblici come 1337x sono notoriamente ostili a questo approccio.

Prowlarr sincronizza automaticamente gli indexer verso Radarr e Sonarr.
Aggiungi solo tracker a cui sei legittimamente iscritto e rispetta le loro regole.

**Verifica che la sincronizzazione sia avvenuta** (dopo qualche secondo):

```bash
# gli stessi indexer devono comparire in Radarr e Sonarr
grep -o '<Name>[^<]*' /srv/media-stack/data/radarr/radarr.db 2>/dev/null | head -1
python3 - <<'EOF'
import sqlite3
for svc in ("prowlarr", "radarr", "sonarr"):
    con = sqlite3.connect(f"file:/srv/media-stack/data/{svc}/{svc}.db?mode=ro", uri=True)
    try:
        righe = con.execute("SELECT Name FROM Indexers").fetchall()
        print(f"  {svc}: {[r[0] for r in righe] or 'nessun indexer'}")
    except Exception as e:
        print(f"  {svc}: {type(e).__name__}")
    con.close()
EOF
```

Oppure dalle interfacce web: Prowlarr → *Indexers*, e Radarr/Sonarr →
*Settings → Indexers* (deve comparire la dicitura "Added from Prowlarr").

Senza indexer il flusso si ferma al passo 2: Jellyseerr accetta la richiesta,
Radarr non trova nessuna release e il download non parte mai.

---

## Fase 9 - Prova completa end-to-end

| # | Passo | Dove controllare |
|---|---|---|
| 1 | Cerca un film e premi *Richiedi* | Jellyseerr `:5055` |
| 2 | La richiesta passa a *Processing* | Jellyseerr → Requests |
| 3 | Il torrent compare in coda | Radarr → Activity → Queue |
| 4 | Il download procede | qBittorrent `:8080` |
| 5 | Import nella libreria | Radarr → Activity → History |
| 6 | Il film appare con locandina | Jellyfin `:8096` |
| 7 | Riproduzione | browser, app Jellyfin o VLC |

Se qualcosa si blocca, la diagnosi a ritroso punto per punto è in
[07-operazioni-manutenzione.md](07-operazioni-manutenzione.md#75-il-flusso-si-interrompe-diagnosi-a-ritroso).

---

## Fase 10 - Fire TV

**Consigliato: app Jellyfin** (Amazon Appstore) → *Add Server* →
`http://192.168.1.50:8096` → accedi.

**Alternativa: VLC** con URL diretto (serve la API key):

```
http://192.168.1.50:8096/Videos/ITEM_ID/stream?static=true&ApiKey=LA_TUA_API_KEY
```

`ITEM_ID` è il valore `id=` nella barra degli indirizzi della pagina del film.
Dettagli (DLNA, SMB, sottotitoli, problemi noti) in
[06-vlc-fire-tv.md](06-vlc-fire-tv.md).

---

## Fase 11 - Vita quotidiana

```bash
cd /srv/media-stack
./scripts/status.py          # dove sono arrivato (checklist)
./scripts/healthcheck.sh     # salute completa
./scripts/verify-vpn.sh      # VPN e leak
./scripts/backup.sh          # backup di configurazioni e database
./scripts/update.sh          # aggiorna le immagini Docker
docker compose logs -f radarr
```

Oppure con `make`: `make status`, `make health`, `make vpn-check`, `make backup`,
`make update`, `make logs`, `make urls`.

---

## Appendice A - "Dove sono arrivato?"

```bash
python3 scripts/status.py
```

Legge lo stato reale (container, VPN, cartelle di qBittorrent, root folder e
client degli *arr, indexer di Prowlarr, utenti e librerie di Jellyfin,
inizializzazione di Jellyseerr) e alla fine suggerisce **il prossimo comando**.
È di sola lettura e apre i database in modalità read-only.

---

## Appendice B - Errori già incontrati (e come si risolvono)

| Sintomo | Causa | Soluzione |
|---|---|---|
| Una qualsiasi `./scripts/...` dice `il container 'gluetun' non esiste` ma i container sono su | non hai accesso al socket Docker: nella shell corrente manca il gruppo `docker` | `newgrp docker` (o esci/rientra, o `sudo ./scripts/...`). Verifica: `docker info` |
| `docker compose up -d` → `permission denied ... docker.sock` | idem: la sessione non ha il gruppo `docker` | `newgrp docker`, oppure `sudo docker compose up -d` |
| qBittorrent: `Failed to restore torrent. Files were probably moved or storage isn't accessible` e Radarr in `warning` con `qBittorrent is reporting missing files` | **1)** hai cambiato `DOWNLOADS_ROOT`: i file in corso sono rimasti sul percorso vecchio. **2)** il filesystem di `DOWNLOADS_ROOT` è in sola lettura | 1) rimuovi il torrent in errore (Radarr → Queue, oppure qBittorrent) e rilancia la ricerca: il nuovo download parte sul percorso nuovo. 2) verifica con `findmnt "$DOWNLOADS_ROOT"`: se è `ro`, `sudo mount -o remount,rw <mount>` e `docker compose restart qbittorrent` (diagnosi in Appendice B3) |
| Un film scarica 50-60 GB (REMUX 4K) | profilo di qualità `Any`: accetta tutto, Radarr prende il file più grande | `python3 scripts/bootstrap.py --only=jellyseerr` porta il profilo a 1080p; rimuovi il download in corso da Radarr → Queue |
| Prowlarr: `Unable to access X, blocked by CloudFlare Protection` anche con FlareSolverr | il proxy esiste ma **senza tag**: in Prowlarr si applica solo agli indexer con lo stesso tag | `python3 scripts/bootstrap.py --only=prowlarr` e poi assegna il tag `flaresolverr` all'indexer. `python3 scripts/status.py` segnala questo caso |
| bootstrap: login qBittorrent "fallito" ma la password è giusta | qBittorrent ≥ 5 risponde **200/204 senza corpo** al login riuscito (non più `"Ok."`); 401 `Unauthorized` = credenziali errate | aggiorna gli script (`./scripts/install.sh`): la versione corretta riconosce entrambi i formati. Verifica offline: `python3 scripts/status.py` |
| bootstrap: login qBittorrent fallito / "banned" | la password della WebUI non è `QBIT_PASSWORD` (o qBittorrent ha bannato l'IP dopo 5 tentativi) | `python3 scripts/bootstrap.py --reset-qbit-password` (azzera tutto e riallinea), poi `--only=radarr,sonarr` |
| bootstrap: `qBittorrent: GET /api/v2/app/version -> HTTP 403` | bug corretto: la versione veniva chiesta prima del login | aggiorna gli script (`sudo ./scripts/install.sh`) e rilancia `--only=qbittorrent` |
| Jellyseerr: login Jellyfin → "Something went wrong" (o bootstrap: `credenziali Jellyfin rifiutate`) con **Jellyfin 10.12+/12** | Jellyfin disattiva l'header di autorizzazione legacy (`EnableLegacyAuthorization=false`); Jellyseerr 2.7.3 usa solo quello vecchio | **A)** passa all'immagine del progetto rinominato Seerr: `JELLYSEERR_IMAGE=ghcr.io/seerr-team/seerr` nel `.env`, poi `docker compose pull jellyseerr && docker compose up -d jellyseerr`. **B)** oppure abilita l'autorizzazione legacy: `python3 scripts/bootstrap.py --fix-jellyfin-legacy-auth` |
| bootstrap: `autenticato come 'X'` ma poi `GET /Library/VirtualFolders -> 401` | Jellyfin 10.12+/12 ignora gli header legacy (`X-Emby-Token`, `X-Emby-Authorization`): il token va nell'header `Authorization: MediaBrowser ..., Token="..."` | aggiorna gli script (`./scripts/install.sh`): il client ora usa il formato moderno |
| `status.py`: `password di 'X' ERRATA (HTTP 401)` | `JELLYFIN_ADMIN_PASSWORD` diversa dalla password dell'utente Jellyfin | `python3 scripts/bootstrap.py --reset-jellyfin` (Jellyfin vuoto) oppure reimpostala dal web e aggiorna il `.env` |
| bootstrap: `credenziali Jellyfin non valide` | `JELLYFIN_ADMIN_USER/PASSWORD` non corrispondono a un amministratore Jellyfin | `python3 scripts/status.py` elenca gli utenti reali; il messaggio d'errore mostra il comando `curl` per provare il login |
| `private key is not set` nei log di Gluetun | container creato prima dell'import della chiave, **o** `docker compose` eseguito da una cartella senza `.env` | `cd /srv/media-stack && docker compose up -d --force-recreate gluetun qbittorrent` |
| `qBittorrent` non parte, `dependency failed` | Gluetun non è `healthy` | è il kill-switch che funziona: risolvi la VPN |
| qBittorrent scarica ma Radarr non importa | `Session\DefaultSavePath=/downloads/` (default dell'immagine, senza mount) | `python3 scripts/bootstrap.py --only=qbittorrent` |
| `Jellyfin hostname already configured` | Jellyseerr già inizializzato | normale: usa `--only=jellyseerr` o prosegui |
| bootstrap: `credenziali Jellyfin non valide` | `JELLYFIN_ADMIN_USER/PASSWORD` diversi da quelli reali di Jellyfin | correggi il `.env` (controlla con `scripts/status.py`) |
| Radarr copia i file invece di creare hardlink | media e download su filesystem diversi | [05-storage-hardlink.md](05-storage-hardlink.md) |
| Il Fire TV non vede Jellyfin in UPnP/DLNA | il multicast non attraversa la rete bridge di Docker | [06-vlc-fire-tv.md §6.5](06-vlc-fire-tv.md#65-metodo-3---vlc-con-dlnaupnp) |
| VLC dice 401 Unauthorized | URL di streaming senza `ApiKey` | aggiungi `?ApiKey=...` |
| `WARN ... is obsolete` (HEALTH_VPN_DURATION_INITIAL, DOT) | nomi vecchi in Gluetun v3.41 | [04-vpn-gluetun.md §4.10](04-vpn-gluetun.md#410-nomi-di-variabili-aggiornati-in-gluetun-v341) |
| `Pool overlaps with other one` | `STACK_SUBNET` già usata dall'host | cambia `STACK_SUBNET` nel `.env` |

---

## Appendice B2 - Cosa accetta Jellyfin 10.12+/12 (verificato sul sorgente)

Fonte: `Jellyfin.Server.Implementations/Security/AuthorizationContext.cs`.

**Token di autenticazione**, in ordine di lettura:

| Dove | Sempre valido | Solo con `EnableLegacyAuthorization=true` |
|---|---|---|
| Header `Authorization` | ✅ `MediaBrowser ..., Token="..."` | anche scheme `Emby` |
| Header `X-Emby-Authorization` | ❌ | ✅ |
| Header `X-Emby-Token` | ❌ | ✅ |
| Header `X-MediaBrowser-Token` | ❌ | ✅ |
| Query `?ApiKey=` | ✅ | — |
| Query `?api_key=` | ❌ | ✅ |

**Conseguenze pratiche**

- I client che usano solo `X-Emby-Authorization` (Jellyseerr 2.7.3) smettono di
  funzionare: serve l'immagine Seerr v3 (`ghcr.io/seerr-team/seerr`) oppure
  `python3 scripts/bootstrap.py --fix-jellyfin-legacy-auth`.
- Il token va inviato come `Token="..."` **dentro** l'header `Authorization`
  (lo fa `bootstrap.py` dal login in poi).
- Negli URL di streaming per VLC il parametro è **`ApiKey=`** (senza underscore):
  `api_key` è la forma storica e non viene più letta.
- L'endpoint delle librerie resta `GET/POST /Library/VirtualFolders`, l'accesso
  ai media `GET /Videos/{id}/stream`, il login
  `POST /Users/AuthenticateByName`, le chiavi `GET|POST /Auth/Keys`.

## Appendice B3 - Media su un RAID (o su un disco diverso dall'SSD)

I media **non** devono stare sull'SSD di sistema: riempirlo rallenta tutto e
mette a rischio i database dei servizi. Spostarli su un RAID/HDD è un comando:

```bash
cd ~/Hackflix
./scripts/install.sh --media-root /mnt/raid/media --downloads-root /mnt/raid/downloads
cd /srv/media-stack && docker compose up -d --force-recreate
./scripts/healthcheck.sh          # sezione Storage: deve dire "hardlink possibili"
```

Cosa cambia e cosa **non** cambia:

- nel `.env` vengono aggiornati `MEDIA_ROOT` e `DOWNLOADS_ROOT`;
- dentro i container i percorsi restano `/data/media` e `/data/downloads`, quindi
  **la configurazione di Radarr, Sonarr e Jellyfin non va toccata**;
- `DATA_ROOT` resta sull'SSD: database e configurazioni (piccoli e molto
  scritti) stanno bene dove sono;
- media **e** download devono stare **sullo stesso filesystem**, altrimenti
  Radarr copia i file invece di creare hardlink (e lo script te lo segnala).

Dopo lo spostamento, dalla WebUI: Radarr → *Movies* → il film → *Search*, oppure
riavvia i container e lascia che gli *arr riscansionino.

### Se il filesystem è montato in sola lettura

Capita con btrfs: se compare `ro` in `findmnt /mnt/raid` ma `/etc/fstab` dice
`defaults`, il filesystem è stato rimontato in lettura (spesso dopo un errore di
scrittura). Diagnosi e ripristino:

```bash
sudo btrfs device stats /mnt/raid        # contatori di errore per dispositivo
sudo btrfs filesystem usage /mnt/raid    # spazio e profilo RAID
sudo dmesg | grep -i btrfs | tail -30    # perché è passato in sola lettura
sudo mount -o remount,rw /mnt/raid       # tentativo di ripristino
```

Se `device stats` mostra errori, avvia una verifica con riparazione dai mirror:

```bash
sudo btrfs scrub start -B /mnt/raid
sudo btrfs scrub status /mnt/raid
```

### Come leggere `btrfs filesystem usage`

Il valore che spaventa è `Data,RAID10: ... (95.59%)`: **non è il disco pieno**, è
la percentuale di riempimento dei *chunk già allocati*. Se `Device unallocated`
è grande (es. 3 TiB) btrfs alloca nuovi chunk quando serve, e lo spazio davvero
disponibile è `Free (estimated)`. Serve una `btrfs balance` solo quando
`unallocated` si avvicina a zero.

Un filesystem sano risponde così:

```
[/dev/sdb].write_io_errs 0     ← tutti i contatori a 0 su tutti i dischi
Device missing: 0.00B
Data ratio: 2.00               ← RAID10 su 4 dischi: ~metà dello spazio raw
Free (estimated): 1.53TiB
```

### Ottimizzazione per i torrent su btrfs

btrfs usa il copy-on-write, che frammenta molto i file scritti in modo casuale
come i torrent. Disattivalo **sulla cartella dei download** (deve essere vuota
quando lo fai):

```bash
chattr +C /mnt/raid/downloads/complete /mnt/raid/downloads/incomplete
```

I media non ne hanno bisogno. Per la salute del RAID, una `scrub` periodica
mensile è una buona abitudine (`btrfs scrub start -B /mnt/raid`).

## Appendice B4 - Trovare i contenuti in italiano

Il tracker può essere estero: le release con audio italiano ci sono (su 1337x se
ne trovano molte, marcate `ITA`, `iTALiAN`, `MULTI`), ma Radarr/Sonarr di default
non le preferiscono. Si risolve con i **custom format**.

```bash
# crea "Italiano" (+1000) e "Multi audio" (+200) e li assegna ai profili
echo "PREFERRED_LANGUAGE=it" >> /srv/media-stack/.env
python3 scripts/bootstrap.py --only=radarr,sonarr
```

Cosa cambia:

| Impostazione | Effetto |
|---|---|
| Custom format `Italiano` +1000 | una release con `ITA`/`iTALiAN` vince su una in inglese a pari qualità |
| Custom format `Multi audio` +200 | premia le release multi-lingua, senza superare un `ITA` esplicito |
| `upgradeAllowed=true` | un film già scaricato in inglese **viene sostituito** quando esce/compare una versione italiana |
| `cutoffFormatScore=1000` | con un file italiano Radarr smette di cercare: niente download inutili |

Verifica dalla WebUI: Radarr → *Settings → Custom Formats* e *Profiles*; in una
*Interactive Search* la colonna del punteggio mostra `1000` sulle release
italiane. Nei motivi di rifiuto compare `Existing file meets cutoff: Bluray-1080p
[Italiano]` quando il file presente è già in italiano.

**Per più copertura**, aggiungi indexer italiani in Prowlarr (*Indexers → Add
Indexer*, cerca per nome). Prowlarr include:

| Indexer | Accesso |
|---|---|
| Il Corsaro Blu | semi-privato |
| HDTorrents.it, ItaTorrents, ArabaFenice, FutureTorrent, Girotorrent, Shareisland, TrackerZero | privati (invito/registrazione) |

I tracker italiani più noti non presenti nell'elenco ufficiale (Il Corsaro Nero,
MIRCrew, Megamax, TNT) si aggiungono come definizioni **Cardigann** personalizzate
in `data/prowlarr/Definitions/Custom/` (file YAML) oppure come indexer generico
se espongono un feed.

**Per una scelta puntuale**: sulla scheda del film → *Interactive Search* →
ordina per punteggio o filtra il titolo con `ITA` → *Download* (è quello che ho
fatto per *Avengers*).

> I custom format agiscono sul **nome della release**: se l'audio italiano non è
> dichiarato nel titolo, non possono riconoscerlo. In quel caso l'unica strada è
> verificare a mano le tracce audio (in Jellyfin: durante la riproduzione →
> *Audio*) o usare un tracker italiano.

## Appendice C - Ripartire davvero da zero

> ⚠ Distrugge configurazioni, database e cronologia. I media in `media/` non
> vengono toccati **solo** se non cancelli quella cartella.

```bash
cd /srv/media-stack
docker compose down

# opzionale: elimina anche i container del progetto
docker compose down --remove-orphans

# reset totale delle configurazioni (NON tocca media/ e downloads/)
sudo rm -rf /srv/media-stack
sudo rm -rf /srv/media-stack/.env

# nuovo install pulito
cd ~/Hackflix
sudo ./scripts/install.sh --puid "$(id -u)" --pgid "$(id -g)"
```

Poi riparti dalla **Fase 3**.

---

## Appendice D - Checklist finale

- [ ] `docker compose ps`: tutti `Up`, healthcheck `healthy`
- [ ] `./scripts/verify-vpn.sh`: nessun leak
- [ ] `python3 scripts/status.py`: nessuna voce rossa tranne gli indexer
- [ ] Prowlarr: almeno un indexer, sincronizzato a Radarr e Sonarr
- [ ] qBittorrent: `Session\DefaultSavePath=/data/downloads/complete/`
- [ ] Jellyfin: librerie *Film* e *Serie TV* presenti
- [ ] Jellyseerr: inizializzato, Jellyfin + Radarr + Sonarr configurati
- [ ] Una richiesta di prova arriva fino ad *Available*
- [ ] Riproduzione su Fire TV verificata
- [ ] `./scripts/backup.sh` eseguito almeno una volta
