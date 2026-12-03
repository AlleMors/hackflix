#!/usr/bin/env bash
# =============================================================================
#  Hackflix - diagnosi di Gluetun (VPN)
#
#  Raccoglie in un unico output tutto quello che serve per capire perche' il
#  tunnel non si alza: configurazione (segreti mascherati), stato del container,
#  esito dell'healthcheck, log, test di rete dentro il namespace VPN.
#
#     ./scripts/diagnose-gluetun.sh              # output leggibile
#     ./scripts/diagnose-gluetun.sh --log 200    # piu' righe di log
#     ./scripts/diagnose-gluetun.sh --raw        # senza analisi automatica
#
#  Si puo' incollare l'output in una richiesta di aiuto: le chiavi sono mascherate.
# =============================================================================
set -uo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" &>/dev/null && pwd)"
# shellcheck source=lib/common.sh
source "$SCRIPT_DIR/lib/common.sh"
# Lo stack puo' essere in un'altra directory rispetto alla copia degli script
# (tipicamente /srv/media-stack): individua quella che contiene il .env reale.
STACK_DIR="$(resolve_stack_dir "$(cd -- "$SCRIPT_DIR/.." &>/dev/null && pwd)" \
  "$PWD" "/srv/media-stack" "$HOME/media-stack")"

INVOCATION_DIR="$PWD"
cd "$STACK_DIR"

LOG_LINES=80
RAW=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --log) LOG_LINES="${2:?}"; shift 2 ;;
    --raw) RAW=1; shift ;;
    -h|--help) sed -n '2,15p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) die "opzione sconosciuta: $1" ;;
  esac
done

load_env_file "$STACK_DIR/.env"
require_docker || exit 1
COMPOSE="$(compose_cmd)"

if ! vpn_enabled; then
  echo
  log_step "VPN disattivata (VPN_ENABLED=false)"
  log_warn "non c'e' un tunnel Gluetun da diagnosticare: qBittorrent ha rete propria."
  log_hint "Per attivare la VPN:  VPN_ENABLED=true nel .env, poi"
  log_hint "  cd $STACK_DIR && docker compose up -d --force-recreate gluetun qbittorrent"
  log_hint "Poi rilancia:  ./scripts/diagnose-gluetun.sh"
  echo
  exit 0
fi

