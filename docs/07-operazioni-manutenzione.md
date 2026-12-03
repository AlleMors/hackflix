# 07 - Operazioni quotidiane, manutenzione e troubleshooting

## 7.1 Comandi di tutti i giorni

Tutto è raggiungibile con `make`:

```bash
make                 # elenco dei comandi
make up              # avvia lo stack
make down            # ferma tutto (i dati restano)
make ps              # stato dei container
make logs            # log in streaming di tutti i servizi
make health          # controllo completo
make vpn-check       # verifica VPN/leak
make mullvad FILE=~/Scaricati/mullvad-wireguard-config.zip   # importa le chiavi Mullvad
make backup          # backup di configurazioni e database
make update          # aggiorna le immagini
make bootstrap       # riconfigura le API
make urls            # stampa gli indirizzi delle interfacce
```

Comandi Docker utili:

```bash
docker compose logs -f radarr                 # log di un servizio
docker compose logs --tail=200 sonarr         # ultime 200 righe
docker compose restart prowlarr               # riavvia un servizio
docker compose up -d --force-recreate jellyfin
docker stats                                  # CPU/RAM per container
docker compose exec radarr /bin/bash          # shell dentro il container
```

## 7.2 Aggiornamento

```bash
./scripts/backup.sh                 # 1. backup
./scripts/update.sh                 # 2. pull + riavvio
./scripts/healthcheck.sh            # 3. verifica
./scripts/verify-vpn.sh             # 4. verifica VPN
```

Per un aggiornamento **riproducibile**, fissa le versioni nel `.env` invece di
usare `latest`:

```dotenv
LSIO_TAG=version-2.0.5
GLUETUN_TAG=v3.41.3
JELLYSEERR_TAG=2.1.0
```

Ottieni il valore da Docker Hub (es. `linuxserver/radarr`) e aggiorna quando
decidi tu, non quando decide il tag `latest`.

Aggiornamenti automatici periodici (opzionale, settimanale):

```bash
sudo crontab -e
# ogni domenica alle 04:30
30 4 * * 0 cd /srv/media-stack && ./scripts/update.sh --yes >> backup/update.log 2>&1
```

> Attenzione: aggiornamenti automatici di Jellyfin/Radarr possono introdurre
> regressioni. Con `latest` è meglio un aggiornamento manuale al mese.

## 7.3 Backup e ripristino

### Cosa salvare

| Cosa | Dove | Include |
|---|---|---|
| Configurazioni e database | `data/` | utenti, librerie, indexer, richieste, cronologia |
| Variabili d'ambiente | `.env` | chiavi VPN, credenziali, percorsi |
| Infrastruttura | `docker-compose.yml`, `scripts/`, `docs/` | lo stack stesso |
| Media | `media/` | **non** incluso nei backup: troppo grande, e ricostruibile |

### Creare un backup

```bash
./scripts/backup.sh                     # ferma lo stack, archivia, riavvia
./scripts/backup.sh --keep 14           # conserva gli ultimi 14 archivi
./scripts/backup.sh --output /mnt/nas/backup
```

Ottieni un file `backup/mediastack-AAAAMMGG-HHMMSS.tar.gz` con permessi `600`
(contiene la chiave VPN). Copialo su un supporto esterno o sul cloud.

### Ripristinare

```bash
cd /srv/media-stack
docker compose down

# archivio creato da questo stack
tar -xzf backup/mediastack-20250101-033000.tar.gz

sudo chown -R 1000:1000 data
docker compose up -d
python3 scripts/bootstrap.py            # idempotente: ricontrolla il wiring
```

Dopo un ripristino su un server nuovo, controlla che i percorsi nel `.env`
(`DATA_ROOT`, `MEDIA_ROOT`, `DOWNLOADS_ROOT`) corrispondano a quelli reali.

### Backup automatico su NAS (rsync)

```bash
rsync -aH --delete /srv/media-stack/backup/ /mnt/nas/backup/mediastack/
```

## 7.4 Monitoraggio

```bash
./scripts/healthcheck.sh --quiet && echo OK || echo "PROBLEMA"
```

In cron con notifica via email (richiede `mailutils`):

```bash
*/15 * * * * cd /srv/media-stack && ./scripts/healthcheck.sh --quiet || \
  echo "Hackflix: controllo fallito su $(hostname)" | mail -s "Allarme Hackflix" tu@example.com
```

Controlli periodici consigliati:

