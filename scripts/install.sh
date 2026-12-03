#!/usr/bin/env bash
# =============================================================================
#  Hackflix - installazione / preparazione dell'host
#
#  Crea la struttura di directory, copia i file dello stack nel percorso di
#  deploy, imposta i permessi corretti e verifica i prerequisiti.
#
#  Esempi:
#     sudo ./scripts/install.sh                          # deploy in /srv/media-stack
#     sudo ./scripts/install.sh --target /volume1/docker/mediastack --puid 1026 --pgid 100
#     ./scripts/install.sh --dry-run                     # mostrami cosa faresti
#
#  Lo script e' IDEMPOTENTE: rilanciarlo non sovrascrive mai .env ne' i dati.
# =============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" &>/dev/null && pwd)"
REPO_DIR="$(cd -- "$SCRIPT_DIR/.." &>/dev/null && pwd)"
# shellcheck source=lib/common.sh
source "$SCRIPT_DIR/lib/common.sh"

TARGET="/srv/media-stack"
PUID_ARG=""; PGID_ARG=""; TZ_ARG=""
MEDIA_ARG=""; DOWNLOADS_ARG=""
DRY_RUN=0; FORCE=0; DO_CHOWN=1; DO_COPY=1
LAN_SUBNET_ARG=""
VPN_ARG=""

usage() {
  sed -n '2,16p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
  cat <<'EOF'

Opzioni:
  --target DIR     Directory di deploy                (default: /srv/media-stack)
  --puid N         UID proprietario dei file          (default: id -u)
  --pgid N         GID proprietario dei file          (default: id -g)
  --tz TZ          Fuso orario                        (default: Europe/Rome)
  --lan-subnet CIDR Sottorete della LAN               (default: rilevata)
  --media-root DIR  Dove salvare i media (es. /mnt/raid/media)
  --downloads-root DIR  Dove scaricare (DEVE stare sullo stesso filesystem)
  --no-chown       Non eseguire chown sui dati
  --no-copy        Non copiare i file (prepara solo le directory)
  --vpn            Usa la VPN Gluetun (default: VPN_ENABLED dal .env)
  --no-vpn         Stack senza VPN: qBittorrent ha rete propria
  --dry-run        Mostra le operazioni senza eseguirle
  -f, --force      Continua anche se una porta risulta occupata
  -h, --help       Questo messaggio
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --target)      TARGET="${2:?}"; shift 2 ;;
    --puid)        PUID_ARG="${2:?}"; shift 2 ;;
    --pgid)        PGID_ARG="${2:?}"; shift 2 ;;
    --tz)          TZ_ARG="${2:?}"; shift 2 ;;
    --lan-subnet)  LAN_SUBNET_ARG="${2:?}"; shift 2 ;;
    --media-root)  MEDIA_ARG="${2:?}"; shift 2 ;;
    --downloads-root) DOWNLOADS_ARG="${2:?}"; shift 2 ;;
    --no-chown)    DO_CHOWN=0; shift ;;
    --no-copy)     DO_COPY=0; shift ;;
    --vpn)         VPN_ARG="yes"; shift ;;
    --no-vpn)      VPN_ARG="no"; shift ;;
    --dry-run)     DRY_RUN=1; shift ;;
    -f|--force)    FORCE=1; shift ;;
    -h|--help)     usage; exit 0 ;;
    *)             die "opzione sconosciuta: $1 (usa --help)" ;;
  esac
done

# La scelta VPN esplicita ha la precedenza sul valore gia' presente nel .env:
# senza questo export, "vpn_enabled" leggerebbe il vecchio VPN_ENABLED e
# ignorerebbe --no-vpn (o --vpn).
if [[ -n "$VPN_ARG" ]]; then
  if [[ "$VPN_ARG" == "yes" ]]; then
    export VPN_ENABLED=true
  else
    export VPN_ENABLED=false
  fi
fi

# --- Esecutore rispettoso del dry-run ----------------------------------------
run() {
  if (( DRY_RUN )); then
    printf '    %s[dry-run]%s %s\n' "$C_DIM" "$C_RESET" "$*"
  else
    "$@"
  fi
}

