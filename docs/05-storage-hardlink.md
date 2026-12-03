# 05 - Storage, hardlink e organizzazione dei file

Questa è la parte che, se sbagliata, fa perdere ore (e centinaia di GB).
Leggila prima di riempire il disco.

## 5.1 Il principio: un solo filesystem

```
/data/media/movies     <- libreria finale (Jellyfin la legge da qui)
/data/media/tv
/data/downloads/complete   <- Radarr/Sonarr importano da qui
/data/downloads/incomplete
/data/downloads/torrents   <- cartella sorvegliata (.torrent spediti qui)
```

Dentro **ogni** container questi percorsi hanno lo stesso nome e puntano alle
stesse directory dell'host. È questo che permette a Radarr di "spostare" un file
da `/data/downloads/complete` a `/data/media/movies` **senza copiarlo**.

Quando il file deve essere rinominato/riorganizzato, il sistema operativo
distingue due casi:

| Situazione | Cosa fa il sistema | Costo |
|---|---|---|
| Stesso filesystem, stessa partizione | `rename()` — spostamento istantaneo | 0 byte, millisecondi |
| Filesystem diversi | copia + delete | tempo pieno + spazio doppio temporaneo |

Con i torrent si aggiunge un terzo caso, il **hardlink**:

| Situazione | Cosa fa Radarr | Spazio occupato |
|---|---|---|
| Hardlink abilitato (stesso fs) | crea un secondo nome per lo stesso inode | 0 byte in più |
| Hardlink non possibile | copia il file | spazio doppio |

Con l'hardlink hai il file "ordinato" in `media/` **e** il torrent che continua
a seminare in `downloads/`: sono lo stesso dato fisico. Quando qBittorrent
raggiunge il rapporto desiderato e cancella il torrent, la copia in `media/`
resta intatta.

> Senza hardlink e con filesystem diversi, un film da 40 GB occupa 80 GB durante
> l'operazione e richiede minuti di copia. Con hardlink: 0 byte e istantaneo.

## 5.2 Verifica pratica

```bash
# 1. media e downloads sullo stesso device?
stat -c '%d %n' media downloads
# devono stampare lo stesso numero

# 2. il file importato è un hardlink?
ls -li media/movies/Nome\ Film\ \(2024\)/*.mkv data/../downloads/complete/*/*.mkv
# la seconda colonna (link count) deve essere >= 2 per il file in media/

# 3. controllo integrato
./scripts/healthcheck.sh     # sezione "Storage"
```

Se Radarr copia invece di creare hardlink, nei log trovi:

```
Import failed, path does not exist or is not accessible by Radarr
```
oppure un import molto lento con uso di disco temporaneamente doppio.

Cause tipiche:

1. `MEDIA_ROOT` e `DOWNLOADS_ROOT` su partizioni diverse;
2. `copyUsingHardlinks` disattivato (Settings → Media Management in Radarr/Sonarr);
3. **Remote Path Mapping** configurato inutilmente;
4. download client che salva in un percorso diverso da `/data/downloads/...`
   (es. `/downloads` — percorso che nei container non esiste più);
5. filesystem che non supporta gli hardlink (FAT/exFAT, alcune configurazioni NFS/SMB).

## 5.3 Layout su NAS e dischi multipli

Se hai più dischi, mantieni un solo punto di mount che contiene **sia** media
sia downloads:

```
/mnt/pool/                  <- unico filesystem (anche via mergerfs/unraid pool)
├── media/
│   ├── movies/
│   └── tv/
└── downloads/
    ├── complete/
    ├── incomplete/
    └── torrents/
```

```dotenv
DATA_ROOT=/srv/media-stack/data
MEDIA_ROOT=/mnt/pool/media
DOWNLOADS_ROOT=/mnt/pool/downloads
```

**Synology:** il pool condiviso è `/volume1`. Usa `/volume1/media` e
`/volume1/downloads` (entrambi sul pool) e non una cartella di rete montata.
**Unraid:** `/mnt/user/media` e `/mnt/user/downloads` (stesso array).
**TrueNAS SCALE:** `/mnt/pool/media` e `/mnt/pool/downloads`.

> Se usi NFS/SMB per i media ma i download sono locali, gli hardlink non
> funzioneranno mai. In quel caso conviene un *atomic move*: monta la cartella
> di rete come `media` **e** fai scaricare direttamente nella stessa rete.

