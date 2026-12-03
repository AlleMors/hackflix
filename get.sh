#!/usr/bin/env bash
# =============================================================================
#  Hackflix - installazione in un comando
#
#  Scarica la repository (git se disponibile, altrimenti ZIP), esegue
#  scripts/install.sh, avvia lo stack e configura automaticamente i servizi.
#  La VPN e' consigliata ma facoltativa: chiede se vuoi usarla.
#
#  Uso tipico (controlla prima lo script, poi eseguilo):
#     curl -fsSL https://raw.githubusercontent.com/AlleMors/hackflix/main/get.sh -o get.sh
#     less get.sh
#     sudo bash get.sh
#
#  Oppure, se hai gia' clonato la repository:
#     sudo ./get.sh
#
#  Esempi:
#     sudo bash get.sh                          # chiede VPN, poi installa e avvia
#     sudo bash get.sh --no-vpn                 # installa senza VPN
#     sudo bash get.sh --vpn                    # installa con VPN (khiede le chiavi)
#     sudo bash get.sh --target /mnt/mediastack # deploy in un'altra directory
#     bash get.sh --dry-run                     # mostra i passi senza eseguirli
#
#  Non installa Docker: se manca, stampa il comando da eseguire e si ferma.
#  Tutti i flag di scripts/install.sh sono accettati e passati in avanti.
# =============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" &>/dev/null && pwd)"
# shellcheck source=scripts/lib/common.sh
if [[ -f "$SCRIPT_DIR/scripts/lib/common.sh" ]]; then
  source "$SCRIPT_DIR/scripts/lib/common.sh"
else
  # get.sh eseguito da solo (non nella repository): usa un .env locale se c'e'.
  C_RESET=''; C_BOLD=''; C_DIM=''; C_RED=''; C_GREEN=''; C_YELLOW=''; C_BLUE=''; C_CYAN=''
  log_step() { printf '\n==> %s\n' "$*"; }
  log_info() { printf '    %s\n' "$*"; }
  log_dim()  { printf '    %s\n' "$*"; }
  log_hint() { printf '    %s\n' "$*" >&2; }
  log_ok()   { printf '    ✔ %s\n' "$*"; }
  log_warn() { printf '    ! %s\n' "$*" >&2; }
  log_error(){ printf '    ✘ %s\n' "$*" >&2; }
  die()      { log_error "$*"; exit 1; }
  env()      { grep -E "^$1=" "${2:-.env}" 2>/dev/null | tail -n1 | cut -d= -f2- || printf '%s' "${3:-}"; }
  env_bool() { [[ "$(env "$1" "${2:-.env}" "${3:-}")" =~ ^(1|true|yes|on|si|sì)$ ]] && return 0 || return 1; }
  vpn_enabled() { env_bool VPN_ENABLED .env true; }
  compose_cmd() {
    if docker compose version >/dev/null 2>&1; then echo "docker compose"
    elif command -v docker-compose >/dev/null 2>&1; then echo "docker-compose"
    else die "Docker Compose non trovato. Installa: sudo apt install docker-compose-v2"; fi
  }
  compose_files() { vpn_enabled && printf 'docker-compose.yml' || printf 'docker-compose.yml:docker-compose.novpn.yml'; }
fi

REPO_URL="https://github.com/AlleMors/hackflix"
ZIP_URL="https://codeload.github.com/AlleMors/hackflix/zip/refs/heads/main"

DRY_RUN=0
SCELTA_VPN=""
# Argomenti da passare a install.sh (tutti tranne i flag gestiti qui).
INSTALL_ARGS=()

