#!/usr/bin/env bash
# =============================================================================
#  Hackflix - avvio automatico al boot come servizio systemd
#
#  I container hanno già "restart: unless-stopped" e Docker parte al boot, quindi
#  tornano su da soli. Questo servizio aggiunge quello che manca:
#
#    * ORDINE: parte solo dopo che il RAID/disco dei media è montato
#      (RequiresMountsFor). Senza, se il mount fallisce Docker creerebbe una
#      cartella vuota sull'SSD e la libreria "sparirebbe".
#    * "docker compose up -d" all'avvio, che rispetta depends_on/healthcheck
#      (Gluetun sano prima di qBittorrent).
#    * gestione dell'intero stack: systemctl start|stop|status mediastack
#
#  Uso:
#     sudo ./scripts/install-service.sh              # installa e abilita
#     sudo ./scripts/install-service.sh --uninstall   # rimuove
#     ./scripts/install-service.sh --print            # mostra l'unit senza installarla
#     ./scripts/install-service.sh --status
# =============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" &>/dev/null && pwd)"
# shellcheck source=lib/common.sh
source "$SCRIPT_DIR/lib/common.sh"

STACK_DIR="$(resolve_stack_dir "$(cd -- "$SCRIPT_DIR/.." &>/dev/null && pwd)" \
  "$PWD" "/srv/media-stack" "$HOME/media-stack")"

UNIT_NAME="mediastack"
UNIT_DIR="/etc/systemd/system"
AZIONE="install"
DRY_RUN=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --uninstall|--remove) AZIONE="uninstall"; shift ;;
    --print)              AZIONE="print"; shift ;;
    --status)             AZIONE="status"; shift ;;
    --unit-dir)           UNIT_DIR="${2:?}"; shift 2 ;;
    --name)               UNIT_NAME="${2:?}"; shift 2 ;;
    --dry-run)            DRY_RUN=1; shift ;;
    -h|--help)            sed -n '2,22p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *)                    die "opzione sconosciuta: $1" ;;
  esac
done

UNIT_PATH="$UNIT_DIR/$UNIT_NAME.service"

# --- stato --------------------------------------------------------------------
if [[ "$AZIONE" == "status" ]]; then
  log_step "Stato del servizio $UNIT_NAME"
  if [[ -f "$UNIT_PATH" ]]; then
    log_ok "file presente: $UNIT_PATH"
    systemctl is-enabled "$UNIT_NAME" 2>/dev/null | sed 's/^/    abilitato: /' || true
    systemctl is-active "$UNIT_NAME" 2>/dev/null | sed 's/^/    attivo: /' || true
  else
    log_warn "nessun servizio installato in $UNIT_PATH"
    log_dim  "I container si avviano comunque grazie a 'restart: unless-stopped'."
  fi
  if docker_ok; then
    log_step "Container dello stack"
    docker ps --filter "label=com.docker.compose.project=mediastack" \
      --format '    {{.Names}}: {{.Status}}' 2>/dev/null || true
  fi
  exit 0
fi

# --- raccolta informazioni ----------------------------------------------------
need_cmd docker "Installa Docker prima di creare il servizio."
DOCKER_BIN="$(command -v docker)"

load_env_file "$STACK_DIR/.env"

