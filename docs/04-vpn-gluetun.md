# 04 - VPN con Gluetun

> Il titolo della sezione e' cambiato: prima era «Perché Gluetun non è
> opzionale». Il vecchio link funziona ancora. Se Gluetun non ti serve, vedi
> [Senza VPN](#senza-vpn).

## 4.1 Perché usare la VPN (consigliata)

qBittorrent è configurato con:

```yaml
network_mode: "service:gluetun"
```

Significa che **non possiede una scheda di rete propria**: usa quella di Gluetun.
Gluetun crea un tunnel WireGuard e configura delle regole `iptables` che
permettono il traffico **solo** attraverso il tunnel (kill-switch). Conseguenze:

- se la VPN cade, qBittorrent perde immediatamente la connettività: nessun
  pacchetto esce con il tuo IP reale;
- se sbagli la configurazione, qBittorrent non scarica nulla (non "scarica in
  chiaro": semplicemente non ha rete). Questo è il comportamento desiderato;
- l'IP pubblico di tutte le connessioni torrent è quello del server VPN.

Verifica sempre con `./scripts/verify-vpn.sh` prima di scaricare.

La VPN è **consigliata ma facoltativa**. Con `VPN_ENABLED=false` nel `.env` lo
stack parte senza Gluetun: vedi [Senza VPN](#senza-vpn) per cosa cambia.

## 4.2 Come funziona il flusso di rete

```
      Internet
         │
   ┌─────▼──────┐
   │  Gluetun   │  tunnel WireGuard + firewall + kill-switch
   │  tun0      │
   └──┬──────┬──┘
      │      │ namespace di rete condiviso
      │      └──────────────► qBittorrent (WebUI :8080, peer :6881)
      │
   rete Docker "mediastack" (172.28.0.0/16)
      │
      ├── Radarr ──► http://gluetun:8080   (parla con qBittorrent)
      ├── Sonarr ──► http://gluetun:8080
      ├── Prowlarr ──► http://flaresolverr:8191
      ├── Jellyseerr ──► http://jellyfin:8096
      └── Jellyfin
```

Due variabili rendono possibile tutto questo:

| Variabile | Perché |
|---|---|
| `FIREWALL_OUTBOUND_SUBNETS=LAN_SUBNET,STACK_SUBNET` | permette ai container di *uscire* verso la LAN e verso la rete Docker |
| `FIREWALL_INPUT_PORTS=8080` | permette a Radarr/Sonarr di *entrare* nella WebUI di qBittorrent |

## 4.3 Ottenere le chiavi WireGuard

### 4.3.1 Mullvad — procedura consigliata (con script)

Mullvad fornisce un file di configurazione WireGuard da cui servono solo **due**
valori. Lo script `scripts/mullvad-setup.sh` li estrae e li scrive nel `.env`
per te (con backup e permessi `600`):

```bash
# 1. Genera la configurazione
#    https://mullvad.net/it/account/wireguard-config  -> genera -> scarica lo ZIP

# 2. Importa (accetta .zip, .json o .conf)
./scripts/mullvad-setup.sh ~/Scaricati/mullvad-wireguard-config.zip

# 3. Riavvia il tunnel e verifica che l'uscita sia Mullvad
docker compose up -d gluetun qbittorrent
./scripts/verify-vpn.sh
```

Lo script, in un solo passaggio:

- estrae `PrivateKey` → `WIREGUARD_PRIVATE_KEY`;
- estrae il **primo indirizzo IPv4** di `Address` → `WIREGUARD_ADDRESSES`
  (l'IPv6 viene ignorato: usa `--keep-ipv6` per includerlo);
- imposta `VPN_SERVICE_PROVIDER=mullvad` e `VPN_TYPE=wireguard`;
- **svuota** `WIREGUARD_PUBLIC_KEY` e `WIREGUARD_ENDPOINT_IP`: con Mullvad
  Gluetun ricava endpoint e chiave pubblica dall'elenco server ufficiale, e
  valori residui forzerebbero un endpoint sbagliato;
- imposta `VPN_PORT_FORWARDING=off` (Mullvad non lo supporta);
- valida il formato della chiave, salva un backup di `.env` e non stampa mai la
  chiave privata in chiaro.

Opzioni utili:

```bash
./scripts/mullvad-setup.sh config.json --dry-run            # mostra cosa scriverebbe
./scripts/mullvad-setup.sh config.json --cities Stockholm    # server preferiti
./scripts/mullvad-setup.sh config.json --owned-only          # solo server Mullvad
./scripts/mullvad-setup.sh config.json --restart             # riavvia e verifica subito
```

Il wiring automatico riconosce Mullvad e avvisa se qualcosa non torna:

```
==> Controlli preliminari
    ✔ provider VPN: Mullvad (WireGuard)
    ✔ il firewall di Gluetun apre la porta 8080 (WebUI di qBittorrent)
```

### 4.3.2 Mullvad — procedura manuale

1. Accedi a <https://mullvad.net/it/account/wireguard-config>
2. Seleziona una o più località e genera la configurazione.
3. Scarica lo ZIP ed estrai un file `.json` qualsiasi (sono equivalenti).
4. Copia i valori:

```json
{
  "PrivateKey": "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
  "Address": "10.64.222.21/32,fc00:bbbb:.../128"
}
```

```dotenv
VPN_SERVICE_PROVIDER=mullvad
VPN_TYPE=wireguard
WIREGUARD_PRIVATE_KEY=AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=
WIREGUARD_ADDRESSES=10.64.222.21/32
SERVER_COUNTRIES=Sweden
```

> - La **stessa** `PrivateKey` vale per tutti i server Mullvad: genera la
>   configurazione una volta sola e non rigenerarla a ogni cambio di server.
> - Ogni chiave generata occupa uno slot dispositivo del tuo account Mullvad
>   (limite attuale: 5 dispositivi). Una sola chiave per questo stack basta.
> - Non usare `SERVER_HOSTNAMES` con Mullvad: se quel server esce dall'elenco,
>   il tunnel non parte più.
> - Mullvad **non offre più il port forwarding** (rimosso nel 2023): i torrent
>   funzionano solo con connessioni in uscita. È normale, non è un errore.

#### Variabili specifiche di Mullvad

| Variabile | Valori | Effetto |
|---|---|---|
| `SERVER_COUNTRIES` | `Sweden`, `Switzerland,Germany` | paese di uscita (scegli vicino per la banda) |
| `SERVER_CITIES` | `Stockholm,Malmoe` | città: più preciso del paese |
| `OWNED_ONLY` | `yes` / vuoto | solo server di proprietà Mullvad |
| `DNS_SERVER` | `on` (default) | DNS cifrato (DNS over TLS). `DOT` è il nome vecchio, deprecato |
| `BLOCK_MALICIOUS` | `on` (default) | blocco dei domini malevoli |
| `VPN_PORT_FORWARDING` | **`off`** | con Mullvad lascialo sempre disattivato |

#### Prestazioni con Mullvad

Senza port forwarding non ricevi connessioni in ingresso: avrai meno peer e
velocità inferiore rispetto a provider che lo supportano. Per compensare:

- scegli server **vicini e poco congestionati** (`--cities Stockholm` o la città
  più vicina a te): la differenza tra due città può essere di 5-10 volte;
- non alzare troppo le connessioni in qBittorrent (300-500 bastano: con la VPN
  più connessioni non significano più velocità);
- attiva il *queueing* e limita i download attivi a 3-5;
- `DNS_SERVER=on` aggiunge una piccola latenza: se la velocità delude, prova
  `off` per una misura e poi rimettilo `on`;
- un torrent con pochi seeder resterà lento: cambia release, non configurazione.

### 4.3.3 ProtonVPN

1. Accedi al pannello Proton → *Downloads* → **WireGuard configuration**.
2. Crea una configurazione (il piano deve includere WireGuard), scarica il `.conf`.
3. Estrai `PrivateKey` e `Address` dal file.

```dotenv
VPN_SERVICE_PROVIDER=protonvpn
VPN_TYPE=wireguard
WIREGUARD_PRIVATE_KEY=...
WIREGUARD_ADDRESSES=10.2.0.2/32
SERVER_COUNTRIES=Switzerland
# Port forwarding: migliora molto le prestazioni
VPN_PORT_FORWARDING=on
```

### 4.3.4 NordVPN

Serve il **token di accesso** (non username/password):

1. <https://my.nordaccount.com/dashboard/nordvpn/access-tokens/> → *Generate new token*.

```dotenv
VPN_SERVICE_PROVIDER=nordvpn
VPN_TYPE=wireguard
NORDVPN_ACCESS_TOKEN=il_tuo_token
SERVER_COUNTRIES=Switzerland
```

### 4.3.5 PIA / PrivateVPN / Perfect Privacy

```dotenv
VPN_SERVICE_PROVIDER=private internet access
OPENVPN_USER=il_tuo_utente
OPENVPN_PASSWORD=la_tua_password
VPN_PORT_FORWARDING=on
```

Per PIA è richiesto anche `SERVER_NAMES=<nome-server>`.

### 4.3.6 Server custom (self-hosted)

```dotenv
VPN_SERVICE_PROVIDER=custom
VPN_TYPE=wireguard
WIREGUARD_PRIVATE_KEY=...
WIREGUARD_ADDRESSES=10.0.0.2/32
WIREGUARD_PUBLIC_KEY=...
WIREGUARD_ENDPOINT_IP=203.0.113.10
WIREGUARD_ENDPOINT_PORT=51820
```

## 4.4 Selezione del server: velocità e stabilità

| Variabile | Esempio | Note |
|---|---|---|
| `SERVER_COUNTRIES` | `Sweden` o `Switzerland,Sweden` | Preferisci paesi vicini con buone leggi sulla privacy |
| `SERVER_CITIES` | `Zurich` | Più preciso del paese |
| `SERVER_HOSTNAMES` | `ch-zrh-001` | **Sconsigliato**: se il server sparisce, lo stack si blocca |
| `OWNED_ONLY` | `yes` | (Mullvad) usa solo server di proprietà |

Consigli pratici:

- Per i torrent la **latenza** conta meno della **banda**: scegli un paese vicino
  con buona capacità, non necessariamente il più anonimo.
- Se la velocità è bassa, prova a cambiare città prima di cambiare provider.
- `SERVER_COUNTRIES` accetta più valori separati da virgola: Gluetun sceglie il
  server con la latenza minore.

## 4.5 Port forwarding (opzionale ma consigliato)

> **Se usi Mullvad, salta questa sezione.** Mullvad ha rimosso il port
> forwarding nel 2023: `VPN_PORT_FORWARDING` deve restare `off` e le variabili
> `VPN_PORT_FORWARDING_UP_COMMAND` / `_DOWN_COMMAND` non vanno attivate. Lo
> script `mullvad-setup.sh` imposta già tutto correttamente. Le prestazioni dei
> torrent si ottengono invece scegliendo bene il server (§4.3.1).

Senza port forwarding puoi solo *connetterti* ai peer, non ricevere connessioni:
meno peer, velocità inferiore, rapporto peggiore.

```dotenv
VPN_PORT_FORWARDING=on
# Solo se usi il provider "custom" o WireGuard:
# VPN_PORT_FORWARDING_PROVIDER=protonvpn
```

Gluetun scrive la porta ottenuta in `data/gluetun/forwarded_port`:

```bash
cat data/gluetun/forwarded_port
```

### Aggiornare automaticamente la porta in qBittorrent

Senza questo passaggio dovresti copiare la porta a mano a ogni riconnessione.
In `docker-compose.yml`, nella sezione `gluetun → environment`, togli il
commento alle due variabili `VPN_PORT_FORWARDING_UP_COMMAND` e
`VPN_PORT_FORWARDING_DOWN_COMMAND` (sono già scritte per qBittorrent).

Prerequisito: in qBittorrent → *Tools → Options → WebUI* deve essere attivo
**"Bypass authentication for clients on localhost"**. `scripts/bootstrap.py` lo
attiva da solo quando `VPN_PORT_FORWARDING=on`.

Verifica manuale:

```bash
docker exec gluetun cat /gluetun/forwarded_port
docker exec gluetun /bin/sh -c 'wget -qO- http://127.0.0.1:8080/api/v2/app/preferences' | \
  python3 -c "import json,sys; print('listen_port =', json.load(sys.stdin)['listen_port'])"
```

I due valori devono coincidere.

## 4.6 Mettere Prowlarr dietro la VPN (opzionale)

Alcuni tracker preferiscono (o richiedono) che anche le ricerche passino dalla
VPN. Tre modifiche a `docker-compose.yml`:

```yaml
  prowlarr:
    # 1. rimuovi la sezione "ports:" (non è più necessaria)
    network_mode: "service:gluetun"      # 2. aggiungi questa riga
    depends_on:
      gluetun:
        condition: service_healthy       # 3. dipendi da Gluetun
```

e aggiungi la porta 9696 alle porte pubblicate da **gluetun**:

```yaml
    ports:
      - "9696:9696"
```

Poi `FIREWALL_INPUT_PORTS=8080,9696` in `.env` e riavvia:

```bash
docker compose up -d
```

> Trasferire Prowlarr dietro la VPN rallenta le ricerche e può far scattare i
> sistemi anti-bot di Cloudflare (condividi l'IP con altri utenti VPN). Fai
> questa modifica solo se un tracker specifico lo richiede.

## 4.6.1 Senza VPN

La VPN è consigliata, non obbligatoria. Con `VPN_ENABLED=false` nel `.env`:

- il container `gluetun` **non parte**: il file `docker-compose.novpn.yml` gli
  assegna il profilo `vpn`, che non viene mai attivato;
- `qbittorrent` **non condivide più il namespace** di Gluetun: ha una rete
  propria e pubblica le porte 8080 e 6881;
- Radarr e Sonarr raggiungono qBittorrent su `http://qbittorrent:8080` invece
  di `http://gluetun:8080`;
- `verify-vpn.sh` e `diagnose-gluetun.sh` saltano i controlli con un avviso ed
  escono con codice 0 (non falliscono);
- `python3 scripts/status.py` mostra la sezione VPN come saltata.

Come attivarla (richiede Docker Compose **v2.24.4 o successivo**: i file usano
i tag `!reset` e `!override`):

```bash
# 1. Assicurati che VPN_ENABLED=false sia nel .env, poi:
cd /srv/media-stack
docker compose -f docker-compose.yml -f docker-compose.novpn.yml up -d

# 2. Per rendere la scelta permanente, scrivi nel .env:
#      COMPOSE_FILE=docker-compose.yml:docker-compose.novpn.yml
#    cosi' "docker compose up -d" usa i due file da solo.
```

Per un'installazione nuova `get.sh` fa tutto da solo:

```bash
sudo bash get.sh --no-vpn
```

⚠️ **Senza VPN il tuo IP pubblico è visibile a tutti i peer del torrent.**
Usa questa modalità solo per contenuti che hai il diritto di scaricare e se il
tuo provider/paese lo consente. Per tornare alla VPN: `VPN_ENABLED=true` nel
`.env`, cancella la riga `COMPOSE_FILE` (o impostala a `docker-compose.yml`),
poi `docker compose up -d --force-recreate gluetun qbittorrent`.

## 4.7 Diagnostica

```bash
docker compose logs --tail=100 gluetun
```

| Messaggio | Significato / rimedio |
|---|---|
| `VPN is CONNECTED` / `public IP address is ...` | tutto ok |
| `authentication failed` | chiave WireGuard errata o scaduta |
| `no server found` | `SERVER_COUNTRIES`/`SERVER_CITIES` scritti male o provider in manutenzione |
| `cannot dial ... i/o timeout` | UDP 51820 bloccato dalla tua rete: prova un altro server o provider |
| `lookup ... no such host` | DNS del container non funziona: rimuovi override DNS sull'host |
| container in `Restarting` | controlla l'errore immediatamente sopra |

Strumenti utili:

```bash
# Stato di salute interno di Gluetun
docker exec gluetun /gluetun-entrypoint healthcheck; echo "exit=$?"

# IP pubblico attraverso il tunnel
docker exec gluetun wget -qO- https://api.ipify.org; echo

# Test di risoluzione DNS attraverso il tunnel
docker exec gluetun nslookup example.com
```

### Verifica "kill-switch" reale

Dimostra che senza tunnel qBittorrent non ha rete (abbassa `tun0` per pochi
secondi; Gluetun lo ripristina da solo):

```bash
docker exec gluetun ip link set tun0 down
sleep 3
docker exec qbittorrent wget -qO- -T 5 https://api.ipify.org || echo "BLOCCATO (corretto)"
docker exec gluetun ip link set tun0 up
```

Risultato atteso: `BLOCCATO (corretto)` (timeout o "network unreachable").

Se invece compare un IP pubblico — e soprattutto se è quello di casa — **c'è un
leak**: controlla che qBittorrent non abbia `network_mode: bridge` o `host` e che
`FIREWALL_OUTBOUND_SUBNETS` non includa la rete da cui stai facendo il test.

## 4.8 Sicurezza e buone pratiche

- Il file `.env` contiene la chiave privata WireGuard: `chmod 600`, mai su Git.
- La cartella `data/gluetun/` contiene lo stato della VPN: la includono i backup
  (proteggi gli archivi con `chmod 600`, come fa `scripts/backup.sh`).
- Non esporre mai la WebUI di qBittorrent su Internet, nemmeno "solo per prova".
- Ruota la chiave WireGuard se sospetti una compromissione.
- Con la VPN attiva, tutta la macchina **non** è protetta: solo il namespace di
  Gluetun (quindi qBittorrent e, se configurato, Prowlarr) lo è.

## 4.9 Aggiornare Gluetun

Gluetun è l'unico componente che, se non aggiornato, può rompersi quando il
provider cambia i server. Aggiornalo con una certa frequenza:

```bash
docker compose pull gluetun && docker compose up -d gluetun
./scripts/verify-vpn.sh
```

Il tag è fissato in `.env` (`GLUETUN_TAG`): per aggiornare cambia il valore con
l'ultima release disponibile su <https://github.com/qdm12/gluetun/releases>.

## 4.10 Nomi di variabili aggiornati in Gluetun v3.41

Gluetun rinomina alcune variabili e segnala nei log quelle vecchie. Il compose
di questo stack usa già i nomi nuovi; se il tuo `.env` viene da una versione
precedente, aggiorna così:

| Vecchio nome | Nome corretto | Note |
|---|---|---|
| `DOT` | `DNS_SERVER` | `on`/`off`; il vecchio nome funziona ancora ma genera un avviso |
| `HEALTH_TARGET_ADDRESS` | `HEALTH_TARGET_ADDRESSES` | attenzione al **plurale** |
| `HEALTH_VPN_DURATION_INITIAL` | *(rimossa)* | obsoleta: va eliminata, non sostituita |
| `HEALTH_VPN_DURATION_ADDITION` | *(rimossa)* | obsoleta |
| `DOT_VERBOSITY`, `DOT_VERBOSITY_DETAILS`, `DOT_VALIDATION_LOGLEVEL` | `LOG_LEVEL` | obsolete |

Per controllare cosa sta usando davvero il container:

```bash
./scripts/diagnose-gluetun.sh      # sezione "Valori effettivamente passati a Gluetun"
```

### Modifiche all'ambiente: serve ricreare il container

Le variabili d'ambiente vengono applicate **alla creazione** del container, non
al riavvio. Dopo aver modificato `.env` (per esempio importando le chiavi:

```bash
docker compose up -d --force-recreate gluetun qbittorrent
```

Un semplice `docker compose restart gluetun` **non basta**: il container
ripartirebbe con le vecchie variabili e continuerebbe a dire
`private key is not set`.