## 5.4 Permessi

Tutto dipende da PUID/PGID:

```bash
# Controlla chi possiede i file dopo il primo download
ls -ln media/movies
```

I file devono appartenere a `PUID:PGID` del `.env`. Se vedi `root root`, hai
sbagliato PUID/PGID oppure la directory non era scrivibile: correggi con

```bash
sudo chown -R 1000:1000 /srv/media-stack/media /srv/media-stack/downloads
docker compose restart radarr sonarr qbittorrent jellyfin
```

`UMASK=002` (default) fa sì che i file siano scrivibili anche dal gruppo: utile
quando Jellyfin e Radarr girano con utenti diversi.

## 5.5 Cosa fa Radarr quando importa

1. **Hardlink + rename** del file dal download alla libreria, con il nome
   normalizzato (`Film (2024) [1080p x265].mkv`).
2. Import dei file extra (sottotitoli `.srt`, `.sub`, `.idx`).
3. Se il torrent era in una sottocartella, la struttura viene appiattita.
4. Se il download è fallito, il torrent viene rimosso da qBittorrent.

Per questo il *Download Client* va configurato senza **Remote Path Mapping** e
con *Remove Completed* **disattivato** (lo fa `scripts/bootstrap.py`).

## 5.6 Spazio: quanto lasciare libero

- Mantieni almeno il **10%** libero: SQLite e i filesystem soffrono quando il
  disco è pieno, e Jellyfin non riesce a generare le anteprime.
- I download **incomplete** possono occupare quanto un intero film: non contare
  solo lo spazio della libreria.
- `data/` cresce con i metadati: 1-5 GB ogni 1000 titoli (immagini, capitoli,
  sottotitoli).

Controlli periodici:

```bash
df -h /mnt/pool
du -sh /srv/media-stack/data/*
```

## 5.7 Nomi e organizzazione della libreria

Jellyfin riconosce automaticamente i file se seguono uno schema corretto.
Radarr/Sonarr rinominano per te: attiva *Settings → Media Management → Rename*.

| Tipo | Schema consigliato |
|---|---|
| Film | `{Movie Title} ({Release Year}) {Quality Full}` |
| Serie TV | `{Series Title} - S{season:00}E{episode:00} - {Episode Title}` |

Struttura attesa:

```
media/
├── movies/
│   ├── Dune - Parte due (2024)/
│   │   ├── Dune - Parte due (2024) Bluray-1080p.mkv
│   │   └── Dune - Parte due (2024) Bluray-1080p.it.srt
│   └── ...
└── tv/
    └── Severance (2022)/
        ├── Season 01/
        │   ├── Severance - S01E01 - Good News About Hell.mkv
        │   └── ...
        └── Season 02/
```

Non rinominare i file a mano nella libreria: Radarr li ri-importa o li
considera mancanti. Usa sempre l'interfaccia web.

## 5.8 Pulizia e manutenzione

```bash
# Cosa occupa spazio nei download
du -sh downloads/*

# Torrent "orfani" (non più presenti nel client) vengono rimossi da Radarr
# tramite Activity -> Queue -> Remove, oppure automaticamente con
# Settings -> Download Clients -> "Remove Failed" (già attivo).

# Pulizia sicura dei file di coda vuoti
find downloads/complete -type d -empty -delete

# Backup prima di qualunque operazione rischiosa
./scripts/backup.sh
```

Attiva in Radarr/Sonarr:

- **Settings → Media Management → Unmonitor Deleted Movies/Episodes** ✅
- **Settings → Media Management → Recycle Bin**: opzionale; se lo attivi, svuotalo
  periodicamente perché consuma spazio.

## 5.9 Migrare la libreria su un disco nuovo

```bash
# 1. backup di configurazioni e database
./scripts/backup.sh

# 2. ferma lo stack (evita scritture durante la copia)
docker compose down

# 3. copia preservando gli hardlink
sudo rsync -aH --info=progress2 /vecchio/pool/ /nuovo/pool/

# 4. aggiorna .env
#    MEDIA_ROOT=/nuovo/pool/media
#    DOWNLOADS_ROOT=/nuovo/pool/downloads

# 5. rimonta e riavvia
sudo umount /vecchio/pool
docker compose up -d
./scripts/healthcheck.sh
```

L'opzione `-H` di rsync è essenziale: senza, perdi gli hardlink e duplichi lo
spazio occupato.
