#!/usr/bin/env bash
# =============================================================================
#  Hackflix - backup di configurazioni e database
#
#  Crea un archivio tar.gz con: .env, docker-compose.yml e le configurazioni
#  dei servizi (data/), escludendo cache e log. I media NON vengono inclusi.
#
#     ./scripts/backup.sh                    # ferma lo stack, salva, riavvia
#     ./scripts/backup.sh --no-stop          # non fermare i container (rischio db)
#     ./scripts/backup.sh --keep 14          # conserva gli ultimi 14 archivi
#     ./scripts/backup.sh --output /mnt/nas/backup
#
#  Nota: Radarr/Sonarr usano SQLite. Fermare i container prima della copia
#  garantisce un backup coerente: per questo è il comportamento predefinito.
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

KEEP=7
DO_STOP=1
OUTPUT_DIR="$STACK_DIR/backup"
COMPRESS="gzip"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --keep)     KEEP="${2:?}"; shift 2 ;;
    --output)   OUTPUT_DIR="${2:?}"; shift 2 ;;
    --no-stop)  DO_STOP=0; shift ;;
    --zstd)     COMPRESS="zstd"; shift ;;
    -h|--help)  sed -n '2,20p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *)          die "opzione sconosciuta: $1" ;;
  esac
done

COMPOSE="$(compose_cmd)"
compose_file_args
STAMP="$(date +%Y%m%d-%H%M%S)"
EXT="tar.gz"
[[ "$COMPRESS" == "zstd" ]] && EXT="tar.zst"
ARCHIVE="$OUTPUT_DIR/mediastack-$STAMP.$EXT"

mkdir -p "$OUTPUT_DIR"

log_step "Backup di Hackflix"
log_info "destinazione: $ARCHIVE"

# I file di esclusione sono generati al volo per restare leggibili e modificabili.
EXCLUDES=(
  --exclude='*/logs'
  --exclude='*/log'
  --exclude='*/Logs'
  --exclude='*/cache'
  --exclude='*/Cache'
  --exclude='*/.cache'
  --exclude='*/MediaCover'
  --exclude='*/transcodes'
  --exclude='*/transcode'
  --exclude='*/metadata/artwork'
  --exclude='*/data/logs'
  --exclude='*/Backups'
  --exclude='*/backup'
  --exclude='*.tmp'
)

if (( DO_STOP )); then
  log_step "Arresto temporaneo dello stack"
  if ! $COMPOSE stop; then
    log_warn "arresto non riuscito: proseguo con i container attivi"
    DO_STOP=0
  else
    log_ok "stack arrestato"
  fi
else
  log_warn "container lasciati attivi (--no-stop): i database potrebbero risultare incoerenti"
fi

restart_stack() {
  if (( DO_STOP )); then
    log_step "Riavvio dello stack"
    $COMPOSE start >/dev/null 2>&1 || $COMPOSE up -d >/dev/null 2>&1 || true
    log_ok "stack riavviato"
  fi
}
trap restart_stack EXIT

log_step "Creazione dell'archivio"
# Elenco esplicito: includo solo ciò che esiste davvero.
TO_ARCHIVE=()
[[ -f docker-compose.yml ]] && TO_ARCHIVE+=(docker-compose.yml)
[[ -f .env ]] && TO_ARCHIVE+=(.env)
[[ -d data ]] && TO_ARCHIVE+=(data)
(( ${#TO_ARCHIVE[@]} > 0 )) || die "non c'è nulla da archiviare in $STACK_DIR"

TAR_ARGS=("${EXCLUDES[@]}")
if [[ "$COMPRESS" == "zstd" ]] && command -v zstd >/dev/null 2>&1; then
  tar --use-compress-program="zstd -T0 -19" -cf "$ARCHIVE" "${TAR_ARGS[@]}" "${TO_ARCHIVE[@]}"
else
  tar "${TAR_ARGS[@]}" -czf "$ARCHIVE" "${TO_ARCHIVE[@]}"
fi
chmod 600 "$ARCHIVE"
log_ok "archivio creato: $(du -h "$ARCHIVE" | cut -f1)"

log_step "Verifica dell'integrità"
if tar -tf "$ARCHIVE" >/dev/null 2>&1; then
  N_FILES="$(tar -tf "$ARCHIVE" | wc -l)"
  log_ok "archivio leggibile ($N_FILES voci)"
else
  die "l'archivio creato non è leggibile: backup NON valido"
fi

log_step "Rotazione (mantengo gli ultimi $KEEP)"
mapfile -t OLD < <(ls -1t "$OUTPUT_DIR"/mediastack-*.tar.* 2>/dev/null | tail -n +$((KEEP + 1)) || true)
if (( ${#OLD[@]} > 0 )); then
  for f in "${OLD[@]}"; do
    rm -f "$f" && log_dim "rimosso $(basename "$f")"
  done
else
  log_dim "nessun archivio da rimuovere"
fi

log_ok "Backup completato."