| Frequenza | Controllo |
|---|---|
| Ogni 15 min | `healthcheck.sh --quiet` |
| Giornaliero | `verify-vpn.sh` (allarme se l'IP non cambia) |
| Settimanale | spazio disco (`df -h`), log di Radarr/Sonarr |
| Mensile | `update.sh`, verifica dei backup con un ripristino di prova |

## 7.5 Il flusso si interrompe: diagnosi a ritroso

Segui il percorso del contenuto e fermati al primo punto che non torna.

### A. Jellyseerr non manda la richiesta a Radarr

| Verifica | Come |
|---|---|
| Il servizio Radarr è raggiungibile da Jellyseerr? | Settings → Services → Radarr → **Test** |
| Hostname corretto? | deve essere `radarr`, non `localhost` né l'IP dell'host |
| API key corretta? | confronta con `grep -oP '(?<=<ApiKey>)[^<]+' data/radarr/config.xml` |
| Quality profile / root folder selezionati? | senza questi la richiesta resta "Pending" |

### B. Radarr non trova release

| Verifica | Come |
|---|---|
| Radarr ha indexer? | Settings → Indexers: devono esserci i tracker di Prowlarr |
| Gli indexer funzionano? | Prowlarr → Indexers → **Test All** |
| Il titolo esiste su un tracker? | Prowlarr → Search, cerca il titolo |
| Formato/lingua accettati? | Settings → Profiles → controlla *Languages* e i *Custom Formats* |
| Messaggi *Indexer Failure* | Prowlarr → History/Logs: spesso è un tracker che richiede FlareSolverr |

### C. Il torrent non arriva a qBittorrent

| Verifica | Come |
|---|---|
| Radarr vede qBittorrent? | Settings → Download Clients → **Test** (host `gluetun`, porta `8080`) |
| Il firewall di Gluetun lascia passare? | in `.env`: `FIREWALL_INPUT_PORTS=8080` |
| qBittorrent è in esecuzione? | `docker compose ps qbittorrent` |
| Credenziali qBittorrent | devono coincidere con quelle in `QBIT_PASSWORD` |

### D. Non scarica (0 B/s)

```bash
./scripts/verify-vpn.sh
docker exec gluetun wget -qO- https://api.ipify.org    # deve rispondere un IP
```

Se Gluetun risulta **unhealthy** (e qBittorrent resta fermo: è il kill-switch che
funziona), usa la diagnosi automatica: raccoglie configurazione con i segreti
mascherati, esito dell'healthcheck, log e test di rete dentro il namespace VPN, e
propone la causa probabile.

```bash
./scripts/diagnose-gluetun.sh          # oppure: make diagnose
```

| Verifica | Come |
|---|---|
| Nessun seeder | in qBittorrent controlla *Seeds*; prova un'altra release |
| Porta in ascolto non raggiungibile | qBittorrent → *Connection status*: se è "NAT/Firewall", senza port forwarding è normale (influisce ma non blocca) |
| Disco pieno | `df -h` |
| DHT/discovery disattivati | Tools → Options → BitTorrent: attiva DHT, PeX, LSD |
| Provider VPN lento | prova un'altra città in `SERVER_CITIES` |

### E. Il download finisce ma non viene importato

| Verifica | Come |
|---|---|
| Radarr → Activity → Queue | cerca lo stato: *Import Pending*, *Import Failed*, *No files found* |
| I percorsi coincidono? | dentro i container tutto deve stare sotto `/data/...` |
| Hardlink/copia fallita? | log di Radarr: `Permission denied` = PUID/PGID errato |
| Il nome del file è riconoscibile? | attiva *Rename* e i *Custom Formats* corretti |
| Il torrent è ancora in *incomplete*? | qBittorrent → controlla la cartella di salvataggio |

Se l'import è bloccato, in Radarr: *Activity → Queue → Manual Import*, seleziona
la cartella `/data/downloads/complete/...` e importa a mano. Le cause verranno
mostrate nel dettaglio.

### F. Jellyfin non vede il nuovo film

| Verifica | Come |
|---|---|
| Il file è in `/data/media/movies`? | `ls -l media/movies` |
| Jellyfin ha la libreria su quel percorso? | Dashboard → Libraries → *Folders* |
| La scansione è partita? | Dashboard → Scheduled Tasks → *Scan Media Library* → *Run* |
| Real time monitoring attivo? | Libraries → *Enable real time monitoring* |
| Permessi di lettura? | `sudo -u \#1000 test -r media/movies/... && echo leggibile` |

### G. Si vede ma non si riproduce

Vedi [06-vlc-fire-tv.md §6.8](06-vlc-fire-tv.md#68-problemi-tipici-e-soluzioni).
In sintesi: codec non supportato → lascia transcodificare Jellyfin o abilita la
GPU; audio DTS → imposta PCM.

## 7.6 Errori comuni nei log

| Messaggio | Servizio | Significato |
|---|---|---|
| `Unable to connect to indexer` | Radarr/Sonarr | Prowlarr non risponde o l'indexer è giù |
| `Remote path mapping` | Radarr/Sonarr | percorsi diversi tra client e server: rimuovi il mapping e allinea i volumi |
| `Download client unavailable` | Radarr/Sonarr | `http://gluetun:8080` non risponde: controlla Gluetun |
| `Permission denied` | tutti | PUID/PGID errati |
| `database is locked` | Radarr/Sonarr | troppi processi sullo stesso SQLite: riavvia il servizio |
| `DNS resolution failed` | Gluetun | DNS del provider bloccato: cambia server o usa `DOT=off` |
| `no space left on device` | tutti | disco pieno |

## 7.7 Reset di un singolo servizio

Se la configurazione di un servizio è compromessa e vuoi ripartire da zero
**senza toccare media e download**:

```bash
docker compose stop radarr
sudo mv data/radarr data/radarr.bak-$(date +%F)   # conserva una copia
mkdir -p data/radarr && sudo chown 1000:1000 data/radarr
docker compose up -d radarr
python3 scripts/bootstrap.py --only=radarr
```

La stessa procedura vale per `sonarr`, `prowlarr`, `jellyseerr`, `jellyfin`
(quest'ultimo perde utenti e cronologia di visione: valuta un backup prima).

## 7.8 Rotazione delle chiavi

| Cosa | Quando | Come |
|---|---|---|
| API key Radarr/Sonarr/Prowlarr | se sospetti una fuga | Settings → General → *Regenerate*; poi `python3 scripts/bootstrap.py` |
| API key Jellyfin | ogni tanto | Dashboard → API Keys → elimina e ricrea |
| Chiave WireGuard | se sospetti una compromissione | rigenerala dal provider e importala con `./scripts/mullvad-setup.sh` (Mullvad) o aggiorna `.env` |
| Password qBittorrent/Jellyfin | periodicamente | dalle rispettive impostazioni + `.env` |

## 7.9 Prestazioni

| Sintomo | Intervento |
|---|---|
| CPU sempre al 100% | transcodifica: abilita la GPU, altrimenti limita il bitrate dei client |
| RAM esaurita | riduci `Maximum active downloads`, spegni FlareSolverr se inutile |
| Ricerca lenta in Jellyseerr | aggiungi meno indexer / disabilita quelli morti |
| qBittorrent lento | attiva il port forwarding, riduci le connessioni globali, scegli un server VPN vicino |
| Scansione Jellyfin lenta | disabilita *Chapter image extraction*, limita i metadati |

Limiti di risorse per container (opzionale, in `docker-compose.yml`):

```yaml
    deploy:
      resources:
        limits:
          cpus: "2.0"
          memory: 2g
```

## 7.10 Log e spazio

I log Docker sono già limitati a 10 MB x 3 file per container
(`x-logging` nel compose). Se vuoi ridurli:

```bash
docker compose logs > /dev/null      # non serve: i log restano nei file json
docker system df                     # quanto occupa Docker
docker image prune -f                # immagini orfane
docker builder prune -f              # cache di build
```

Pulizia interna dei servizi: Radarr/Sonarr → Settings → General → *Log Level:
Info* (non Debug in produzione) e *Cleanup* periodico in System → Tasks.

## 7.11 Checklist di fine configurazione

- [ ] `docker compose ps` → tutti `Up`, i servizi con healthcheck `healthy`
- [ ] `./scripts/verify-vpn.sh` → nessun leak
- [ ] `./scripts/healthcheck.sh` → tutto verde, hardlink possibili
- [ ] Prowlarr → Apps: Radarr e Sonarr collegati e testati
- [ ] Radarr/Sonarr → Download Clients: qBittorrent verde
- [ ] Jellyfin: librerie Film e Serie TV popolate
- [ ] Jellyseerr: una richiesta di prova completata fino ad *Available*
- [ ] Prova di riproduzione su Fire TV (app Jellyfin o VLC)
- [ ] `./scripts/backup.sh` eseguito almeno una volta
- [ ] Media e download sullo stesso filesystem (healthcheck, sezione Storage)
