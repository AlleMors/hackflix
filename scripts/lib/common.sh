#!/usr/bin/env bash
# =============================================================================
#  Hackflix - funzioni condivise dagli script bash
#  Uso:  source "$(dirname "${BASH_SOURCE[0]}")/lib/common.sh"
# =============================================================================

# --- Colori (disattivati se non è un terminale o se NO_COLOR è impostato) ----
if [[ -t 1 ]] && [[ -z "${NO_COLOR:-}" ]]; then
  C_RESET=$'\033[0m'; C_BOLD=$'\033[1m'; C_DIM=$'\033[2m'
  C_RED=$'\033[31m'; C_GREEN=$'\033[32m'; C_YELLOW=$'\033[33m'
  C_BLUE=$'\033[34m'; C_CYAN=$'\033[36m'
else
  C_RESET=''; C_BOLD=''; C_DIM=''
  C_RED=''; C_GREEN=''; C_YELLOW=''; C_BLUE=''; C_CYAN=''
fi

log_step()  { printf '\n%s==>%s %s%s%s\n' "$C_BLUE" "$C_RESET" "$C_BOLD" "$*" "$C_RESET"; }
log_info()  { printf '    %s\n' "$*"; }
log_dim()   { printf '    %s%s%s\n' "$C_DIM" "$*" "$C_RESET"; }
# Variante di log_dim su stderr: da usare per le righe di dettaglio di un avviso,
# cosi' l'avviso e i suoi suggerimenti restano insieme e in ordine.
log_hint()  { printf '    %s%s%s\n' "$C_DIM" "$*" "$C_RESET" >&2; }
log_ok()    { printf '    %s✔%s %s\n' "$C_GREEN" "$C_RESET" "$*"; }
log_warn()  { printf '    %s!%s %s\n' "$C_YELLOW" "$C_RESET" "$*" >&2; }
log_error() { printf '    %s✘%s %s\n' "$C_RED" "$C_RESET" "$*" >&2; }
die()       { log_error "$*"; exit 1; }

# --- Prerequisiti -------------------------------------------------------------
need_cmd() {
  command -v "$1" >/dev/null 2>&1 || die "comando '$1' non trovato. $2"
}

# Rileva il comando compose disponibile (plugin v2 preferito).
compose_cmd() {
  if docker compose version >/dev/null 2>&1; then
    echo "docker compose"
  elif command -v docker-compose >/dev/null 2>&1; then
    echo "docker-compose"
  else
    die "Docker Compose non trovato. Installa il plugin: sudo apt install docker-compose-v2"
  fi
}

# --- VPN ----------------------------------------------------------------------
# Legge un valore da .env, se presente. L'ambiente ha la precedenza (come
# load_env_file); poi si cerca nello stack, nella repository e nella cwd.
env_default() {
  local key="$1" fallback="$2"
  local v="${!key:-}"
  [[ -n "$v" ]] && { printf '%s' "$v"; return; }
  local file
  for file in "${STACK_DIR:-}/.env" "${REPO_DIR:-}/.env" ".env"; do
    [[ -n "$file" && -f "$file" ]] || continue
    v="$(grep -E "^${key}=" "$file" 2>/dev/null | tail -n1 | cut -d= -f2- || true)"
    [[ -n "$v" ]] && { printf '%s' "$v"; return; }
  done
  printf '%s' "$fallback"
}

# True se lo stack deve girare con Gluetun. Il default e' "sì": la VPN e'
# consigliata, ma facoltativa. Con "no" gli script usano docker-compose.novpn.yml,
# qBittorrent ha rete propria e i controlli VPN saltano con un avviso.
vpn_enabled() {
  case "$(env_default VPN_ENABLED true | tr '[:upper:]' '[:lower:]')" in
    0|no|false|off) return 1 ;;
    *)              return 0 ;;
  esac
}

# File compose da usare, separati da spazio: con la VPN solo docker-compose.yml,
# senza la VPN anche docker-compose.novpn.yml.
compose_files() {
  if vpn_enabled; then
    printf 'docker-compose.yml'
  else
    printf 'docker-compose.yml docker-compose.novpn.yml'
  fi
}

# Costruisce l'array COMPOSE_ARGS con i -f corrispondenti a compose_files.
compose_file_args() {
  local f
  COMPOSE_ARGS=()
  for f in $(compose_files); do
    COMPOSE_ARGS+=(-f "$f")
  done
}

# Valore per COMPOSE_FILE nel .env (lista separata da ":", come su Linux).
compose_file_env() {
  compose_files | tr ' ' ':'
}

# Verifica la versione minima di Compose per i tag !reset / !override (solo
# modalita' senza VPN). Imposta COMPOSE_WARN se la versione non si ricava.
require_compose_novpn() {
  local versione
  versione="$(compose_cmd version --short 2>/dev/null | sed 's/^v//')" || versione=""
  if [[ -z "$versione" ]]; then
    log_warn "versione di Docker Compose non rilevata."
    log_dim  "La modalita' senza VPN richiede Docker Compose v2.24.4 o successivo (!reset)."
    return 0
  fi
  if ! printf '%s\n' "$versione" | awk -F. '
      { major=$1+0; minor=$2+0; patch=$3+0
        ok = (major > 2) || (major == 2 && minor > 24) || (major == 2 && minor == 24 && patch >= 4)
        exit(ok ? 0 : 1) }'; then
    log_error "Docker Compose $versione troppo vecchio per la modalita' senza VPN."
    log_hint "Serve v2.24.4 o successivo (i file usano i tag !reset e !override)."
    log_hint "Aggiorna: sudo apt install docker-compose-v2 (oppure il plugin ufficiale Docker)."
    return 1
  fi
  return 0
}

