# 08 - Sicurezza e note legali

## 8.1 Nota legale (leggila per prima)

Questo stack è **software di automazione generico**: cerca su servizi di
indicizzazione configurabili dall'utente, delega il download a un client
BitTorrent e organizza file locali. Non include, distribuisce né suggerisce
alcuna fonte di contenuti.

**Scaricare, condividere o rendere disponibile materiale protetto da diritto
d'autore senza l'autorizzazione del titolare è illegale nella maggior parte dei
Paesi.** In Italia, tra l'altro:

- **Legge 22 aprile 1941 n. 633** (diritto d'autore) — gli artt. 171, 171-bis e
  171-ter puniscono la riproduzione e la diffusione abusiva di opere protette,
  anche a fini non commerciali;
- **D.Lgs. 9 aprile 2003 n. 70** — responsabilità dei prestatori di servizi;
- **Regolamento AGCOM** (delibera 680/13/CONS e successive) — tutela del
  diritto d'autore sulle reti di comunicazione elettronica;
- la condivisione in modalità *peer-to-peer* comporta di norma anche una
  attività di **distribuzione**, con aggravamento delle conseguenze.

Ognuno è **l'unico responsabile** dell'uso che fa di questi strumenti. Nessuna
configurazione tecnica (VPN, cifratura, kill-switch) rende legale un'attività
illecita: la VPN protegge la riservatezza del traffico, non attribuisce diritti.

### Usi legittimi e tipici

- copie di backup di DVD/Blu-ray/CD che possiedi;
- contenuti di pubblico dominio o con licenza libera (Creative Commons, archive.org);
- media creati da te (video di famiglia, riprese, musica);
- distribuzioni BitTorrent autorizzate (Linux ISO, giochi indie, demo);
- organizzazione e streaming dei tuoi contenuti su TV, tablet e telefono.

L'esempio pratico più comune e perfettamente legale è usare questo stack come
**media server personale**: Jellyfin + Radarr + Sonarr per catalogare una
collezione di file che già possiedi, con Jellyseerr come interfaccia di richieste
per la famiglia.

## 8.2 Superficie di attacco di questo stack

| Servizio | Rischio se esposto a Internet |
|---|---|
| qBittorrent WebUI | **critico**: accesso al client torrent, possibile esecuzione di comandi |
| Jellyseerr | alto: gestione utenti, credenziali del media server |
| Radarr / Sonarr / Prowlarr | alto: API key, configurazione dei download |
| Jellyfin | medio: accesso alla libreria, utenti |
| FlareSolverr | **critico**: proxy che esegue un browser headless, abusabile |
| Gluetun | basso (nessuna interfaccia web) |

Nel compose **solo FlareSolverr non pubblica porte** verso l'host: è
raggiungibile unicamente dalla rete interna Docker. Non pubblicarlo mai.

## 8.3 Checklist di irrobustimento

### Rete

- [ ] **Nessun port forwarding sul router** verso 5055/8096/7878/8989/9696/8080
- [ ] Le interfacce rispondono solo alla LAN (firewall dell'host o binding su IP)
- [ ] Per l'accesso da fuori usa **WireGuard/Tailscale**, non l'esposizione diretta
- [ ] Wi-Fi di casa con WPA3 e password robusta (chi è in LAN vede le interfacce)
- [ ] Valuta una VLAN separata per i dispositivi IoT/Fire TV

Esempio con `ufw`:

```bash
sudo ufw default deny incoming
sudo ufw default allow outgoing
sudo ufw allow from 192.168.1.0/24 to any port 22 proto tcp
sudo ufw allow from 192.168.1.0/24 to any port 8096,5055,7878,8989,9696,8080 proto tcp
sudo ufw enable
```

Accesso remoto sicuro con Tailscale (alternativa consigliata alla VPN del router):

```bash
curl -fsSL https://tailscale.com/install.sh | sh
sudo tailscale up
# poi raggiungi il server da fuori usando l'IP 100.x.y.z di Tailscale
```

### Credenziali

- [ ] Password diverse per Jellyfin, qBittorrent e l'utente di sistema
- [ ] `.env` con permessi `600` e mai in un repository Git
- [ ] API key trattate come password (non incollarle in chat o forum)
- [ ] Nessun servizio usa la password di default (`adminadmin`)
- [ ] Utenti Jellyfin con permessi minimi: *Allow media playback* sì,
      *Allow this user to manage the server* no, tranne per te

### Host

- [ ] Sistema aggiornato: `sudo apt update && sudo apt upgrade`
- [ ] Aggiornamenti di sicurezza automatici: `sudo apt install unattended-upgrades`
- [ ] Docker aggiornato; accesso al socket Docker solo agli amministratori
      (chi può parlare con `/var/run/docker.sock` è di fatto root sull'host)
- [ ] SSH con chiave, `PasswordAuthentication no`, `PermitRootLogin no`
- [ ] I container non girano con `--privileged` (in questo stack non serve)
- [ ] Backup conservati con permessi `600` e cifrati se finiscono nel cloud

### Dati

- [ ] Backup periodici e **test di ripristino** almeno una volta l'anno
- [ ] Nessun dato sensibile nelle quote/nel nome dei file condivisi
- [ ] Se condividi l'accesso con altre persone, informale che le richieste e la
      cronologia di visione sono registrate nel server

## 8.4 Privacy e VPN: cosa protegge davvero

| Protegge | Non protegge |
|---|---|
| L'IP visto dai peer BitTorrent (è quello del provider VPN) | Il fatto che tu abbia scaricato: il provider VPN conosce il tuo traffico |
| L'analisi del traffico da parte dell'ISP | Un tracker privato che registra il tuo account/passkey |
| Il DNS in chiaro (con `DOT=on`) | Errori di configurazione: se la VPN cade senza kill-switch, esci con l'IP reale |

Il kill-switch di Gluetun è la parte più importante: qBittorrent vive nel
namespace di rete della VPN, quindi se il tunnel non c'è non c'è rete.
Verificalo periodicamente con `./scripts/verify-vpn.sh`.

Consigli:

- scegli un provider con **politica no-log verificata** e, se possibile, pagato
  in modo anonimo;
- non usare un account tracker personale su reti pubbliche;
- considera che molti provider VPN sono soggetti a obblighi di conservazione dei
  dati nella loro giurisdizione.

## 8.5 Segnalazione di vulnerabilità

Se trovi un problema di sicurezza nei **file di questo repository** (script,
compose, credenziali hardcoded, permessi), correggilo direttamente e documenta la
modifica. Se riguarda uno dei progetti upstream, segnala a:

- Jellyfin: <https://github.com/jellyfin/jellyfin/security>
- Radarr/Sonarr/Prowlarr: repository GitHub ufficiali
- Jellyseerr: <https://github.com/seerr-team/seerr>
- Gluetun: <https://github.com/qdm12/gluetun>
- FlareSolverr: <https://github.com/FlareSolverr/FlareSolverr>

## 8.6 Manutenzione della sicurezza nel tempo

| Frequenza | Attività |
|---|---|
| Ogni mese | `./scripts/update.sh` (patch di sicurezza) |
| Ogni mese | rileggi la lista degli utenti Jellyfin/Jellyseerr |
| Ogni 3 mesi | ruota le API key, verifica i backup |
| Ogni 6 mesi | controlla le regole del firewall e i dispositivi in LAN |
| Ogni anno | test completo di ripristino su una macchina pulita |

Ricorda: **la sicurezza di questo stack è la sicurezza dell'host che lo ospita.**
Un server domestico esposto male è molto più pericoloso di un servizio che non
esponi affatto.
