#!/usr/bin/env bash
# =============================================================================
#  Hackflix - setup di Mullvad (WireGuard) in un solo comando
#
#  Legge il file di configurazione WireGuard scaricato da Mullvad (il .json
#  contenuto nello ZIP, oppure direttamente lo ZIP, oppure un .conf) e scrive
#  i valori corretti nel file .env:
#
#     WIREGUARD_PRIVATE_KEY, WIREGUARD_ADDRESSES, VPN_SERVICE_PROVIDER,
#     VPN_TYPE, VPN_PORT_FORWARDING, SERVER_COUNTRIES / SERVER_CITIES
#
#  Con Mullvad NON servono WIREGUARD_PUBLIC_KEY ne' WIREGUARD_ENDPOINT_IP:
#  Gluetun ricava endpoint e chiave pubblica dall'elenco server ufficiale.
#
#  Dove prendere il file:
#     https://mullvad.net/it/account/wireguard-config  -> genera -> scarica ZIP
#
#  Esempi:
#     ./scripts/mullvad-setup.sh ~/Scaricati/mullvad-wg-config.zip
#     ./scripts/mullvad-setup.sh mullvad-se-sto-wg-001.json --countries Sweden
#     ./scripts/mullvad-setup.sh wg0.conf --cities Zurich --owned-only
#     ./scripts/mullvad-setup.sh config.json --dry-run
#     ./scripts/mullvad-setup.sh config.json --restart
# =============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" &>/dev/null && pwd)"
# shellcheck source=lib/common.sh
source "$SCRIPT_DIR/lib/common.sh"

SCRIPT_PARENT="$(cd -- "$SCRIPT_DIR/.." &>/dev/null && pwd)"
STACK_DIR=""
ENV_FILE=""
ENV_ARG=""

# Pulizia cumulativa: un solo trap, cosi' nessun file temporaneo resta in giro.
# "return 0" e' essenziale: il trap non deve MAI alterare l'exit code dello script.
CLEANUP_PATHS=()
cleanup() {
  local p
  for p in "${CLEANUP_PATHS[@]:-}"; do
    [[ -z "$p" ]] || rm -rf "$p"
  done
  return 0
}
trap cleanup EXIT
DRY_RUN=0
DO_RESTART=0
KEEP_IPV6=0
COUNTRIES=""
CITIES=""
OWNED_ONLY=""
INPUT=""

usage() {
  sed -n '2,28p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
  cat <<'EOF'

Opzioni:
  --env FILE        file .env da aggiornare       (default: ./.env)
  --countries LIST  SERVER_COUNTRIES, es. "Sweden,Switzerland"
  --cities LIST     SERVER_CITIES, es. "Zurich,Amsterdam"
  --owned-only      usa solo server di proprieta' Mullvad (OWNED_ONLY=yes)
  --keep-ipv6       mantiene anche l'indirizzo IPv6 in WIREGUARD_ADDRESSES
  --restart         riavvia gluetun e verifica subito la VPN
  --dry-run         mostra cosa farebbe senza scrivere nulla
  -h, --help        questo messaggio
EOF
}

# --- Argomenti ---------------------------------------------------------------
while [[ $# -gt 0 ]]; do
  case "$1" in
    --env)        ENV_ARG="${2:?}"; shift 2 ;;
    --countries)  COUNTRIES="${2:?}"; shift 2 ;;
    --cities)     CITIES="${2:?}"; shift 2 ;;
    --owned-only) OWNED_ONLY="yes"; shift ;;
    --keep-ipv6)  KEEP_IPV6=1; shift ;;
    --restart)    DO_RESTART=1; shift ;;
    --dry-run)    DRY_RUN=1; shift ;;
    -h|--help)    usage; exit 0 ;;
    -*)           die "opzione sconosciuta: $1 (usa --help)" ;;
    *)            INPUT="$1"; shift ;;
  esac
done

[[ -n "$INPUT" ]] || { usage; echo; die "indica il file di configurazione WireGuard di Mullvad"; }

# Determinazione del file .env:
#  * --env esplicito ha sempre la precedenza;
#  * altrimenti si individua lo stack (la copia degli script potrebbe essere nel
#    repository mentre lo stack e' installato in /srv/media-stack).
if [[ -n "$ENV_ARG" ]]; then
  ENV_FILE="$ENV_ARG"
  STACK_DIR="$(cd -- "$(dirname -- "$ENV_FILE")" &>/dev/null && pwd)"