# --- Individuazione dello stack ----------------------------------------------
# Determina DOVE si trova lo stack da gestire. Caso tipico: gli script vengono
# lanciati dalla copia nel repository (~/Hackflix) mentre lo stack vero e'
# installato in /srv/media-stack: senza questo controllo si cercherebbe il .env
# nel posto sbagliato.
#
#   resolve_stack_dir <preferito> [altri candidati...]
# Stampa su stdout la directory scelta.
resolve_stack_dir() {
  local preferito="${1:-}"; shift || true
  local d
  # 1. il percorso preferito, se contiene davvero un .env (stack in uso)
  if [[ -n "$preferito" && -f "$preferito/.env" ]]; then
    printf '%s' "$preferito"; return 0
  fi
  # 2. un altro candidato con docker-compose.yml e .env
  for d in "$@"; do
    [[ -n "$d" ]] || continue
    if [[ -f "$d/docker-compose.yml" && -f "$d/.env" ]]; then
      [[ "$d" == "$preferito" ]] || log_hint "stack individuato in $d (non nella cartella dello script)"
      printf '%s' "$d"; return 0
    fi
  done
  # 3. nessun candidato valido: torna il preferito, gli script daranno un errore chiaro
  printf '%s' "${preferito:-$PWD}"
}

# --- Docker -------------------------------------------------------------------
# True se il demone Docker è raggiungibile (socket e permessi a posto).
docker_ok() { docker info >/dev/null 2>&1; }

# Verifica l'accesso a Docker e spiega come sistemarlo. Ritorna 1 se manca.
require_docker() {
  command -v docker >/dev/null 2>&1 || {
    log_error "comando 'docker' non trovato. Installa Docker: sudo apt install docker.io"
    return 1
  }
  if docker_ok; then
    return 0
  fi
  log_error "non riesco a parlare con Docker: permesso negato sul socket."
  log_hint "Il tuo utente deve appartenere al gruppo 'docker'. Nella shell corrente:"
  log_hint "  newgrp docker"
  log_hint "In modo permanente (poi esci e rientra nella sessione):"
  log_hint "  sudo usermod -aG docker \"\$USER\""
  log_hint "In alternativa esegui lo script con sudo:  sudo $0"
  log_hint "Verifica con:  docker info"
  return 1
}

# --- Privilegi ----------------------------------------------------------------
# Esegue un comando privilegiato.
# Prova PRIMA senza sudo: dopo la prima installazione la directory di deploy
# appartiene all'utente, quindi aggiornare lo stack non richiede root. Usa sudo
# solo se il tentativo diretto fallisce (es. creare /srv o cambiare proprietario).
as_root() {
  if [[ "${EUID:-$(id -u)}" -eq 0 ]]; then
    "$@"
    return $?
  fi
  if "$@" 2>/dev/null; then
    return 0
  fi
  sudo "$@"
}

# --- Ambiente -----------------------------------------------------------------
# Carica .env senza eseguirlo come script (evita injection e problemi di quoting).
load_env_file() {
  local file="${1:-.env}"
  [[ -f "$file" ]] || return 0
  while IFS= read -r line || [[ -n "$line" ]]; do
    [[ "$line" =~ ^[[:space:]]*# ]] && continue
    [[ "$line" =~ ^[[:space:]]*$ ]] && continue
    local key="${line%%=*}"
    local val="${line#*=}"
    key="$(printf '%s' "$key" | tr -d '[:space:]')"
    [[ "$key" =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]] || continue
    # rimuove eventuali apici di delimitazione
    val="${val%\"}"; val="${val#\"}"
    val="${val%\'}"; val="${val#\'}"
    # non sovrascrive variabili già presenti nell'ambiente
    if [[ -z "${!key:-}" ]]; then
      export "$key=$val"
    fi
  done < "$file"
}

# Individua l'IP LAN principale dell'host.
detect_host_ip() {
  local ip=""
  ip="$(ip -4 route get 1.1.1.1 2>/dev/null | awk '{for(i=1;i<=NF;i++) if($i=="src"){print $(i+1); exit}}')" || true
  if [[ -z "$ip" ]]; then
    ip="$(hostname -I 2>/dev/null | awk '{print $1}')" || true
  fi
  printf '%s' "${ip:-127.0.0.1}"
}

# Verifica se una porta TCP è già in ascolto sull'host.
port_in_use() {
  local port="$1"
  if command -v ss >/dev/null 2>&1; then
    ss -Hltn "sport = :$port" 2>/dev/null | grep -q . && return 0
  elif command -v netstat >/dev/null 2>&1; then
    netstat -Hltn 2>/dev/null | awk '{print $4}' | grep -qE "[:.]$port$" && return 0
  fi
  return 1
}

# Attende che un URL HTTP risponda (qualunque codice < 500 accettato).
wait_for_http() {
  local url="$1" timeout="${2:-120}" waited=0
  while (( waited < timeout )); do
    if curl -fsS -o /dev/null -m 5 "$url" 2>/dev/null; then
      return 0
    fi
    sleep 3; waited=$((waited + 3))
    printf '.'
  done
  printf '\n'
  return 1
}