while [[ $# -gt 0 ]]; do
  case "$1" in
    --vpn)      SCELTA_VPN="yes"; shift ;;
    --no-vpn)   SCELTA_VPN="no"; shift ;;
    --dry-run)  DRY_RUN=1; INSTALL_ARGS+=(--dry-run); shift ;;
    -h|--help)  sed -n '2,26p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 0 ;;
    --)         shift; INSTALL_ARGS+=("$@"); break ;;
    --target|--puid|--pgid|--tz|--lan-subnet|--media-root|--downloads-root)
                [[ -n "${2:-}" ]] || die "opzione $1 senza valore (usa --help)"
                INSTALL_ARGS+=("$1" "$2"); shift 2 ;;
    --no-chown|--no-copy|--force|-f) INSTALL_ARGS+=("$1"); shift ;;
    *)          die "opzione sconosciuta: $1 (usa --help)" ;;
  esac
done

# --- Esecutore rispettoso del dry-run ----------------------------------------
run() {
  if (( DRY_RUN )); then
    printf '    [dry-run] %s\n' "$*"
  else
    "$@"
  fi
}

log_step "Hackflix - installazione in un comando"

# --- 1. Docker ----------------------------------------------------------------
if ! command -v docker >/dev/null 2>&1; then
  die "comando 'docker' non trovato. Non installo Docker da solo: fallo tu e rilancia.
      Ubuntu/Debian:  sudo apt update && sudo apt install docker.io docker-compose-v2
      Oppure segui https://docs.docker.com/engine/install/ "
fi
log_ok "docker: $(docker --version 2>/dev/null | head -n1)"

COMPOSE="$(compose_cmd)"
log_ok "compose: $($COMPOSE version --short 2>/dev/null | head -n1 || echo ok)"

# --- 2. Scelta della VPN ------------------------------------------------------
if [[ "$SCELTA_VPN" == "no" ]]; then
  VPN_FLAG="--no-vpn"
  log_warn "modalita' senza VPN: il tuo IP pubblico sara' visibile ai peer del torrent."
else
  VPN_FLAG="--vpn"
  # In dry-run si chiede solo se c'e' un terminale: altrimenti il comando
  # automatico resterebbe fermo in attesa di una risposta.
  if [[ "$SCELTA_VPN" != "yes" ]] && { (( ! DRY_RUN )) || [[ -t 0 ]]; }; then
    printf '\n    Vuoi usare la VPN? [S/n] '
    read -r ans
    case "${ans:-s}" in
      n|N|no|NO) VPN_FLAG="--no-vpn" ;;
    esac
  fi
  if [[ "$VPN_FLAG" == "--no-vpn" ]]; then
    log_warn "modalita' senza VPN: il tuo IP pubblico sara' visibile ai peer del torrent."
  else
    log_info "modalita' con VPN (Gluetun + WireGuard)"
  fi
fi

# La scelta VPN serve anche a install.sh (che scrive VPN_ENABLED nel .env).
INSTALL_ARGS+=("$VPN_FLAG")

# --- 3. Download della repository --------------------------------------------
log_step "Preparazione della repository"

# Se get.sh e' gia' dentro una copia completa della repo, usala cosi' com'e'.
if [[ -f "$SCRIPT_DIR/scripts/install.sh" && -f "$SCRIPT_DIR/docker-compose.yml" ]]; then
  REPO_DIR="$SCRIPT_DIR"
  log_ok "repository gia' presente: $REPO_DIR"
else
  TMP_DIR="$(mktemp -d)"
  trap 'rm -rf "$TMP_DIR"' EXIT
  if command -v git >/dev/null 2>&1; then
    log_info "scarico con git ..."
    run git clone --depth 1 "$REPO_URL" "$TMP_DIR/hackflix"
    REPO_DIR="$TMP_DIR/hackflix"
  else
    command -v curl >/dev/null 2>&1 || die "serve 'curl' oppure 'git' per scaricare la repository."
    [[ -n "$(command -v unzip || true)" ]] || die "serve 'unzip' per estrarre lo ZIP (oppure installa git)."
    log_info "git non trovato: scarico lo ZIP ..."
    run curl -fsSL "$ZIP_URL" -o "$TMP_DIR/hackflix.zip"
    run unzip -q "$TMP_DIR/hackflix.zip" -d "$TMP_DIR"
    REPO_DIR="$TMP_DIR/hackflix-main"
  fi
  log_ok "repository scaricata"
