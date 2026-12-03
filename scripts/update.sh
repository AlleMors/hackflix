#!/usr/bin/env bash
# =============================================================================
#  Hackflix - aggiornamento sicuro dello stack
#
#  Scarica le nuove immagini, riavvia i container e ripulisce le immagini
#  vecchie. Prima di aggiornare puoi creare un backup con scripts/backup.sh.
#
#     ./scripts/update.sh                 # chiede conferma
#     ./scripts/update.sh --yes           # non interattivo (per cron)
#     ./scripts/update.sh --no-prune      # non rimuovere le immagini vecchie
#     ./scripts/update.sh --rollback      # torna all'immagine precedente
# =============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" &>/dev/null && pwd)"
# shellcheck source=lib/common.sh
source "$SCRIPT_DIR/lib/common.sh"
# Lo stack puo' essere in un'altra directory rispetto alla copia degli script
# (tipicamente /srv/media-stack): individua quella che contiene il .env reale.
STACK_DIR="$(resolve_stack_dir "$(cd -- "$SCRIPT_DIR/.." &>/dev/null && pwd)" \
  "$PWD" "/srv/media-stack" "$HOME/media-stack")"

cd "$STACK_DIR"
load_env_file "$STACK_DIR/.env"
COMPOSE="$(compose_cmd)"
compose_file_args

ASSUME_YES=0; DO_PRUNE=1; ROLLBACK=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    -y|--yes)   ASSUME_YES=1; shift ;;
    --no-prune) DO_PRUNE=0; shift ;;
    --rollback) ROLLBACK=1; shift ;;
    -h|--help)  sed -n '2,17p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *)          die "opzione sconosciuta: $1" ;;
  esac
done

if (( ROLLBACK )); then
  log_step "Rollback all'immagine precedente"
  # Le immagini precedenti restano nel cache locale con lo stesso tag.
  docker image ls --format '{{.Repository}}:{{.Tag}} {{.ID}} {{.CreatedSince}}' \
    | grep -E 'gluetun|radarr|sonarr|prowlarr|jellyfin|jellyseerr|qbittorrent' || true
  log_warn "Compose non conserva un riferimento automatico alla versione precedente."
  log_info "Per eseguire il rollback: fissa i tag nel file .env (es. LSIO_TAG=version-2.0.5),"
  log_info "poi esegui:  $COMPOSE pull && $COMPOSE up -d"
  exit 0
fi

log_step "Aggiornamento di Hackflix"
log_dim "suggerimento: crea prima un backup con ./scripts/backup.sh"

if (( ! ASSUME_YES )); then
  read -r -p "    Procedere con l'aggiornamento? [s/N] " ans
  [[ "$ans" =~ ^[sSyY]$ ]] || { log_info "annullato"; exit 0; }
fi

log_step "Download delle nuove immagini"
$COMPOSE "${COMPOSE_ARGS[@]}" pull

log_step "Riavvio dei container aggiornati"
$COMPOSE "${COMPOSE_ARGS[@]}" up -d --remove-orphans

if (( DO_PRUNE )); then
  log_step "Pulizia delle immagini non più utilizzate"
  docker image prune -f | tail -n 2
fi

log_step "Stato finale"
$COMPOSE "${COMPOSE_ARGS[@]}" ps

log_ok "Aggiornamento completato. Verifica con: ./scripts/healthcheck.sh"