else
  STACK_DIR="$(resolve_stack_dir "$SCRIPT_PARENT" "$PWD" "/srv/media-stack" "$HOME/media-stack")"
  ENV_FILE="$STACK_DIR/.env"
fi
ENV_FILE="$STACK_DIR/$(basename -- "$ENV_FILE")"

# Se l'argomento e' una directory, cerca dentro il file di configurazione.
if [[ -d "$INPUT" ]]; then
  TROVATO="$(find "$INPUT" -maxdepth 2 -type f \
      \( -iname 'mullvad*.zip' -o -iname 'mullvad*.json' -o -iname '*.conf' \) \
      2>/dev/null | sort | head -n1)"
  [[ -n "$TROVATO" ]] || die "nessun file .zip/.json/.conf in $INPUT"
  log_dim "directory indicata: uso $(basename "$TROVATO")"
  INPUT="$TROVATO"
fi

# File non trovato: cerca nelle cartelle di download piu' comuni e proponi.
if [[ ! -f "$INPUT" ]]; then
  log_error "file non trovato: $INPUT"
  shopt -s nocaseglob nullglob
  CANDIDATI=()
  for d in "$HOME/Scaricati" "$HOME/Downloads" "$HOME/Desktop" "$HOME/Documenti" \
           "$HOME/Documents" "$PWD" "$STACK_DIR"; do
    [[ -d "$d" ]] || continue
    for f in "$d"/*mullvad* "$d"/*wireguard* "$d"/*wg*.conf "$d"/*wg*.json; do
      [[ -f "$f" ]] && CANDIDATI+=("$f")
    done
  done
  shopt -u nocaseglob nullglob
  if (( ${#CANDIDATI[@]} > 0 )); then
    log_info "forse cercavi uno di questi file?"
    while IFS= read -r f; do log_dim "  $f"; done < <(printf '%s\n' "${CANDIDATI[@]}" | sort -u | head -n 15)
    log_dim "Rilancia indicando il percorso completo."
  else
    log_info "Scarica la configurazione da https://mullvad.net/it/account/wireguard-config"
    log_dim "poi passa il percorso completo, ad esempio:"
    log_dim "  ./scripts/mullvad-setup.sh \"\$HOME/Downloads/mullvad-wireguard-config.zip\""
    log_dim "  ./scripts/mullvad-setup.sh \"\$HOME/Scaricati\"        # cerca dentro la cartella"
  fi
  exit 1
fi

log_step "Configurazione Mullvad"
log_info "file sorgente : $INPUT"
log_info "file .env     : $ENV_FILE"

# =============================================================================
#  1. LETTURA DEL FILE (JSON, CONF o ZIP)
# =============================================================================
SOURCES=("$INPUT")

if [[ "$INPUT" == *.zip ]]; then
  need_cmd unzip "Installa unzip: sudo apt install unzip"
  TMPDIR_WG="$(mktemp -d)"
  CLEANUP_PATHS+=("$TMPDIR_WG")
  unzip -q -o "$INPUT" -d "$TMPDIR_WG"
  mapfile -t ESTRATTI < <(find "$TMPDIR_WG" -type f \( -name '*.json' -o -name '*.conf' \) | sort)
  (( ${#ESTRATTI[@]} > 0 )) || die "nello ZIP non ci sono file .json o .conf"
  SOURCES=("${ESTRATTI[@]}")
  log_info "file nello ZIP : ${#SOURCES[@]} (uso il primo: $(basename "${SOURCES[0]}"))"
fi

PRIVATE_KEY=""
ADDRESSES_RAW=""
for f in "${SOURCES[@]}"; do
  # Formato JSON di Mullvad: {"PrivateKey": "...", "Address": "10.64.0.1/32,fc00::/128", ...}
  k="$(sed -n 's/.*"PrivateKey"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' "$f" | head -n1)"
  a="$(sed -n 's/.*"Address"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' "$f" | head -n1)"
  # Formato .conf (wg-quick)
  if [[ -z "$k" ]]; then
    k="$(sed -n 's/^[[:space:]]*PrivateKey[[:space:]]*=[[:space:]]*//p' "$f" | head -n1 | tr -d '\r' | tr -d '[:space:]')"
  fi
  if [[ -z "$a" ]]; then
    a="$(sed -n 's/^[[:space:]]*Address[[:space:]]*=[[:space:]]*//p' "$f" | head -n1 | tr -d '\r' | tr -d '[:space:]')"
  fi
  if [[ -n "$k" && -n "$a" ]]; then
    PRIVATE_KEY="$k"
    ADDRESSES_RAW="$a"
    break
  fi
done

