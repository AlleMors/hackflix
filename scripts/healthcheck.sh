#!/usr/bin/env bash
# =============================================================================
#  Hackflix - controllo di salute dello stack
#
#  Verifica: stato dei container, risposta HTTP delle interfacce web,
#  salute della VPN, spazio su disco e corretta configurazione degli hardlink.
#
#     ./scripts/healthcheck.sh          # tabella leggibile
#     ./scripts/healthcheck.sh --quiet  # solo exit code (per cron/monitoring)
#
#  Exit code: 0 = tutto ok, 1 = almeno un problema.
# =============================================================================
set -uo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" &>/dev/null && pwd)"
# shellcheck source=lib/common.sh
source "$SCRIPT_DIR/lib/common.sh"
# Lo stack puo' essere in un'altra directory rispetto alla copia degli script
# (tipicamente /srv/media-stack): individua quella che contiene il .env reale.
STACK_DIR="$(resolve_stack_dir "$(cd -- "$SCRIPT_DIR/.." &>/dev/null && pwd)" \
  "$PWD" "/srv/media-stack" "$HOME/media-stack")"

QUIET=0
[[ "${1:-}" == "--quiet" || "${1:-}" == "-q" ]] && QUIET=1
say() { (( QUIET )) || printf '%s\n' "$*"; }

cd "$STACK_DIR"
load_env_file "$STACK_DIR/.env"
require_docker || exit 1
COMPOSE="$(compose_cmd)"

HOST="${HOST_IP:-$(detect_host_ip)}"
EXIT=0
declare -a ROWS=()

check_http() {
  local name="$1" url="$2"
  local code
  code="$(curl -s -o /dev/null -w '%{http_code}' -m 8 "$url" 2>/dev/null || echo "000")"
  if [[ "$code" =~ ^[23] ]]; then
    ROWS+=("$(printf '%-14s %-6s %s' "$name" "OK" "$url")")
  else
    ROWS+=("$(printf '%-14s %-6s %s' "$name" "FAIL($code)" "$url")")
    EXIT=1
  fi
}

check_container() {
  local name="$1" cname="$2"
  local state health
  state="$(docker inspect -f '{{.State.Status}}' "$cname" 2>/dev/null || echo "assente")"
  health="$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}-{{end}}' "$cname" 2>/dev/null || echo "-")"
  if [[ "$state" == "running" && "$health" != "unhealthy" ]]; then
    ROWS+=("$(printf '%-14s %-6s %s' "$name" "OK" "state=$state health=$health")")
  else
    ROWS+=("$(printf '%-14s %-6s %s' "$name" "FAIL" "state=$state health=$health")")
    EXIT=1
  fi
}

say ""
say "${C_BOLD}== Container ==${C_RESET}"
for svc in $(if vpn_enabled; then echo gluetun; fi) qbittorrent prowlarr radarr sonarr jellyfin jellyseerr flaresolverr; do
  check_container "$svc" "$svc"
done
for r in "${ROWS[@]}"; do say "  $r"; done

say ""
say "${C_BOLD}== Interfacce web ==${C_RESET}"
ROWS=()
check_http "Jellyfin"    "http://localhost:${JELLYFIN_PORT:-8096}/health"
check_http "Jellyseerr"  "http://localhost:${JELLYSEERR_PORT:-5055}/api/v1/status"
check_http "Radarr"      "http://localhost:${RADARR_PORT:-7878}/ping"
check_http "Sonarr"      "http://localhost:${SONARR_PORT:-8989}/ping"
check_http "Prowlarr"    "http://localhost:${PROWLARR_PORT:-9696}/ping"
check_http "qBittorrent" "http://localhost:${QBIT_WEBUI_PORT:-8080}/api/v2/app/version"
for r in "${ROWS[@]}"; do say "  $r"; done

say ""
say "${C_BOLD}== VPN ==${C_RESET}"
if ! vpn_enabled; then
  say "  ${C_YELLOW}!${C_RESET} VPN disattivata (VPN_ENABLED=false): salto i controlli"
  say "    I torrent escono con l'IP pubblico dell'host. Attivala con:"
  say "    VPN_ENABLED=true nel .env, poi docker compose up -d --force-recreate gluetun qbittorrent"