fi

# In dry-run il clone e' solo stampato: la repo non esiste ancora e i controlli
# sui file verrebbero meno. Lo si dice esplicitamente invece di fallire.
if (( DRY_RUN )) && [[ ! -f "$REPO_DIR/scripts/install.sh" ]]; then
  log_warn "dry-run: repository non scaricata davvero, i passi successivi sono simulati."
  REPO_DIR_MANCANTE=1
else
  REPO_DIR_MANCANTE=0
  [[ -f "$REPO_DIR/scripts/install.sh" ]] || die "scripts/install.sh non trovato in $REPO_DIR"
fi

# --- 4. Installazione ---------------------------------------------------------
log_step "Installazione (scripts/install.sh)"
if (( REPO_DIR_MANCANTE )); then
  run bash "$REPO_DIR/scripts/install.sh" "${INSTALL_ARGS[@]}"
elif (( DRY_RUN )); then
  run bash "$REPO_DIR/scripts/install.sh" "${INSTALL_ARGS[@]}"
else
  [[ "${EUID:-$(id -u)}" -eq 0 ]] || die "serve 'sudo' per creare la directory di deploy: sudo bash get.sh"
  bash "$REPO_DIR/scripts/install.sh" "${INSTALL_ARGS[@]}" || die "installazione non riuscita."
fi

# La directory di deploy e' scritta nel .env; se non la conosciamo, la ricava
# install.sh. Qui la leggiamo con lo stesso criterio di resolve_stack_dir.
TARGET=""
for (( i=0; i < ${#INSTALL_ARGS[@]}; i++ )); do
  if [[ "${INSTALL_ARGS[$i]}" == "--target" ]]; then
    TARGET="${INSTALL_ARGS[$((i+1))]}"
  fi
done
TARGET="${TARGET:-/srv/media-stack}"

# --- 5. Avvio dello stack -----------------------------------------------------
log_step "Avvio dello stack"
if [[ "$VPN_FLAG" == "--no-vpn" ]]; then
  # install.sh ha gia' scritto VPN_ENABLED e COMPOSE_FILE nel .env.
  COMPOSE_ARGS=(-f docker-compose.yml -f docker-compose.novpn.yml)
else
  COMPOSE_ARGS=(-f docker-compose.yml)
fi
run bash -c "cd $(printf '%q' "$TARGET") && $COMPOSE $(printf '%q ' "${COMPOSE_ARGS[@]}")up -d" \
  || die "avvio non riuscito. Controlla: cd $TARGET && $COMPOSE logs --tail=50"

# --- 6. Wiring automatico ------------------------------------------------------
log_step "Configurazione automatica dei servizi"
if command -v python3 >/dev/null 2>&1; then
  run bash -c "cd $(printf '%q' "$TARGET") && python3 scripts/bootstrap.py" \
    || die "bootstrap non riuscito: rilancia a mano con
      cd $TARGET && python3 scripts/bootstrap.py"
else
  log_warn "python3 non trovato: salto il wiring automatico."
  log_hint "Segui la checklist manuale: $TARGET/docs/03-configurazione-servizi.md"
fi

log_step "Installazione completata"
PORTA_UI="5055"
if [[ -f "$TARGET/.env" ]]; then
  PORTA_UI="$(grep -E '^JELLYSEERR_PORT=' "$TARGET/.env" 2>/dev/null | tail -n1 | cut -d= -f2- || echo 5055)"
fi
cat <<EOF

  Apri l'interfaccia di richieste:

      http://IP_DEL_SERVER:${PORTA_UI}

  Poi controlla lo stato completo con:

      cd $TARGET && python3 scripts/status.py

EOF