# Maschera un segreto lasciando visibili inizio e fine.
mask() {
  local v="${1:-}"
  if [[ -z "$v" ]]; then printf '(vuoto)'; return; fi
  if (( ${#v} <= 12 )); then printf '***'; return; fi
  printf '%s…%s (%d caratteri)' "${v:0:6}" "${v: -4}" "${#v}"
}

VALORE() { grep -E "^$1=" "$STACK_DIR/.env" 2>/dev/null | tail -n1 | cut -d= -f2- || true; }

echo
echo "==================================================================="
echo " DIAGNOSI GLUETUN - $(date '+%Y-%m-%d %H:%M:%S')"
echo "==================================================================="

# -----------------------------------------------------------------------------
#  1. CONFIGURAZIONE (segreti mascherati)
# -----------------------------------------------------------------------------
echo
echo "--- Configurazione VPN nel file .env ---"
for key in VPN_SERVICE_PROVIDER VPN_TYPE WIREGUARD_ADDRESSES SERVER_COUNTRIES SERVER_CITIES \
           SERVER_HOSTNAMES OWNED_ONLY DOT BLOCK_MALICIOUS VPN_PORT_FORWARDING \
           FIREWALL_INPUT_PORTS FIREWALL_OUTBOUND_SUBNETS LAN_SUBNET STACK_SUBNET; do
  printf '  %-28s %s\n' "$key" "$(VALORE "$key")"
done
for key in WIREGUARD_PRIVATE_KEY WIREGUARD_PUBLIC_KEY WIREGUARD_ENDPOINT_IP; do
  printf '  %-28s %s\n' "$key" "$(mask "$(VALORE "$key")")"
done

# Coerenza con docker-compose.yml (i valori arrivano davvero al container?)
if $COMPOSE config >/dev/null 2>&1; then
  echo
  echo "--- Valori effettivamente passati a Gluetun da Compose ---"
  $COMPOSE config 2>/dev/null | awk '
    /^  gluetun:/ {ingluetun=1}
    ingluetun && /^  [a-z]/ && !/^  gluetun:/ {ingluetun=0}
    ingluetun && /WIREGUARD_PRIVATE_KEY:/ {
      val = $0; sub(/^[^:]*:[[:space:]]*/, "", val)
      if (val == "" || val == "\"\"") {
        print "  WIREGUARD_PRIVATE_KEY: (VUOTO - Gluetun non parte)"
      } else {
        print "  WIREGUARD_PRIVATE_KEY: ***mascherata*** (" length(val) " caratteri)"
      }
      next
    }
    ingluetun && /(VPN_SERVICE_PROVIDER|VPN_TYPE|WIREGUARD_ADDRESSES|SERVER_|OWNED_ONLY|DOT|BLOCK_MALICIOUS|FIREWALL_|VPN_PORT_FORWARDING):/ {
      print "  " $0
    }'
fi

# -----------------------------------------------------------------------------
#  2. STATO DEL CONTAINER
# -----------------------------------------------------------------------------
echo
echo "--- Stato del container ---"
if ! docker inspect gluetun >/dev/null 2>&1; then
  echo "  il container 'gluetun' NON esiste: esegui  docker compose up -d gluetun"
  exit 1
fi
STATO="$(docker inspect -f '{{.State.Status}}' gluetun)"
printf '  %-22s %s\n' "stato"        "$STATO"
printf '  %-22s %s\n' "creato il"    "$(docker inspect -f '{{.Created}}' gluetun)"
printf '  %-22s %s\n' "dir. progetto" "$(docker inspect -f '{{index .Config.Labels "com.docker.compose.project.working_dir"}}' gluetun 2>/dev/null)"
printf '  %-22s %s\n' "compose usato" "$(docker inspect -f '{{index .Config.Labels "com.docker.compose.project.config_files"}}' gluetun 2>/dev/null)"
printf '  %-22s %s\n' "health"       "$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}n/d{{end}}' gluetun)"
printf '  %-22s %s\n' "exit code"    "$(docker inspect -f '{{.State.ExitCode}}' gluetun)"
printf '  %-22s %s\n' "riavvii"      "$(docker inspect -f '{{.RestartCount}}' gluetun)"
printf '  %-22s %s\n' "avviato da"   "$(docker inspect -f '{{.State.StartedAt}}' gluetun)"
printf '  %-22s %s\n' "network_mode" "$(docker inspect -f '{{.HostConfig.NetworkMode}}' gluetun)"

echo
echo "--- Esito dell'healthcheck di Gluetun (ultimi tentativi) ---"
HEALTH_JSON="$(docker inspect -f '{{json .State.Health}}' gluetun 2>/dev/null)"
if [[ -n "$HEALTH_JSON" && "$HEALTH_JSON" != "<no value>" ]]; then
  if command -v jq >/dev/null 2>&1; then
    printf '%s' "$HEALTH_JSON" | jq -r '.Log[-4:][] | "  [\(.End | split(".")[0])] exit=\(.ExitCode) \(.Output | gsub("\n"; " ") | .[0:300])"' 2>/dev/null || echo "  $HEALTH_JSON"
  else
    echo "  $HEALTH_JSON" | head -c 2000
  fi
else
  echo "  (nessun healthcheck registrato)"
fi

if [[ "$STATO" != "running" ]]; then
  echo
  echo "--- Perche' non gira: ultimi errori ---"
  docker logs --tail 300 gluetun 2>&1 | grep -iE "error|fatal|cannot|refus" | tail -5 | sed 's/^/  /' \
    || echo "  (nessuna riga di errore trovata)"
fi

echo
echo "--- Variabili realmente presenti DENTRO il container ---"
CONTAINER_ENV="$(docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' gluetun 2>/dev/null)"
env_container() {
  printf '%s\n' "$CONTAINER_ENV" | grep -E "^$1=" | head -n1 | cut -d= -f2- || true
}
for key in WIREGUARD_PRIVATE_KEY WIREGUARD_ADDRESSES VPN_SERVICE_PROVIDER VPN_TYPE; do
  valore="$(env_container "$key")"
  if [[ "$key" == "WIREGUARD_PRIVATE_KEY" ]]; then
    if [[ -z "$valore" ]]; then
      printf '  %-26s %s\n' "$key" "(VUOTO: ecco perche' Gluetun si ferma)"
    else
      printf '  %-26s %s\n' "$key" "***mascherata*** (${#valore} caratteri)"
    fi
  else
    printf '  %-26s %s\n' "$key" "${valore:-(vuoto)}"
  fi
done

# -----------------------------------------------------------------------------
#  3. LOG
# -----------------------------------------------------------------------------
echo
echo "--- Ultime $LOG_LINES righe di log ---"
docker logs --tail "$LOG_LINES" gluetun 2>&1 | sed 's/^/  /'

# -----------------------------------------------------------------------------
#  4. TEST DI RETE NEL NAMESPACE VPN
# -----------------------------------------------------------------------------
echo
echo "--- Test dentro il namespace di Gluetun ---"
if [[ "$(docker inspect -f '{{.State.Status}}' gluetun)" == "running" ]]; then
  TUN_INFO="$(docker exec gluetun ip -brief addr show tun0 2>/dev/null | head -n1 | tr -s ' ')"
  # Nota: dentro ${VAR:-...} un apostrofo aprirebbe una stringa anche tra
  # doppi apici, quindi il testo predefinito va scritto senza apostrofi.
  printf '  %-34s %s\n' "interfaccia tun0" "${TUN_INFO:-ASSENTE (tunnel non attivo)}"

  PUBIP="$(docker exec gluetun sh -c 'wget -qO- -T 8 https://api.ipify.org 2>/dev/null' | tr -d '\n')"
  printf '  %-34s %s\n' "IP pubblico via tunnel" "${PUBIP:-nessuna risposta}"

  printf '  %-34s ' "risoluzione DNS (example.com)"
  docker exec gluetun nslookup example.com >/dev/null 2>&1 && echo "OK" || echo "FALLITA"

  printf '  %-34s ' "HTTPS verso 1.1.1.1 (health target)"
  docker exec gluetun sh -c 'wget -qO- -T 5 https://1.1.1.1 >/dev/null 2>&1' && echo "OK" || echo "FALLITO"

  printf '  %-34s ' "/dev/net/tun nel container"
  docker exec gluetun test -e /dev/net/tun && echo "presente" || echo "ASSENTE"
else
  echo "  container non in esecuzione: salto i test di rete"
fi

# -----------------------------------------------------------------------------
#  5. ANALISI AUTOMATICA
# -----------------------------------------------------------------------------
LOGS="$(docker logs --tail 400 gluetun 2>&1)"

suggerisci() { printf '  → %s\n' "$1"; }

echo
echo "--- Analisi ---"
PROBLEMI=0

# Cartella trappola: contiene il compose ma non il .env (tipico: il repository).
if [[ "$INVOCATION_DIR" != "$STACK_DIR" && -f "$INVOCATION_DIR/docker-compose.yml" && ! -f "$INVOCATION_DIR/.env" ]]; then
  PROBLEMI=$((PROBLEMI + 1))
  echo "  ✘ hai lanciato gli script da $INVOCATION_DIR, che contiene un"
  echo "     docker-compose.yml ma NON un .env: se esegui 'docker compose' da li',"
  echo "     il container viene ricreato con variabili VUOTE."
  suggerisci "Per ogni comando usa la directory dello stack: cd $STACK_DIR"
fi

# Confronto decisivo: la chiave che Compose RENDE in questa directory...
CHIAVE_RESO="$(cd "$STACK_DIR" && $COMPOSE config 2>/dev/null \
  | awk '/WIREGUARD_PRIVATE_KEY:/ {sub(/^[^:]*:[[:space:]]*/, ""); print; exit}')"
CHIAVE_RESO="${CHIAVE_RESO%\"}"
CHIAVE_RESO="${CHIAVE_RESO#\"}"
# ...e quella che il container ha DAVVERO ricevuto.
CHIAVE_CONTAINER="$(printf '%s\n' "$CONTAINER_ENV" | grep -E '^WIREGUARD_PRIVATE_KEY=' | head -n1 | cut -d= -f2- || true)"

if [[ -n "$CHIAVE_RESO" && -z "$CHIAVE_CONTAINER" ]]; then
  PROBLEMI=$((PROBLEMI + 1))
  echo "  ✘ contraddizione: il compose di $STACK_DIR ha la chiave, il container NO"
  echo "     Il container e' stato creato da un'altra directory, che non ha il .env."
  echo "     Directory usata: $(docker inspect -f '{{index .Config.Labels "com.docker.compose.project.working_dir"}}' gluetun 2>/dev/null)"
  suggerisci "cd $STACK_DIR && docker compose up -d --force-recreate gluetun qbittorrent"
fi

# Prova decisiva: Gluetun rifiuta la configurazione all'avvio.
if grep -qi "private key is not set" <<<"$LOGS"; then
  PROBLEMI=$((PROBLEMI + 1))
  echo "  ✘ Gluetun si ferma con: 'Wireguard settings: private key is not set'"
  if [[ -n "$(VALORE WIREGUARD_PRIVATE_KEY)" ]]; then
    echo "     La chiave C'E' nel .env: il container non l'ha ricevuta."
    echo "     Le variabili d'ambiente si applicano alla CREAZIONE del container:"
    echo "     ricrealo DALLA DIRECTORY DELLO STACK (non da quella degli script)."
    suggerisci "cd $STACK_DIR && docker compose up -d --force-recreate gluetun qbittorrent"
  else
    suggerisci "Importa la configurazione Mullvad:  ./scripts/mullvad-setup.sh ~/Downloads"
    suggerisci "Poi: cd $STACK_DIR && docker compose up -d --force-recreate gluetun qbittorrent"
  fi
elif [[ -z "$(VALORE WIREGUARD_PRIVATE_KEY)" ]]; then
  PROBLEMI=$((PROBLEMI + 1))
  echo "  ✘ WIREGUARD_PRIVATE_KEY e' VUOTA nel file .env"
  suggerisci "Importa la configurazione Mullvad:  ./scripts/mullvad-setup.sh ~/Downloads"
  suggerisci "Poi: docker compose up -d --force-recreate gluetun qbittorrent"
fi
if [[ -z "$(VALORE WIREGUARD_ADDRESSES)" ]] && [[ "$(VALORE VPN_TYPE)" == "wireguard" ]]; then
  PROBLEMI=$((PROBLEMI + 1))
  echo "  ✘ WIREGUARD_ADDRESSES e' VUOTA (con WireGuard e' obbligatoria: es. 10.64.x.y/32)"
fi
if [[ "$(VALORE VPN_SERVICE_PROVIDER)" == "mullvad" ]] && [[ -n "$(VALORE WIREGUARD_ENDPOINT_IP)" ]]; then
  PROBLEMI=$((PROBLEMI + 1))
  echo "  ✘ con Mullvad WIREGUARD_ENDPOINT_IP deve restare VUOTA"
  suggerisci "Svuota WIREGUARD_ENDPOINT_IP e WIREGUARD_PUBLIC_KEY nel .env"
fi
if grep -qi "authentication failed\|unauthorized\|invalid.*key\|401" <<<"$LOGS"; then
  PROBLEMI=$((PROBLEMI + 1))
  echo "  ✘ il provider ha rifiutato l'autenticazione"
  suggerisci "Chiave scaduta/errata o account Mullvad senza tempo residuo: rigenera il file WireGuard"
fi
if grep -qi "no server found\|no servers\|filter" <<<"$LOGS"; then
  PROBLEMI=$((PROBLEMI + 1))
  echo "  ✘ nessun server VPN selezionato con i filtri attuali"
  suggerisci "Svuota SERVER_CITIES/SERVER_HOSTNAMES o correggi SERVER_COUNTRIES (es. Sweden)"
fi
if grep -qi "i/o timeout\|connection timed out\|no route to host" <<<"$LOGS"; then
  PROBLEMI=$((PROBLEMI + 1))
  echo "  ✘ il server VPN non risponde (timeout di rete)"
  suggerisci "Prova un altro paese/citta'; verifica che il router non blocchi UDP 51820"
fi
if grep -qiE "(dns|resolver)[^\n]*(fail|error|timeout|refus)|cannot resolve|no such host|lookup .* (failed|timed out)" <<<"$LOGS"; then
  PROBLEMI=$((PROBLEMI + 1))
  echo "  ✘ problemi di risoluzione DNS dentro il container"
  suggerisci "Prova DNS_SERVER=off nel .env per una verifica, poi rimettilo on"
fi

# Variabili deprecate: non impediscono il funzionamento, ma vanno aggiornate.
DEPRECATE="$(grep -oE "old environment variable [A-Z_]+|[A-Z_]+ is obsolete" <<<"$LOGS" | sort -u)"
if [[ -n "$DEPRECATE" ]]; then
  echo "  ! Gluetun segnala variabili deprecate:"
  while IFS= read -r riga; do echo "      $riga"; done <<<"$DEPRECATE"
  suggerisci "Aggiorna le variabili (es. DOT -> DNS_SERVER, HEALTH_TARGET_ADDRESS -> HEALTH_TARGET_ADDRESSES)"
  suggerisci "Rimuovi quelle obsolete dal docker-compose.yml (es. HEALTH_VPN_DURATION_INITIAL)"
fi
if grep -qi "cannot.*tun\|tun.*not found\|operation not permitted" <<<"$LOGS"; then
  PROBLEMI=$((PROBLEMI + 1))
  echo "  ✘ problema con /dev/net/tun o con i privilegi"
  suggerisci "Sull'host: sudo modprobe tun && ls -l /dev/net/tun"
fi

if (( PROBLEMI == 0 )); then
  echo "  nessun problema evidente dai log."
  suggerisci "Attendi 30-60 s: la prima connessione puo' richiedere tempo (HEALTH_VPN_DURATION_INITIAL)."
  suggerisci "Se resta unhealthy, incolla questo output: il problema e' nel dettaglio dell'healthcheck qui sopra."
fi

echo
echo "==================================================================="
echo " Nota: finche' Gluetun non e' healthy, qBittorrent resta fermo."
echo " E' il kill-switch che funziona: e' voluto, non un errore."
echo "==================================================================="
echo