# Legge un valore da .env del repo, se presente.
# env_default e vpn_enabled arrivano da scripts/lib/common.sh: per rileggere il
# .env aggiornato usano "${STACK_DIR:-}/.env", quindi _reload_env aggiorna solo
# le variabili gia' esportate (os.environ resta intatto).
_reload_env() {
  local line key val
  [[ -f "$ENV_FILE" ]] || return 0
  while IFS= read -r line || [[ -n "$line" ]]; do
    [[ "$line" =~ ^[[:space:]]*# ]] && continue
    [[ "$line" =~ ^[[:space:]]*$ ]] && continue
    key="${line%%=*}"; val="${line#*=}"
    key="$(printf '%s' "$key" | tr -d '[:space:]')"
    [[ "$key" =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]] || continue
    [[ -n "${!key:-}" ]] || continue
    val="${val%\"}"; val="${val#\"}"
    val="${val%\'}"; val="${val#\'}"
    export "$key=$val"
  done < "$ENV_FILE"
}

# =============================================================================
#  1. PREREQUISITI
# =============================================================================
log_step "Verifica dei prerequisiti"

if [[ "$(uname -s)" != "Linux" ]]; then
  die "questo stack e' pensato per Linux (rilevato: $(uname -s))."
fi
log_ok "sistema operativo: $(. /etc/os-release 2>/dev/null && echo "${PRETTY_NAME:-Linux}" || echo Linux)"

need_cmd docker "Installa Docker: sudo apt update && sudo apt install docker.io"
log_ok "docker: $(docker --version 2>/dev/null | head -n1)"

COMPOSE="$(compose_cmd)"
log_ok "compose: $($COMPOSE version --short 2>/dev/null | head -n1 || echo ok)"

if command -v python3 >/dev/null 2>&1; then
  log_ok "python3: $(python3 -V 2>&1)"
else
  log_warn "python3 non trovato: lo script di wiring automatico (scripts/bootstrap.py) non potra' essere usato."
  log_dim  "         Installa con: sudo apt install python3"
fi

if ! vpn_enabled; then
  log_dim "/dev/net/tun non necessario (VPN_ENABLED=false)"
elif [[ -e /dev/net/tun ]]; then
  log_ok "/dev/net/tun presente (necessario per la VPN)"
else
  log_warn "/dev/net/tun assente: la VPN non potra' partire."
  log_dim  "         Abilita il modulo: sudo modprobe tun"
fi

if ! docker info >/dev/null 2>&1; then
  log_warn "il demone Docker non risponde (permessi?). Aggiungi il tuo utente al gruppo docker:"
  log_dim  "         sudo usermod -aG docker ${SUDO_USER:-$USER} && newgrp docker"
fi

# =============================================================================
#  2. PARAMETRI
# =============================================================================
# IMPORTANTE: se lo script gira con "sudo", id -u restituisce 0 (root). I file
# della libreria finirebbero di proprieta' di root, con Jellyfin/Radarr
# costretti a girare come root. Usiamo quindi SUDO_UID/SUDO_GID, cioe' l'utente
# che ha invocato sudo.
CALLER_UID="${SUDO_UID:-$(id -u)}"
CALLER_GID="${SUDO_GID:-$(id -g)}"
CALLER_USER="${SUDO_USER:-$(id -un)}"

PUID="${PUID_ARG:-$(env_default PUID "$CALLER_UID")}"
PGID="${PGID_ARG:-$(env_default PGID "$CALLER_GID")}"
TZ_VAL="${TZ_ARG:-$(env_default TZ "Europe/Rome")}"
HOST_IP_VAL="$(detect_host_ip)"
LAN_SUBNET_VAL="${LAN_SUBNET_ARG:-$(env_default LAN_SUBNET "")}"

# Percorsi di media e download: priorità al flag, poi al .env, poi al default.
MEDIA_ROOT_VAL="${MEDIA_ARG:-$(env_default MEDIA_ROOT "$TARGET/media")}"
DOWNLOADS_ROOT_VAL="${DOWNLOADS_ARG:-$(env_default DOWNLOADS_ROOT "$TARGET/downloads")}"

if [[ -z "$LAN_SUBNET_VAL" ]]; then
  # /24 della rete a cui appartiene l'IP rilevato
  LAN_SUBNET_VAL="$(printf '%s' "$HOST_IP_VAL" | awk -F. 'NF==4{print $1"."$2"."$3".0/24"}')"
  [[ -n "$LAN_SUBNET_VAL" ]] || LAN_SUBNET_VAL="192.168.1.0/24"
fi

log_step "Parametri di installazione"
log_info "directory di deploy : $TARGET"
log_info "PUID:PGID           : $PUID:$PGID"
log_info "fuso orario         : $TZ_VAL"
log_info "IP LAN rilevato     : $HOST_IP_VAL"
log_info "sottorete LAN       : $LAN_SUBNET_VAL"
log_info "media               : $MEDIA_ROOT_VAL"
log_info "download            : $DOWNLOADS_ROOT_VAL"

# media e download devono stare sullo STESSO filesystem, altrimenti Radarr
# copia i file invece di creare hardlink (tempo e spazio doppi).
if [[ -d "$MEDIA_ROOT_VAL" && -d "$DOWNLOADS_ROOT_VAL" ]]; then
  DEV_MEDIA="$(stat -c '%d' "$MEDIA_ROOT_VAL" 2>/dev/null || echo '?')"
  DEV_DL="$(stat -c '%d' "$DOWNLOADS_ROOT_VAL" 2>/dev/null || echo '?')"
  if [[ "$DEV_MEDIA" != "$DEV_DL" ]]; then
    log_warn "media e download sono su filesystem DIVERSI (device $DEV_MEDIA vs $DEV_DL):"
    log_hint "Radarr/Sonarr copieranno i file invece di creare hardlink."
    log_hint "Metti entrambi sullo stesso disco/RAID (es. /mnt/raid/media e /mnt/raid/downloads)."
  else
    log_ok "media e download sullo stesso filesystem: hardlink possibili"
  fi
fi

# PUID/PGID a 0 significano container che girano come root: i file scaricati
# saranno di root e in caso di problemi di permessi diventa tutto piu' difficile.
if [[ "$PUID" == "0" || "$PGID" == "0" ]]; then
  log_warn "PUID/PGID sono 0: i container girerebbero come root (sconsigliato)."
  log_hint "Utente corretto: $CALLER_USER ($CALLER_UID:$CALLER_GID)"
  log_hint "Correggi con: sudo ./scripts/install.sh --puid $CALLER_UID --pgid $CALLER_GID"
fi

# =============================================================================
#  3. STRUTTURA DI DIRECTORY
# =============================================================================
log_step "Creazione della struttura di directory"

DIRS=(
  "data/jellyfin" "data/jellyseerr" "data/radarr" "data/sonarr"
  "data/prowlarr" "data/qbittorrent" "data/gluetun" "data/flaresolverr"
  "media/movies" "media/tv"
  "downloads/complete" "downloads/incomplete" "downloads/torrents"
  "backup"
)

if [[ ! -d "$TARGET" ]]; then
  run as_root mkdir -p "$TARGET"
fi
for d in "${DIRS[@]}"; do
  run as_root mkdir -p "$TARGET/$d"
done

# Se media/download puntano altrove (tipicamente un RAID), prepara anche quelle.
EXTRA_DIRS=()
if [[ "$(readlink -f "$MEDIA_ROOT_VAL")" != "$(readlink -f "$TARGET/media")" ]]; then
  EXTRA_DIRS+=("$MEDIA_ROOT_VAL/movies" "$MEDIA_ROOT_VAL/tv")
fi
if [[ "$(readlink -f "$DOWNLOADS_ROOT_VAL")" != "$(readlink -f "$TARGET/downloads")" ]]; then
  EXTRA_DIRS+=("$DOWNLOADS_ROOT_VAL/complete" "$DOWNLOADS_ROOT_VAL/incomplete" "$DOWNLOADS_ROOT_VAL/torrents")
fi
if (( ${#EXTRA_DIRS[@]} > 0 )); then
  log_dim "percorsi personalizzati: preparo ${#EXTRA_DIRS[@]} directory"
  for d in "${EXTRA_DIRS[@]}"; do
    run as_root mkdir -p "$d"
  done
fi
run as_root chmod 755 "$TARGET"
# Le directory dati non devono essere leggibili da tutti.
run as_root chmod 750 "$TARGET/data" "$TARGET/backup" 2>/dev/null || true
log_ok "${#DIRS[@]} directory pronte"

# =============================================================================
#  4. COPIA DEI FILE
# =============================================================================
if (( DO_COPY )); then
  log_step "Copia dei file dello stack"
  if [[ "$(readlink -f "$TARGET")" == "$(readlink -f "$REPO_DIR")" ]]; then
    log_dim "sorgente e destinazione coincidono: nessuna copia necessaria"
  else
    # Questi file fanno parte dell'infrastruttura e vanno TENUTI AGGIORNATI
    # (il compose cambia quando cambiano le immagini o le variabili).
    # Il .env NON e' in questo elenco: quello non viene mai toccato.
    # Le personalizzazioni dell'utente vanno in docker-compose.override.yml,
    # che non viene mai sovrascritto.
    for f in docker-compose.yml docker-compose.hw-transcode.yml README.md Makefile .env.example .gitignore; do
      [[ -f "$REPO_DIR/$f" ]] || continue
      if [[ -f "$TARGET/$f" ]] && ! cmp -s "$REPO_DIR/$f" "$TARGET/$f"; then
        run as_root cp -p "$TARGET/$f" "$TARGET/$f.bak"
        log_dim "aggiornato $f (versione precedente in $f.bak)"
      fi
      run as_root cp "$REPO_DIR/$f" "$TARGET/$f"
    done
    for d in scripts docs tests; do
      [[ -d "$REPO_DIR/$d" ]] || continue
      run as_root mkdir -p "$TARGET/$d"
      if command -v rsync >/dev/null 2>&1; then
        run as_root rsync -a --exclude '.git' "$REPO_DIR/$d/" "$TARGET/$d/"
      else
        run as_root cp -R "$REPO_DIR/$d/." "$TARGET/$d/"
      fi
    done
    run as_root chmod +x "$TARGET"/scripts/*.sh 2>/dev/null || true
    log_ok "file copiati in $TARGET"
  fi
fi

# =============================================================================
#  5. FILE .env
# =============================================================================
log_step "Configurazione del file .env"
ENV_FILE="$TARGET/.env"
if [[ -f "$ENV_FILE" ]]; then
  log_dim "$ENV_FILE esiste gia': i tuoi valori restano intatti"

  # Se PUID/PGID sono stati passati ESPLICITAMENTE, aggiornali anche nel .env
  # esistente: è il modo per correggere un .env creato con sudo (PUID=0).
  if [[ -n "$PUID_ARG" || -n "$PGID_ARG" || -n "$TZ_ARG" || -n "$MEDIA_ARG" || -n "$DOWNLOADS_ARG" || -n "$VPN_ARG" ]]; then
    if (( DRY_RUN )); then
      printf '    %s[dry-run]%s aggiornamento di %s\n' "$C_DIM" "$C_RESET" "$ENV_FILE"
    else
      SED_ARGS=(
        -e "s|^PUID=.*|PUID=$PUID|"
        -e "s|^PGID=.*|PGID=$PGID|"
        -e "s|^TZ=.*|TZ=$TZ_VAL|"
      )
      # i percorsi si aggiornano solo se indicati esplicitamente
      [[ -n "$MEDIA_ARG" ]] && SED_ARGS+=(-e "s|^MEDIA_ROOT=.*|MEDIA_ROOT=$MEDIA_ROOT_VAL|")
      [[ -n "$DOWNLOADS_ARG" ]] && SED_ARGS+=(-e "s|^DOWNLOADS_ROOT=.*|DOWNLOADS_ROOT=$DOWNLOADS_ROOT_VAL|")
      if [[ -n "$VPN_ARG" ]]; then
        if vpn_enabled; then
          SED_ARGS+=(-e "s|^VPN_ENABLED=.*|VPN_ENABLED=true|")
        else
          SED_ARGS+=(-e "s|^VPN_ENABLED=.*|VPN_ENABLED=false|")
        fi
        # COMPOSE_FILE: con la VPN basta il compose base, senza serve l'override.
        # Se la riga non esisteva (o e' commentata), la si aggiunge in fondo.
        if grep -qE '^COMPOSE_FILE=' "$ENV_FILE" 2>/dev/null; then
          SED_ARGS+=(-e "s|^COMPOSE_FILE=.*|COMPOSE_FILE=$(compose_file_env)|")
        fi
      fi
      as_root sed -i "${SED_ARGS[@]}" "$ENV_FILE"
      # se la variabile non esisteva, la aggiunge
      for coppia in "MEDIA_ROOT:$MEDIA_ARG:$MEDIA_ROOT_VAL" "DOWNLOADS_ROOT:$DOWNLOADS_ARG:$DOWNLOADS_ROOT_VAL"; do
        chiave="${coppia%%:*}"; resto="${coppia#*:}"; flag="${resto%%:*}"; valore="${resto#*:}"
        [[ -n "$flag" ]] || continue
        grep -qE "^${chiave}=" "$ENV_FILE" || as_root sh -c "printf '%s=%s\n' '$chiave' '$valore' >> '$ENV_FILE'"
      done
      if [[ -n "$VPN_ARG" ]] && ! grep -qE '^COMPOSE_FILE=' "$ENV_FILE" 2>/dev/null; then
        as_root sh -c "printf 'COMPOSE_FILE=%s\n' '$(compose_file_env)' >> '$ENV_FILE'"
      fi
      log_ok "variabili aggiornate nel .env"
    fi
  fi

  # Avviso se il .env esistente contiene PUID/PGID a 0 (creato con sudo).
  ENV_PUID="$(grep -E '^PUID=' "$ENV_FILE" 2>/dev/null | tail -n1 | cut -d= -f2- | tr -d '[:space:]')"
  ENV_PGID="$(grep -E '^PGID=' "$ENV_FILE" 2>/dev/null | tail -n1 | cut -d= -f2- | tr -d '[:space:]')"
  if [[ "${ENV_PUID:-x}" == "0" || "${ENV_PGID:-x}" == "0" ]]; then
    log_warn "il file .env contiene PUID=$ENV_PUID e PGID=$ENV_PGID (root): sconsigliato."
    log_hint "Correggi con:  sudo ./scripts/install.sh --puid $CALLER_UID --pgid $CALLER_GID"
    log_hint "(l'utente corretto per questa macchina e' $CALLER_USER: $CALLER_UID:$CALLER_GID)"
  fi
else
  if (( DRY_RUN )); then
    printf '    %s[dry-run]%s creazione di %s\n' "$C_DIM" "$C_RESET" "$ENV_FILE"
  else
    as_root cp "$REPO_DIR/.env.example" "$ENV_FILE"
    # Applica i valori rilevati
    as_root sed -i \
      -e "s|^PUID=.*|PUID=$PUID|" \
      -e "s|^PGID=.*|PGID=$PGID|" \
      -e "s|^TZ=.*|TZ=$TZ_VAL|" \
      -e "s|^HOST_IP=.*|HOST_IP=$HOST_IP_VAL|" \
      -e "s|^LAN_SUBNET=.*|LAN_SUBNET=$LAN_SUBNET_VAL|" \
      "$ENV_FILE"
    # Percorsi assoluti: sempre, così i volumi non dipendono dalla cwd
    as_root sed -i \
      -e "s|^DATA_ROOT=.*|DATA_ROOT=$TARGET/data|" \
      -e "s|^MEDIA_ROOT=.*|MEDIA_ROOT=$MEDIA_ROOT_VAL|" \
      -e "s|^DOWNLOADS_ROOT=.*|DOWNLOADS_ROOT=$DOWNLOADS_ROOT_VAL|" \
      "$ENV_FILE"
    as_root chmod 600 "$ENV_FILE"
    log_ok ".env creato (PUID=$PUID PGID=$PGID TZ=$TZ_VAL LAN_SUBNET=$LAN_SUBNET_VAL)"
  fi
fi

# =============================================================================
#  6. PERMESSI
# =============================================================================
if (( DO_CHOWN )); then
  log_step "Impostazione dei permessi ($PUID:$PGID)"
  # Tutto lo stack appartiene all'utente che lo gestisce: cosi' puo' modificare
  # il .env con nano, creare backup e lanciare gli script senza sudo.
  run as_root chown -R "$PUID:$PGID" "$TARGET" 2>/dev/null || \
    log_warn "chown non riuscito su alcuni percorsi (normale se NFS/SMB non supporta chown)"
  for d in "${EXTRA_DIRS[@]:-}"; do
    [[ -n "$d" ]] || continue
    run as_root chown -R "$PUID:$PGID" "${d%/*}" 2>/dev/null || \
      log_warn "chown non riuscito su ${d%/*}"
  done
  run as_root chmod 600 "$TARGET/.env" 2>/dev/null || true
  log_ok "permessi applicati: $TARGET appartiene a $PUID:$PGID"
else
  log_warn "chown saltato su richiesta (--no-chown)"
fi

# =============================================================================
#  7. VERIFICA PORTE
# =============================================================================
log_step "Verifica delle porte"
PORTS_TO_CHECK=(
  "$(env_default QBIT_WEBUI_PORT 8080):qBittorrent"
  "$(env_default PROWLARR_PORT 9696):Prowlarr"
  "$(env_default RADARR_PORT 7878):Radarr"
  "$(env_default SONARR_PORT 8989):Sonarr"
  "$(env_default JELLYFIN_PORT 8096):Jellyfin"
  "$(env_default JELLYSEERR_PORT 5055):Jellyseerr"
)
PORT_CONFLICT=0
for entry in "${PORTS_TO_CHECK[@]}"; do
  port="${entry%%:*}"; name="${entry##*:}"
  if port_in_use "$port"; then
    # Se la porta è pubblicata da un container dello stack, è normale.
    if docker_ok && docker ps --format '{{.Names}}' 2>/dev/null | grep -qix "$(printf '%s' "$name" | tr '[:upper:]' '[:lower:]')"; then
      log_dim "porta $port in uso dal container dello stack ($name): normale"
    else
      log_warn "porta $port gia' in uso ($name)"
      PORT_CONFLICT=1
    fi
  else
    log_ok "porta $port libera ($name)"
  fi
done
if (( PORT_CONFLICT )) && (( ! FORCE )); then
  log_warn "alcune porte sono occupate: modifica i valori *_PORT nel file .env"
  log_dim  "         (usa --force per ignorare questo avviso)"
fi

# =============================================================================
#  8. RIEPILOGO
# =============================================================================
HOST_FOR_URL="${HOST_IP_VAL}"
log_step "Installazione completata"
cat <<EOF

  Dove sono i file? La directory di deploy e' alla radice del filesystem,
  NON nella tua home:

      $TARGET        (per vederla:  ls -la $TARGET)

  Prossimi passi:

    1) Personalizza la configurazione (soprattutto la VPN):
         ${C_BOLD}nano $ENV_FILE${C_RESET}

    2) Avvia lo stack:
         cd $TARGET && $COMPOSE up -d

    3) Configura automaticamente i servizi (wiring delle API):
         cd $TARGET && python3 scripts/bootstrap.py

    4) Apri l'interfaccia di richieste:
         ${C_CYAN}http://${HOST_FOR_URL}:$(env_default JELLYSEERR_PORT 5055)${C_RESET}

  Interfacce web:
    Jellyseerr  http://${HOST_FOR_URL}:$(env_default JELLYSEERR_PORT 5055)
    Jellyfin    http://${HOST_FOR_URL}:$(env_default JELLYFIN_PORT 8096)
    Radarr      http://${HOST_FOR_URL}:$(env_default RADARR_PORT 7878)
    Sonarr      http://${HOST_FOR_URL}:$(env_default SONARR_PORT 8989)
    Prowlarr    http://${HOST_FOR_URL}:$(env_default PROWLARR_PORT 9696)
    qBittorrent http://${HOST_FOR_URL}:$(env_default QBIT_WEBUI_PORT 8080)

  Media salvati in : $MEDIA_ROOT_VAL
  Download in      : $DOWNLOADS_ROOT_VAL

  Guida completa: $TARGET/README.md

EOF

# Se l'aggiornamento ha toccato dei file, ricorda che le personalizzazioni
# vanno in un file di override (che questo script non tocca mai).
if compgen -G "$TARGET/*.bak" >/dev/null 2>&1; then
  log_warn "alcuni file sono stati aggiornati (vedi *.bak in $TARGET)."
  log_hint "Per personalizzare lo stack senza essere sovrascritto, usa:"
  log_hint "  $TARGET/docker-compose.override.yml"
  log_hint "Compose lo applica automaticamente insieme a docker-compose.yml."
  echo
fi

# Suggerimento sul gruppo docker: senza, ogni comando docker richiede sudo.
if [[ -n "${SUDO_USER:-}" ]] && ! id -nG "$SUDO_USER" 2>/dev/null | tr ' ' '\n' | grep -qx docker; then
  log_warn "l'utente $SUDO_USER non fa parte del gruppo 'docker': ogni comando richiedera' sudo."
  log_hint "Abilita l'accesso senza sudo con:"
  log_hint "  sudo usermod -aG docker $SUDO_USER && newgrp docker"
  log_hint "(poi esci e rientra nella sessione)"
  echo
fi