# I percorsi nel .env possono essere relativi ("./media"): systemd richiede
# percorsi assoluti, quindi li normalizziamo rispetto alla directory dello stack.
assolutizza() {
  case "$1" in
    /*) printf '%s' "$1" ;;
    ./*) printf '%s' "$STACK_DIR/${1#./}" ;;
    *)  printf '%s' "$STACK_DIR/$1" ;;
  esac
}
MEDIA_DIR="$(assolutizza "${MEDIA_ROOT:-media}")"
DOWNLOADS_DIR="$(assolutizza "${DOWNLOADS_ROOT:-downloads}")"

# Dipendenze di mount: solo per percorsi FUORI dalla directory dello stack
# (tipicamente il RAID). systemd le traduce nell'unità di mount corrispondente.
MOUNT_PATHS=()
for d in "$MEDIA_DIR" "$DOWNLOADS_DIR"; do
  [[ "$d" == "$STACK_DIR"/* ]] && continue
  MOUNT_PATHS+=("$d")
done
MOUNT_LINE=""
if (( ${#MOUNT_PATHS[@]} > 0 )); then
  MOUNT_LINE="RequiresMountsFor=$(printf '%s ' "${MOUNT_PATHS[@]}" | sed 's/ $//')"
fi

# --- contenuto dell'unit ------------------------------------------------------
genera_unit() {
  cat <<EOF
# Generato da scripts/install-service.sh - non modificare a mano:
# rigeneralo con lo script se cambi percorsi o nome del progetto.
[Unit]
Description=Hackflix - stack media self-hosted (Docker Compose)
Documentation=file://$STACK_DIR/README.md
Requires=docker.service
After=docker.service network-online.target
Wants=network-online.target
$MOUNT_LINE

[Service]
Type=oneshot
RemainAfterExit=yes
WorkingDirectory=$STACK_DIR
# "up -d" rispetta depends_on e gli healthcheck (Gluetun sano prima di qBittorrent)
ExecStart=$DOCKER_BIN compose up -d --remove-orphans
# ferma i container senza rimuoverli: "systemctl start" li riporta su subito
ExecStop=$DOCKER_BIN compose stop
TimeoutStartSec=600
Restart=on-failure
RestartSec=15s

[Install]
WantedBy=multi-user.target
EOF
}

if [[ "$AZIONE" == "print" ]]; then
  genera_unit
  exit 0
fi

# --- azioni -------------------------------------------------------------------
if [[ "$AZIONE" == "uninstall" ]]; then
  log_step "Rimozione del servizio $UNIT_NAME"
  if (( DRY_RUN )); then
    printf '    %s[dry-run]%s systemctl disable --now %s && rm %s\n' "$C_DIM" "$C_RESET" "$UNIT_NAME" "$UNIT_PATH"
    exit 0
  fi
  as_root systemctl disable --now "$UNIT_NAME" 2>/dev/null || true
  as_root rm -f "$UNIT_PATH"
  as_root systemctl daemon-reload
  log_ok "servizio rimosso (i container restano e si riavviano con Docker)"
  exit 0
fi

log_step "Installazione del servizio $UNIT_NAME"
log_info "stack        : $STACK_DIR"
log_info "docker       : $DOCKER_BIN"
log_info "unità        : $UNIT_PATH"
if [[ -n "$MOUNT_LINE" ]]; then
  log_info "dipendenze   : ${MOUNT_LINE#RequiresMountsFor=} (attende che siano montati)"
else
  log_dim "media e download sono dentro la directory dello stack: nessuna dipendenza di mount"
fi

if (( DRY_RUN )); then
  genera_unit | sed 's/^/    /'
  exit 0
fi

# scrittura atomica: se il contenuto è identico non tocca nulla
TMP_UNIT="$(mktemp)"
genera_unit > "$TMP_UNIT"
if [[ -f "$UNIT_PATH" ]] && cmp -s "$TMP_UNIT" "$UNIT_PATH"; then
  log_dim "unità già aggiornata"
  rm -f "$TMP_UNIT"
else
  as_root install -m 644 "$TMP_UNIT" "$UNIT_PATH"
  rm -f "$TMP_UNIT"
  as_root systemctl daemon-reload
  log_ok "unità installata"
fi

as_root systemctl enable "$UNIT_NAME" >/dev/null 2>&1 || die "systemctl enable non riuscito"
log_ok "avvio automatico abilitato"

# Se lo stack è già attivo, non lo riavviamo: il servizio parte al prossimo boot.
if docker_ok && docker ps --filter "label=com.docker.compose.project=mediastack" -q 2>/dev/null | grep -q .; then
  log_dim "lo stack è già in esecuzione: il servizio è pronto per il prossimo avvio"
else
  log_info "avvio dello stack tramite il servizio ..."
  as_root systemctl start "$UNIT_NAME" || log_warn "avvio non riuscito: controlla con journalctl -u $UNIT_NAME"
fi

echo
log_step "Fatto"
cat <<EOF

  Comandi utili:

    systemctl status $UNIT_NAME        # stato dell'intero stack
    systemctl restart $UNIT_NAME       # riavvia tutto
    systemctl stop $UNIT_NAME          # ferma tutto (i dati restano)
    journalctl -u $UNIT_NAME -n 50     # log dell'avvio automatico

  I container hanno anche 'restart: unless-stopped': se un servizio va in crash
  Docker lo riavvia da solo anche senza questo servizio.

  Verifica al prossimo riavvio:  sudo reboot
  e poi:                         python3 scripts/status.py

EOF
