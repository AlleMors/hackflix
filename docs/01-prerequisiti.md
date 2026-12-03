# 01 - Prerequisiti

## 1.1 Hardware consigliato

| Componente | Minimo | Consigliato | Note |
|---|---|---|---|
| CPU | 2 core x86-64 | 4 core con Quick Sync | La GPU integrata Intel abilita la transcodifica hardware |
| RAM | 4 GB | 8-16 GB | Jellyfin transcodifica e FlareSolverr (Chrome) sono i più affamati |
| Disco di sistema | 32 GB | 100 GB SSD | Contiene Docker, database e metadati |
| Disco media | 1 TB | 4 TB+ (anche HDD USB) | Deve stare **sullo stesso filesystem** dei download |
| Rete | 100 Mbit | Gigabit Ethernet | Il Wi-Fi per un server 24/7 è sconsigliato |

Un mini-PC tipo Intel N100 con 8 GB di RAM regge tranquillamente 2-3 streaming
simultanei con transcodifica hardware.

## 1.2 Sistema operativo

Il target è **Linux x86-64**: Ubuntu Server 22.04/24.04/26.04, Debian 12/13,
Fedora Server, Proxmox (LXC con nesting oppure VM). Su NAS:

- **Synology** (DSM 7.2+): Container Manager presente di serie; richiede il
  pacchetto "Container Manager" e un utente con permessi Docker.
- **QNAP**: Container Station.
- **Unraid / TrueNAS SCALE**: Docker nativo, percorsi tipici `/mnt/user/...`.

Requisiti del kernel: modulo `tun` disponibile (per WireGuard).

```bash
ls -l /dev/net/tun            # deve esistere
sudo modprobe tun             # se manca
```

## 1.3 Installazione di Docker

### Ubuntu / Debian (repository ufficiale Docker, consigliato)

```bash
sudo apt update
sudo apt install -y ca-certificates curl gnupg
sudo install -m 0755 -d /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/ubuntu/gpg | \
  sudo gpg --dearmor -o /etc/apt/keyrings/docker.gpg
sudo chmod a+r /etc/apt/keyrings/docker.gpg
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] \
https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo $VERSION_CODENAME) stable" | \
  sudo tee /etc/apt/sources.list.d/docker.list > /dev/null
sudo apt update
sudo apt install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
```

### Alternativa rapida dai repository della distribuzione

```bash
sudo apt update && sudo apt install -y docker.io docker-compose-v2
```

### Permessi e avvio automatico

```bash
sudo systemctl enable --now docker
sudo usermod -aG docker "$USER"     # poi esci e rientra nella sessione
docker run --rm hello-world         # verifica
docker compose version              # deve rispondere v2.x
```

> Su NAS l'utente che esegue i container spesso è già privilegiato: salta questo
> passaggio e usa l'interfaccia grafica del NAS per importare lo stack.

## 1.4 Python 3 (per il wiring automatico)

```bash
sudo apt install -y python3        # è già presente su quasi tutte le distro
python3 -V                         # serve 3.8 o superiore
```

Se non puoi installare Python, salta lo script e usa la checklist manuale in
[03-configurazione-servizi.md](03-configurazione-servizi.md): il risultato è identico.

## 1.5 Utente, PUID e PGID

I container girano come utenti non privilegiati. PUID/PGID indicano **chi
possiede i file** sul disco: se sbagli questi valori, Jellyfin non legge la
libreria e Radarr non riesce a spostare i file.

```bash
id
# uid=1000(tuoutente) gid=1000(tuoutente) groups=1000(tuoutente),...
#      ^^^^ PUID              ^^^^ PGID
```

Sul NAS il valore corretto è quello dell'utente che possiede la cartella media:

```bash
stat -c '%u:%g %n' /volume1/media
```

Annota i valori: lo script di installazione li rileva da solo, ma puoi
forzarli con `--puid` e `--pgid`.

## 1.6 Spazio di archiviazione

Regola d'oro: **media e download sullo stesso filesystem**. Solo così
Radarr/Sonarr creano *hardlink* e spostamenti istantanei invece di copiare
gigabyte. Dettagli in [05-storage-hardlink.md](05-storage-hardlink.md).

Dimensionamento indicativo per una libreria 1080p/4K mista:

| Contenuto | Spazio |
|---|---|
| Film 1080p (x265) | 2-4 GB ciascuno |
| Film 4K HDR | 15-60 GB ciascuno |
| Stagione serie TV 1080p | 8-20 GB |
| Download temporanei | almeno 100 GB liberi |
| Metadati Jellyfin | 1-5 GB per 1000 titoli |

Lascia sempre il 10-15% di spazio libero: i filesystem pieni corrompono SQLite.

## 1.7 Account VPN (consigliato per i torrent)

Serve un provider che supporti **WireGuard** e, se possibile, il
**port forwarding**. Configurazione dettagliata in
[04-vpn-gluetun.md](04-vpn-gluetun.md).

La VPN è consigliata ma **facoltativa**: con `VPN_ENABLED=false` nel `.env` lo
stack parte senza Gluetun e il tuo IP pubblico è visibile ai peer del torrent.
Vedi [04-vpn-gluetun.md §4.6.1](04-vpn-gluetun.md#461-senza-vpn).

| Provider | WireGuard | Port forwarding | Come si configura |
|---|---|---|---|
| Mullvad | sì | no (rimosso nel 2023) | chiave privata + indirizzo |
| ProtonVPN | sì | sì | chiave privata + indirizzo + `VPN_PORT_FORWARDING=on` |
| NordVPN | sì | sì (parziale) | token di accesso |
| PIA | sì | sì | credenziali utente |
| Surfshark / AirVPN / IVPN / Windscribe | sì | in parte | variabile per provider |

## 1.8 Rete e porte da conoscere

| Servizio | Porta host | Protocollo |
|---|---|---|
| Jellyseerr | 5055 | TCP |
| Jellyfin | 8096 | TCP |
| Radarr | 7878 | TCP |
| Sonarr | 8989 | TCP |
| Prowlarr | 9696 | TCP |
| qBittorrent WebUI | 8080 | TCP |
| qBittorrent peer | 6881 | TCP + UDP |

Tutte queste porte sono raggiungibili **solo dalla LAN**: non aprire il router
verso Internet. Per l'accesso da fuori usa una VPN (WireGuard/Tailscale), non
un port forward. Vedi [08-sicurezza-legale.md](08-sicurezza-legale.md).

Verifica che le porte siano libere:

```bash
ss -Hltn | grep -E ':(5055|8096|7878|8989|9696|8080)\b'
# nessun output = tutte libere
```

## 1.9 Client per la visione

- **Fire TV Stick** (qualsiasi generazione recente): app Jellyfin (consigliata,
  interfaccia nativa e supporto sottotitoli) oppure VLC.
- **VLC su Fire TV**: ottimo come lettore universale, vedi
  [06-vlc-fire-tv.md](06-vlc-fire-tv.md).
- Browser su PC: `http://IP_DEL_SERVER:8096`.

## 1.10 Checklist prima di procedere

- [ ] Docker e Docker Compose v2 funzionanti (`docker compose version`)
- [ ] `/dev/net/tun` presente
- [ ] PUID e PGID annotati
- [ ] Disco media montato e montato in modo persistente in `/etc/fstab`
- [ ] Account VPN attivo con chiave WireGuard generata
- [ ] Porte 5055/8096/7878/8989/9696/8080 libere
- [ ] Python 3 disponibile (opzionale ma consigliato)

Prosegui con [02-installazione.md](02-installazione.md).