else
  VPN_IP="$(docker exec gluetun wget -qO- -T 10 https://api.ipify.org 2>/dev/null || true)"
  HOST_PUB="$(curl -fsS -m 10 https://api.ipify.org 2>/dev/null || true)"
  if [[ -z "$VPN_IP" ]]; then
    say "  ${C_RED}✘${C_RESET} tunnel non funzionante (nessun IP pubblico)"
    EXIT=1
  elif [[ "$VPN_IP" == "$HOST_PUB" ]]; then
    say "  ${C_RED}✘${C_RESET} LEAK: IP identico a quello dell'host ($VPN_IP)"
    EXIT=1
  else
    say "  ${C_GREEN}✔${C_RESET} tunnel attivo, IP uscita: $VPN_IP (host: ${HOST_PUB:-?})"
  fi
fi

say ""
say "${C_BOLD}== Storage ==${C_RESET}"
# Hardlink: confrontare lo st_dev NON basta (con btrfs i subvolumi hanno lo stesso
# device, con mergerfs ancora peggio). Si fa una PROVA REALE: creare un file in
# downloads e tentare di linkarlo in media.
MEDIA_DIR="${MEDIA_ROOT:-./media}"
DL_DIR="${DOWNLOADS_ROOT:-./downloads}/complete"
PROVA_DL="$DL_DIR/.hackflix-hardlink-test"
PROVA_MEDIA="$MEDIA_DIR/.hackflix-hardlink-test"
if [[ -d "$DL_DIR" && -d "$MEDIA_DIR" ]]; then
  if touch "$PROVA_DL" 2>/dev/null && ln "$PROVA_DL" "$PROVA_MEDIA" 2>/dev/null; then
    say "  ${C_GREEN}✔${C_RESET} hardlink fra downloads e media: FUNZIONA (nessuno spazio duplicato)"
    rm -f "$PROVA_DL" "$PROVA_MEDIA"
  else
    say "  ${C_RED}✘${C_RESET} hardlink fra downloads e media NON possibile:"
    say "    Radarr/Sonarr copieranno i file (spazio doppio, import più lento)."
    say "    Cause tipiche: filesystem diversi, subvolumi btrfs distinti, NFS/SMB."
    rm -f "$PROVA_DL" "$PROVA_MEDIA" 2>/dev/null || true
  fi
else
  say "  ${C_YELLOW}!${C_RESET} non trovo $DL_DIR o $MEDIA_DIR"
fi

for p in "${MEDIA_ROOT:-./media}" "${DOWNLOADS_ROOT:-./downloads}"; do
  if [[ -d "$p" ]]; then
    usage="$(df -h --output=pcent "$p" 2>/dev/null | tail -n1 | tr -d ' %')"
    avail="$(df -h --output=avail "$p" 2>/dev/null | tail -n1 | tr -d ' ')"
    if [[ "${usage:-0}" -ge 95 ]]; then
      say "  ${C_RED}✘${C_RESET} $p: ${usage}% occupato (liberi $avail)"
      EXIT=1
    elif [[ "${usage:-0}" -ge 85 ]]; then
      say "  ${C_YELLOW}!${C_RESET} $p: ${usage}% occupato (liberi $avail)"
    else
      say "  ${C_GREEN}✔${C_RESET} $p: ${usage}% occupato (liberi $avail)"
    fi
  else
    say "  ${C_RED}✘${C_RESET} $p non esiste"
    EXIT=1
  fi
done

say ""
if (( EXIT == 0 )); then
  say "${C_GREEN}${C_BOLD}Tutto in salute.${C_RESET}"
else
  say "${C_RED}${C_BOLD}Rilevati problemi: controlla i FAIL qui sopra.${C_RESET}"
  say "${C_DIM}Suggerimento: $COMPOSE logs --tail=50 <servizio>${C_RESET}"
fi
say ""
exit $EXIT
