# 06 - Guardare i contenuti: VLC e Jellyfin su Fire TV

## 6.0 Prima di tutto: hai Fire OS (Android) o Vega OS?

Amazon ha introdotto **Vega OS**, il nuovo sistema (basato su Linux, **non
Android**) che sostituisce Fire OS sui dispositivi recenti: *Fire TV Stick 4K
Select* (fine 2025), *Fire TV Stick HD* (2026) e i prossimi.

| | Fire OS (Android) | **Vega OS (non Android)** |
|---|---|---|
| App Jellyfin | ✅ dallo store | ❌ **non esiste** |
| Kodi | ✅ | ❌ |
| Sideload di APK | ✅ | ❌ impossibile |
| VLC | ✅ | ✅ **VLC 4.0 per Vega OS** (dall'App Store, da luglio 2026) |
| USB / microSD | alcuni modelli | ❌ nessuna porta, nessun filesystem visibile |

Quindi **su Vega OS si usa VLC** (o DLNA/SMB), e i contenuti arrivano
**dalla rete**: è esattamente il caso di questo stack. Salta a
[§6.10](#610-fire-tv-con-vega-os-non-android).

## 6.1 Quale metodo scegliere

| Metodo | Difficoltà | Qualità | Quando usarlo |
|---|---|---|---|
| **App Jellyfin** per Fire TV | ⭐ | ⭐⭐⭐⭐⭐ | Soluzione consigliata: interfaccia nativa, copertine, sottotitoli, ripresa da dove avevi lasciato |
| **VLC + URL di streaming** | ⭐⭐ | ⭐⭐⭐⭐ | VLC legge qualsiasi codec; utile per file "difficili" o per provare rapidamente |
| **VLC + DLNA/UPnP** | ⭐⭐⭐ | ⭐⭐⭐ | Navigazione a cartelle senza digitare URL, ma richiede una modifica alla rete Docker |
| **VLC + SMB** | ⭐⭐⭐ | ⭐⭐⭐ | Se hai già una condivisione Samba della cartella media |

Per l'uso quotidiano installa **l'app Jellyfin**: è il modo in cui questo stack
diventa davvero un "Netflix personale", con locandine, ripresa della visione e
profili separati per ogni membro della famiglia.

## 6.2 Installare i client sul Fire TV

### App Jellyfin

1. Sul Fire TV: **Cerca** → digita `Jellyfin` → *Scarica* (Amazon Appstore).
2. Apri l'app → *Add Server* → inserisci `http://IP_DEL_SERVER:8096`.
3. Accedi con le tue credenziali Jellyfin.

### VLC

1. Sul Fire TV: **Cerca** → `VLC` → *Scarica*.
2. In alternativa, se non compare nello store: installa **Downloader** e apri
   `https://get.videolan.org/vlc-android/` per scaricare l'APK per Android TV.

### Consiglio per digitare gli URL

Scrivere un URL con il telecomando è scomodo: usa l'app **Amazon Fire TV** per
smartphone (ha una tastiera che invia il testo al Fire TV) oppure il telecomando
vocale.

## 6.3 Metodo 1 - App Jellyfin (consigliato)

Configurazione ottimale nell'app:

| Impostazione | Valore | Perché |
|---|---|---|
| Playback → *Direct Play* | Attivo | Nessuna transcodifica: qualità originale, CPU del server a riposo |
| Playback → *Bitrate* | `Auto` (o `Original`) | Evita ricodifiche inutili |
| Sottotitoli → *Stile* | come preferisci | I sottotitoli `srt` accanto al video vengono rilevati da soli |
| *Refresh rate switching* | Attivo | Elimina il micro-scatti sulle serie a 24 fps |

Con Direct Play attivo il server invia il file così com'è: se il Fire TV Stick
non supporta un codec (raro con H.264/H.265 in MP4/MKV), Jellyfin transcodifica
automaticamente. Se noti scatti, apri il menu di riproduzione dell'app e
controlla se compare "Transcoding": in quel caso abbassa il bitrate o abilita la
transcodifica hardware sul server ([02-installazione.md §2.7](02-installazione.md#27-opzioni-avanzate)).

## 6.4 Metodo 2 - VLC con URL di streaming diretto

È il metodo che funziona **sempre**, anche quando DLNA non collabora.

### Passo 1: crea una API key

Jellyfin → **Dashboard → API Keys → `+`** → nome `VLC` → copia il token
(lo stesso meccanismo usato per Jellyseerr).

### Passo 2: trova l'ID del contenuto

Apri il film o l'episodio nell'interfaccia web di Jellyfin e guarda la barra
degli indirizzi: contiene `?id=...`

```
http://192.168.1.50:8096/web/index.html#!/details?id=8f2c1e0a4b7d4c9e8a1f3b2c4d5e6f70
                                              ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^ questo è l'ItemId
```

### Passo 3: componi l'URL

```
http://IP_DEL_SERVER:8096/Videos/ITEM_ID/stream?static=true&ApiKey=LA_TUA_API_KEY
```

Esempio reale:

```
http://192.168.1.50:8096/Videos/8f2c1e0a4b7d4c9e8a1f3b2c4d5e6f70/stream?static=true&ApiKey=a1b2c3d4e5f6478899aabbccddeeff00
```

- `static=true` chiede a Jellyfin di inviare il file **senza transcodifica**
  (il formato che VLC preferisce).
- `ApiKey=` è obbligatorio: senza, VLC riceve `401 Unauthorized`.
- **Attenzione alla forma esatta**: il parametro è `ApiKey` (senza underscore).
  La variante `api_key` è quella storica e Jellyfin la accetta **solo** se
  `EnableLegacyAuthorization` è attivo; da Jellyfin 10.12 in poi è `false` per
  default, quindi `?api_key=` darebbe `401`. Verificato sul sorgente di Jellyfin
  (`Jellyfin.Server.Implementations/Security/AuthorizationContext.cs`).

### Passo 4: aprila in VLC

1. Apri VLC sul Fire TV.
2. **Sfoglia → Nuovo flusso** (o *Apri flusso di rete*).
3. Incolla l'URL e premi *Riproduci*.
4. Per non riscriverlo: VLC → *Cronologia* → tieni premuto → *Aggiungi ai preferiti*.

> Suggerimento: salva questi URL in un file `playlist.m3u` sul PC e servilo con
> un semplice server HTTP, oppure usa la cronologia di VLC.

### Sottotitoli con lo streaming diretto

Con `static=true` Jellyfin invia solo il video: i sottotitoli esterni (`.srt`)
**non** vengono inclusi. Due soluzioni:

1. Usa l'app Jellyfin (i sottotitoli arrivano come traccia separata, VLC no).
2. Aggiungi `&subtitles=it&ApiKey=...`:

```
http://IP:8096/Videos/ITEM_ID/stream?static=true&subtitles=it&ApiKey=CHIAVE
```

Se il file ha i sottotitoli **incorporati** (soft-sub MKV), VLC li mostra dal
menu *Sottotitoli → Traccia*.

## 6.5 Metodo 3 - VLC con DLNA/UPnP

### Passo 1: abilita il server DLNA in Jellyfin

Jellyfin → **Dashboard → DLNA** → *Enable DLNA server* ✅ → *Save*.
Jellyfin 10.9+ include il plugin DLNA di serie.

### Passo 2: fai uscire Jellyfin dalla rete bridge di Docker

Questo è il punto che fa fallire il 90% dei tentativi: la scoperta UPnP usa il
**multicast SSDP**, che non attraversa la rete bridge di Docker. Il Fire TV non
"vede" il server anche se la porta 8096 è raggiungibile.

Modifica `docker-compose.yml` — servizio `jellyfin`:

```yaml
  jellyfin:
    image: lscr.io/linuxserver/jellyfin:latest
    container_name: jellyfin
    restart: unless-stopped
    network_mode: host            # <-- SOSTITUISCE "networks: [mediastack]"
    # ports:                      # <-- RIMUOVI/commenta il blocco ports:
    #   - "8096:8096"
    environment:
      <<: *common-env
      JELLYFIN_PublishedServerUrl: http://192.168.1.50:8096   # IP LAN del server
    volumes:
      - ${DATA_ROOT:-./data}/jellyfin:/config
      - ${MEDIA_ROOT:-./media}:/data/media
```

ovvero: elimina `ports:` e `networks:` dal servizio e aggiungi
`network_mode: host` + `JELLYFIN_PublishedServerUrl` con l'IP reale del server.

```bash
docker compose up -d jellyfin
sudo ufw allow from 192.168.1.0/24 to any port 8096 proto tcp
sudo ufw allow from 192.168.1.0/24 to any port 1900 proto udp   # SSDP
sudo ufw allow from 192.168.1.0/24 to any port 7359 proto udp   # auto-discovery
```

### Passo 3: sfoglia da VLC

1. VLC sul Fire TV → **Sfoglia** → **Rete locale** / **UPnP**.
2. Dopo qualche secondo compare **Jellyfin**.
3. Naviga per *Movies* / *Shows* e avvia la riproduzione.

Se non compare nulla:

```bash
# il server risponde in multicast?
docker exec jellyfin /bin/sh -c 'netstat -lnup 2>/dev/null | grep 1900' || true
# da un PC della stessa LAN:
curl -s http://IP_DEL_SERVER:8096/health    # deve rispondere "Healthy"
```

Cause frequenti: **client isolation** attivo sul router/Wi-Fi (impedisce il
multicast tra dispositivi), VLAN separate, firewall dell'host, Jellyfin rimasto
sulla rete bridge.

## 6.6 Metodo 4 - SMB (se hai già una condivisione)

Se esponi la cartella media con Samba (utile anche per copiare file dal PC):

```bash
sudo apt install -y samba
sudo tee -a /etc/samba/smb.conf >/dev/null <<'EOF'
[media]
   path = /srv/media-stack/media
   browseable = yes
   read only = yes
   guest ok = no
   valid users = mario
EOF
sudo smbpasswd -a mario
sudo systemctl restart smbd
```

In VLC sul Fire TV: **Sfoglia → Rete locale → smb://192.168.1.50/media** →
inserisci utente e password → naviga `movies/` e `tv/`.

Limite: VLC per Fire TV supporta SMBv2/v3 ma non i file con sottotitoli separati
in tutti i casi; se qualcosa non va, torna ai metodi 1 o 2.

## 6.7 Scelta rapida: quale file aprirà VLC?

Ordine di preferenza (qualità massima, zero CPU sul server):

1. **H.264 (AVC) 1080p** in MP4 o MKV → riproduzione diretta, sempre ok.
2. **H.265 (HEVC) 1080p** → ok sul Fire TV Stick 4K e sulle versioni recenti.
3. **H.265 4K HDR** → serve Fire TV Stick 4K/4K Max e un TV HDR.
4. **AV1** → solo sui Fire TV più recenti; altrimenti Jellyfin transcodifica.
5. **Audio DTS/TrueHD** → il Fire TV Stick non li decodifica: in VLC imposta
   *Audio → Uscita audio → PCM* oppure lascia che Jellyfin transcodifichi solo
   l'audio (impostazione *Transcoding → audio*).

## 6.8 Problemi tipici e soluzioni

| Sintomo | Causa | Soluzione |
|---|---|---|
| VLC dice "Impossibile aprire il flusso" | URL senza `ApiKey` | rigenera l'URL con `?ApiKey=...` |
| Errore 401 Unauthorized | API key revocata | Dashboard → API Keys → crea un nuovo token |
| Video a scatti nell'app Jellyfin | transcodifica software | abilita la GPU ([§2.7](02-installazione.md#27-opzioni-avanzate)) o attiva Direct Play |
| Il server Jellyfin non compare in UPnP | rete bridge Docker | vedi §6.5 passo 2 |
| Sottotitoli assenti in VLC | `static=true` senza `subtitles=` | aggiungi `&subtitles=it` o usa l'app |
| Parte in inglese | traccia audio predefinita | in VLC: *Audio → Traccia audio*; nell'app: *Playback settings* |
| Buffering continuo | Wi-Fi debole | usa Ethernet (adattatore Fire TV) o abbassa il bitrate |
| Il Fire TV non trova il server per IP | IP cambiato (DHCP) | assegna un IP statico o una prenotazione DHCP al server |

## 6.9 Riepilogo del flusso completo

```
1. Jellyseerr   → cerchi "Dune - Parte due" → Richiedi
2. Jellyseerr   → inoltra la richiesta a Radarr
3. Radarr       → interroga gli indexer di Prowlarr → sceglie la release
4. Radarr       → invia il magnet a qBittorrent (via http://gluetun:8080)
5. qBittorrent  → scarica attraverso il tunnel VPN (kill-switch attivo)
6. Radarr       → hardlink + rinomina in /data/media/movies
7. Jellyfin     → rileva il nuovo file e scarica locandina e trama
8. Fire TV      → app Jellyfin (o VLC) → Play
```

Tempo tipico dal click alla disponibilità, con una release da 15 GB: 5-20 minuti
a seconda della banda e del numero di seeders.


---

## 6.10 Fire TV con Vega OS (non Android)

Fonte: [VLC for Vega OS](https://jbkempf.com/blog/2026/vlc-vegaos/) di
Jean-Baptiste Kempf (VideoLAN). VLC per Vega OS è basato su **libvlc 4** con
interfaccia QML, decodifica **hardware** di H.264, HEVC, VP9 e AV1, e — questo è
il punto che ci interessa — **naviga la rete locale e riproduce da condivisioni
SMB e server UPnP/DLNA**.

### Installazione

Sul Fire TV: cerca **VLC** nell'App Store (è distribuito dal team VideoLAN).
È ancora una *Early Access*: funziona, ma aspettati qualche bug.

### Metodo 1 — URL diretto (consigliato: funziona sempre)

Non richiede multicast né modifiche alla rete, quindi è il più affidabile.

1. **Prendi una API key** di Jellyfin (ne hai già due: `Seerr` e `Jellyseerr`;
   puoi crearne una nuova *Dashboard → API Keys*, nome `VLC`).
2. **Trova l'ItemId**: apri il film nell'interfaccia web di Jellyfin, l'URL
   contiene `?id=...`:
   `http://192.168.1.50:8096/web/index.html#!/details?id=8f2c1e0a...`
3. **Componi l'URL**:

```
http://192.168.1.50:8096/Videos/ITEM_ID/stream?static=true&ApiKey=LA_TUA_API_KEY
```

4. **Aprilo senza digitare col telecomando**: in VLC sul Fire TV apri la scheda
   **Share** — VLC avvia un piccolo server HTTPS e mostra un indirizzo con QR
   code. Dal telefono o dal PC apri quell'indirizzo e **incolla l'URL di rete**:
   VLC lo riproduce sul televisore. (È il meccanismo pensato da VideoLAN proprio
   per i dispositivi Vega, che non hanno porte USB.)

`static=true` chiede a Jellyfin di inviare il file **così com'è**: nessuna
transcodifica, decodifica hardware sul Fire TV. Per i sottotitoli esterni
aggiungi `&subtitles=it`; se sono incorporati nell'MKV li trovi nel menu di VLC.

### Metodo 2 — DLNA/UPnP (navigazione comoda, serve una modifica)

Con questo metodo sfogli la libreria come se fosse un NAS, senza comporre URL.

1. Jellyfin → **Dashboard → DLNA** → abilita *DLNA server*.
2. **Jellyfin deve uscire dalla rete bridge di Docker**: la scoperta UPnP usa il
   multicast SSDP, che non attraversa la rete bridge. Segui le istruzioni di
   [§6.5](#65-metodo-3---vlc-con-dlnaupnp) (passaggio a `network_mode: host`).
3. Sul Fire TV: VLC → scheda **Browse** → **UPnP/DLNA** → *Jellyfin* → Film /
   Serie TV → Play.

### Metodo 3 — SMB

In VLC → **Browse** → condivisione SMB. Richiede una condivisione Samba della
cartella media:

```bash
sudo apt install -y samba
sudo tee -a /etc/samba/smb.conf >/dev/null <<'EOF'
[media]
   path = /mnt/raid/media
   browseable = yes
   read only = yes
   guest ok = no
   valid users = tuoutente
EOF
sudo smbpasswd -a tuoutente
sudo systemctl restart smbd
```

Limite: VLC riproduce il file grezzo, quindi **niente locandine, trame o
ripresa della visione** (quelle le dà Jellyfin via DLNA o URL diretto).

### Cosa aspettarsi con le release di questo stack

| Formato | Su Vega OS |
|---|---|
| H.264 1080p | ✅ decodifica hardware |
| H.265/HEVC 1080p (le release che scarichi) | ✅ decodifica hardware, Direct Play |
| AV1 / VP9 | ✅ decodifica hardware |
| 4K HEVC | dipende dal modello: la decodifica hardware c'è, ma con 1 GB di RAM il margine è poco |
| Audio AC3/DTS/TrueHD | decodificato in software da VLC: AC3 e DTS ok, TrueHD/Atmos no (meglio evitare i REMUX) |

L'audio italiano è una traccia separata: in VLC → *Audio → Traccia audio*.

### Se un domani vuoi l'esperienza "Netflix" completa

Su Vega OS **non** arriveranno a breve l'app Jellyfin né Kodi: se ti servono
locandine, ripresa della visione e profili, la strada è un dispositivo
Android TV / Google TV (Chromecast, ONN, Nvidia Shield) o un mini-PC con l'app
Jellyfin — oppure continui con VLC + DLNA, che copre la riproduzione.