[[ -n "$PRIVATE_KEY" ]] || die "non ho trovato 'PrivateKey' nel file: e' una configurazione WireGuard di Mullvad?"
[[ -n "$ADDRESSES_RAW" ]] || die "non ho trovato 'Address' nel file"

# =============================================================================
#  2. VALIDAZIONE E NORMALIZZAZIONE
# =============================================================================
if [[ ! "$PRIVATE_KEY" =~ ^[A-Za-z0-9+/]{42,44}=?$ ]]; then
  die "'PrivateKey' non ha il formato di una chiave WireGuard (base64, 44 caratteri)."
fi

# Mullvad fornisce "IPv4,IPv6": per default teniamo solo l'IPv4, che e' quello
# che serve per il traffico torrent e non richiede IPv6 abilitato sull'host.
IFS=',' read -r -a ADDR_LIST <<< "$ADDRESSES_RAW"
ADDRESS_V4=""
ADDRESS_V6=""
for addr in "${ADDR_LIST[@]}"; do
  addr="$(printf '%s' "$addr" | tr -d '[:space:]')"
  [[ -z "$addr" ]] && continue
  if [[ "$addr" == *:* ]]; then
    [[ -z "$ADDRESS_V6" ]] && ADDRESS_V6="$addr"
  else
    [[ -z "$ADDRESS_V4" ]] && ADDRESS_V4="$addr"
  fi
done

[[ -n "$ADDRESS_V4" ]] || die "non ho trovato un indirizzo IPv4 in '$ADDRESSES_RAW'"
if (( KEEP_IPV6 )) && [[ -n "$ADDRESS_V6" ]]; then
  WIREGUARD_ADDRESSES="$ADDRESS_V4,$ADDRESS_V6"
else
  WIREGUARD_ADDRESSES="$ADDRESS_V4"
fi

log_ok "chiave WireGuard valida: ${PRIVATE_KEY:0:6}…${PRIVATE_KEY: -4}"
log_info "indirizzo IPv4        : $ADDRESS_V4"
if [[ -n "$ADDRESS_V6" ]]; then
  if (( KEEP_IPV6 )); then
    log_info "indirizzo IPv6        : $ADDRESS_V6 (incluso)"
  else
    log_dim  "indirizzo IPv6        : $ADDRESS_V6 (ignorato: usa --keep-ipv6 per includerlo)"
  fi
fi

# =============================================================================
#  3. SCRITTURA DEL FILE .env
# =============================================================================
if [[ ! -f "$ENV_FILE" ]]; then
  log_error "non trovo il file di configurazione dello stack: $ENV_FILE"
  log_hint "Lo stack installato di norma si trova in /srv/media-stack. Due modi:"
  if [[ -f /srv/media-stack/.env ]]; then
    log_hint "  1) indica il .env corretto:"
    log_hint "     ./scripts/mullvad-setup.sh \"$INPUT\" --env /srv/media-stack/.env"
  fi
  log_hint "  2) esegui lo script dalla directory dello stack:"
  log_hint "     cd /srv/media-stack && ./scripts/mullvad-setup.sh \"$INPUT\""
  log_hint "Se lo stack non e' ancora installato: sudo ./scripts/install.sh"
  exit 1
fi

# Imposta o sostituisce una variabile preservando il resto del file.
set_env_var() {
  local key="$1" value="$2" file="$3" tmp
  tmp="$(mktemp)"
  awk -v k="$key" -v v="$value" '
    BEGIN { done = 0 }
    index($0, k "=") == 1 { print k "=" v; done = 1; next }
    { print }
    END { if (!done) print k "=" v }
  ' "$file" > "$tmp"
  cat "$tmp" > "$file"
  rm -f "$tmp"
}

declare -A VARS=(
  [VPN_SERVICE_PROVIDER]="mullvad"
  [VPN_TYPE]="wireguard"
  [WIREGUARD_PRIVATE_KEY]="$PRIVATE_KEY"
  [WIREGUARD_ADDRESSES]="$WIREGUARD_ADDRESSES"
  # Con Mullvad endpoint e chiave pubblica arrivano dall'API di Gluetun:
  # questi campi vanno svuotati per non forzare un server custom.
  [WIREGUARD_PUBLIC_KEY]=""
  [WIREGUARD_ENDPOINT_IP]=""
  [WIREGUARD_ENDPOINT_PORT]=""
  # Mullvad ha rimosso il port forwarding: lo lasciamo disattivato.
  [VPN_PORT_FORWARDING]="off"
  [VPN_PORT_FORWARDING_PROVIDER]=""
)
[[ -n "$COUNTRIES"  ]] && VARS[SERVER_COUNTRIES]="$COUNTRIES"
[[ -n "$CITIES"     ]] && VARS[SERVER_CITIES]="$CITIES"
[[ -n "$OWNED_ONLY" ]] && VARS[OWNED_ONLY]="$OWNED_ONLY"

