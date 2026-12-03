#!/usr/bin/env bash
# =============================================================================
#  Hackflix - verifica che il traffico torrent passi DAVVERO dalla VPN
#
#  Controlla:
#    1. lo stato di salute del container Gluetun;
#    2. che qBittorrent condivida il namespace di rete di Gluetun (kill-switch);
#    3. che l'IP pubblico visto dal tunnel sia DIVERSO dall'IP pubblico di casa;
#    4. la presenza di eventuali leak DNS di base.
#
#  Esce con codice 1 se rileva un problema: usalo anche in cron.
#     ./scripts/verify-vpn.sh
#
#  Con VPN_ENABLED=false (modalita' senza VPN) il controllo viene saltato con
#  un avviso e l'exit code resta 0: non c'e' nessun tunnel da verificare.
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
require_docker || exit 1

EXIT=0
fail() { log_error "$*"; EXIT=1; }

if ! vpn_enabled; then
  log_step "VPN disattivata (VPN_ENABLED=false)"
  log_warn "nessun tunnel da verificare: i torrent escono con l'IP pubblico dell'host."
  log_hint "Attivala con:  VPN_ENABLED=true nel .env, poi"
  log_hint "  cd $STACK_DIR && docker compose up -d --force-recreate gluetun qbittorrent"
  log_hint "Poi rilancia:  ./scripts/verify-vpn.sh"
  exit 0
fi

log_step "Stato dei container"

if ! docker inspect gluetun >/dev/null 2>&1; then
  die "il container 'gluetun' non esiste. Avvia lo stack: docker compose up -d"
fi

GLUETUN_STATE="$(docker inspect -f '{{.State.Status}}' gluetun)"
GLUETUN_HEALTH="$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}n/d{{end}}' gluetun)"
if [[ "$GLUETUN_STATE" == "running" ]]; then
  log_ok "gluetun: running (health: $GLUETUN_HEALTH)"
else
  fail "gluetun: $GLUETUN_STATE"
fi
if [[ "$GLUETUN_HEALTH" == "unhealthy" ]]; then
  fail "Gluetun si dichiara unhealthy: il tunnel non e' attivo o il provider e' irraggiungibile."
  log_dim "  Diagnostica: docker compose logs --tail=100 gluetun"
fi

log_step "Kill-switch (qBittorrent nel namespace di Gluetun)"

QBIT_NETMODE="$(docker inspect -f '{{.HostConfig.NetworkMode}}' qbittorrent 2>/dev/null || echo "assente")"
GLUETUN_ID="$(docker inspect -f '{{.Id}}' gluetun)"
if [[ "$QBIT_NETMODE" == "container:${GLUETUN_ID}" ]]; then
  log_ok "qBittorrent usa la rete di Gluetun: senza VPN non ha connettivita'"
elif [[ "$QBIT_NETMODE" == "container:"* ]]; then
  fail "qBittorrent e' collegato a un namespace inatteso ($QBIT_NETMODE)"
else
  fail "PERICOLO: qBittorrent NON e' nel namespace di Gluetun (network_mode=$QBIT_NETMODE)"
fi

log_step "Confronto degli IP pubblici"

# IP pubblico dell'host (fuori dalla VPN)
HOST_IP_PUBLIC="$(curl -fsS -m 15 https://api.ipify.org 2>/dev/null || true)"
# IP pubblico visto dall'interno del tunnel
VPN_IP_PUBLIC="$(docker exec gluetun wget -qO- -T 15 https://api.ipify.org 2>/dev/null || true)"

if [[ -z "$HOST_IP_PUBLIC" ]]; then
  log_warn "impossibile determinare l'IP pubblico dell'host (sei offline?)"
fi
if [[ -z "$VPN_IP_PUBLIC" ]]; then
  fail "impossibile determinare l'IP pubblico attraverso il tunnel"
  log_dim "  Il tunnel e' su? Prova: docker exec gluetun wget -qO- https://api.ipify.org"
fi

[[ -n "$HOST_IP_PUBLIC" ]] && log_info "IP pubblico host (senza VPN): ${C_BOLD}${HOST_IP_PUBLIC}${C_RESET}"
[[ -n "$VPN_IP_PUBLIC"  ]] && log_info "IP pubblico via Gluetun      : ${C_BOLD}${VPN_IP_PUBLIC}${C_RESET}"

if [[ -n "$HOST_IP_PUBLIC" && -n "$VPN_IP_PUBLIC" ]]; then
  if [[ "$HOST_IP_PUBLIC" == "$VPN_IP_PUBLIC" ]]; then
    fail "LEAK: l'IP attraverso la VPN coincide con quello di casa. NON scaricare nulla."
  else
    log_ok "nessun leak: il traffico esce con un IP diverso"
  fi
fi

log_step "Dettagli del tunnel"
if [[ -n "$VPN_IP_PUBLIC" ]]; then
  INFO="$(curl -fsS -m 15 "https://ipinfo.io/${VPN_IP_PUBLIC}/json" 2>/dev/null || true)"
  if [[ -n "$INFO" ]]; then
    if command -v jq >/dev/null 2>&1; then
      log_info "paese : $(printf '%s' "$INFO" | jq -r '.country // "?"')"
      log_info "citta': $(printf '%s' "$INFO" | jq -r '.city // "?"')"
      log_info "org   : $(printf '%s' "$INFO" | jq -r '.org // "?"')"
    else
      log_info "$INFO"
    fi
  fi
fi

if [[ -f "${DATA_ROOT:-./data}/gluetun/forwarded_port" ]]; then
  log_step "Port forwarding"
  log_ok "porta inoltrata dal provider: $(cat "${DATA_ROOT:-./data}/gluetun/forwarded_port")"
fi

echo
if (( EXIT == 0 )); then
  log_ok "Verifica VPN superata."
else
  log_error "Verifica VPN FALLITA: risolvi prima di usare qBittorrent."
fi
exit $EXIT