log_step "Aggiornamento di $ENV_FILE"
if (( DRY_RUN )); then
  for key in "${!VARS[@]}"; do
    value="${VARS[$key]}"
    if [[ "$key" == "WIREGUARD_PRIVATE_KEY" && -n "$value" ]]; then
      value="${value:0:6}…${value: -4}"
    fi
    printf '    %s[dry-run]%s %s=%s\n' "$C_DIM" "$C_RESET" "$key" "$value"
  done
  log_dim "nessuna modifica scritta"
  exit 0
fi

BACKUP="$ENV_FILE.bak-$(date +%Y%m%d-%H%M%S)"
cp -p "$ENV_FILE" "$BACKUP"
chmod 600 "$BACKUP" 2>/dev/null || true
log_dim "backup del file precedente: $(basename "$BACKUP")"

# Tutte le modifiche vengono applicate a una copia di lavoro e solo alla fine
# scritte nel .env in un'unica operazione: se lo script venisse interrotto a
# metà (Ctrl+C, pipe chiusa), il file resta comunque coerente.
WORK="$(mktemp)"
CLEANUP_PATHS+=("$WORK")
cp "$ENV_FILE" "$WORK"
for key in "${!VARS[@]}"; do
  set_env_var "$key" "${VARS[$key]}" "$WORK"
done

# Controllo di sanita' PRIMA di toccare il file vero.
if ! grep -qE "^WIREGUARD_PRIVATE_KEY=${PRIVATE_KEY}$" "$WORK"; then
  die "controllo interno fallito: la chiave privata non e' stata scritta. $ENV_FILE non e' stato modificato."
fi
if ! grep -qE "^VPN_SERVICE_PROVIDER=mullvad$" "$WORK"; then
  die "controllo interno fallito: provider non impostato. $ENV_FILE non e' stato modificato."
fi

cat "$WORK" > "$ENV_FILE"
chmod 600 "$ENV_FILE"
log_ok "${#VARS[@]} variabili aggiornate (private key mascherata nei log)"

# Riepilogo leggibile
log_step "Configurazione risultante"
for key in VPN_SERVICE_PROVIDER VPN_TYPE WIREGUARD_ADDRESSES SERVER_COUNTRIES SERVER_CITIES OWNED_ONLY VPN_PORT_FORWARDING; do
  value="$(grep -E "^${key}=" "$ENV_FILE" | tail -n1 | cut -d= -f2- || true)"
  [[ -n "$value" ]] && log_info "$(printf '%-24s %s' "$key" "$value")" || true
done

# =============================================================================
#  4. RIAVVIO E VERIFICA (opzionale)
# =============================================================================
log_step "Prossimi passi"
if (( DO_RESTART )); then
  need_cmd docker "Installa Docker per riavviare lo stack"
  COMPOSE="$(compose_cmd)"
  log_info "riavvio di gluetun ..."
  (cd "$STACK_DIR" && $COMPOSE up -d gluetun qbittorrent) || die "riavvio non riuscito"

  log_info "attendo che il tunnel sia attivo (fino a 90 s) ..."
  for _ in $(seq 1 30); do
    health="$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}n/d{{end}}' gluetun 2>/dev/null || echo assente)"
    [[ "$health" == "healthy" ]] && break
    sleep 3
  done
  [[ "${health:-}" == "healthy" ]] && log_ok "gluetun: healthy" || log_warn "gluetun: $health (controlla i log)"

  "$SCRIPT_DIR/verify-vpn.sh" || die "la verifica della VPN non e' passata: NON scaricare nulla"
else
  cat <<EOF

    1) Riavvia il tunnel per applicare i nuovi valori:
         cd $STACK_DIR && docker compose up -d gluetun qbittorrent

    2) Verifica che il traffico esca da Mullvad:
         ./scripts/verify-vpn.sh

    3) Se hai cambiato solo il paese/citta', basta un riavvio di gluetun.

  Nota: Mullvad non offre piu' il port forwarding, quindi lo stack resta
  configurato con VPN_PORT_FORWARDING=off. Le prestazioni si ottengono
  scegliendo server vicini e poco congestionati (--cities).

EOF
fi

log_ok "Configurazione Mullvad completata."
