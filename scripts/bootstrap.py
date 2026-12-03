#!/usr/bin/env python3
# =============================================================================
#  Hackflix - bootstrap: configurazione automatica dello stack via API
#
#  Dopo "docker compose up -d", questo script collega i servizi tra loro
#  esattamente come si farebbe a mano dalle interfacce web:
#
#    1. qBittorrent  -> cartelle di download, credenziali WebUI
#    2. Radarr       -> root folder, download client qBittorrent, hardlink
#    3. Sonarr       -> root folder, download client qBittorrent, hardlink
#    4. Prowlarr     -> registra Radarr e Sonarr + proxy FlareSolverr
#    5. Jellyfin     -> procedura guidata, librerie Film/Serie TV, API key
#    6. Jellyseerr   -> media server Jellyfin, Radarr, Sonarr, profili
#
#  Uso:
#      python3 scripts/bootstrap.py                 # tutto
#      python3 scripts/bootstrap.py --only=prowlarr # un solo servizio
#      python3 scripts/bootstrap.py --list          # elenca le fasi
#      python3 scripts/bootstrap.py --dry-run       # non scrive nulla
#
#  Requisiti: Python 3.8+ (solo libreria standard), stack avviato.
# =============================================================================
from __future__ import annotations

import argparse
import base64
import copy
import hashlib
import http.cookiejar
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

# -----------------------------------------------------------------------------
#  Output colorato
# -----------------------------------------------------------------------------
_COLOR = sys.stdout.isatty() and not os.environ.get("NO_COLOR")

def _c(code: str, text: str) -> str:
    return f"\033[{code}m{text}\033[0m" if _COLOR else text

def step(msg: str) -> None:
    print(f"\n{_c('34;1', '==>')} {_c('1', msg)}", flush=True)

def info(msg: str) -> None:
    print(f"    {msg}", flush=True)

def dim(msg: str) -> None:
    print(_c("2", f"    {msg}"), flush=True)

def ok(msg: str) -> None:
    print(f"    {_c('32', '✔')} {msg}", flush=True)

def warn(msg: str) -> None:
    print(f"    {_c('33', '!')} {msg}", file=sys.stderr, flush=True)

def fail(msg: str) -> None:
    print(f"    {_c('31', '✘')} {msg}", file=sys.stderr, flush=True)

def die(msg: str, code: int = 1) -> "None":
    fail(msg)
    sys.exit(code)


DRY_RUN = False

# -----------------------------------------------------------------------------
#  Lettura del file .env
# -----------------------------------------------------------------------------
def load_env_file(path: Path) -> None:
    """Carica .env in os.environ senza eseguirlo (niente injection)."""
    if not path.is_file():
        return
    pattern = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$")
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        match = pattern.match(line)
        if not match:
            continue
        key, value = match.group(1), match.group(2).strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        os.environ.setdefault(key, value)


def env(key: str, default: str = "") -> str:
    return os.environ.get(key, default) or default


def env_int(key: str, default: int) -> int:
    try:
        return int(env(key, str(default)))
    except ValueError:
        return default


def env_bool(key: str, default: bool = False) -> bool:
    return env(key, str(default)).strip().lower() in ("1", "true", "yes", "on", "si", "sì")


# -----------------------------------------------------------------------------
#  HTTP minimale (solo libreria standard) con cookie jar
# -----------------------------------------------------------------------------
class ApiError(Exception):
    def __init__(self, method: str, url: str, status: int, body: str):
        self.status = status
        self.body = body
        super().__init__(f"{method} {url} -> HTTP {status}: {body[:500]}")

    def as_json(self):
        try:
            return json.loads(self.body)
        except Exception:
            return None


class Http:
    """Client HTTP con cookie jar, retry sulle errori di rete e supporto JSON."""

    def __init__(self, base_url: str, *, timeout: int = 30, headers: dict | None = None):
        self.base = base_url.rstrip("/")
        self.timeout = timeout
        self.headers = {"User-Agent": "hackflix-bootstrap/1.0", "Accept": "application/json"}
        if headers:
            self.headers.update(headers)
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self.jar),
            urllib.request.HTTPRedirectHandler(),
        )

    # -- primitive ------------------------------------------------------------
    def request(
        self,
        method: str,
        path: str,
        *,
        params: dict | None = None,
        json_body=None,
        form: dict | None = None,
        headers: dict | None = None,
        ok_statuses=(200, 201, 202, 204),
        retries: int = 0,
        raise_on_error: bool = True,
    ) -> tuple[int, bytes]:
        url = path if path.startswith("http") else f"{self.base}{path}"
        if params:
            url = f"{url}?{urllib.parse.urlencode(params, doseq=True)}"

        data = None
        hdrs = dict(self.headers)
        if json_body is not None:
            data = json.dumps(json_body).encode("utf-8")
            hdrs["Content-Type"] = "application/json"
        elif form is not None:
            data = urllib.parse.urlencode(form).encode("utf-8")
            hdrs["Content-Type"] = "application/x-www-form-urlencoded"
        if headers:
            hdrs.update(headers)
        # qBittorrent e altri servizi con CSRF attivo richiedono un Referer coerente.
        hdrs.setdefault("Referer", self.base + "/")

        if DRY_RUN and method.upper() != "GET":
            dim(f"[dry-run] {method.upper()} {url} -> saltato")
            return 200, b""

        attempt = 0
        while True:
            req = urllib.request.Request(url, data=data, headers=hdrs, method=method.upper())
            try:
                with self.opener.open(req, timeout=self.timeout) as resp:
                    body = resp.read()
                    if resp.status not in ok_statuses and raise_on_error:
                        raise ApiError(method, url, resp.status, body.decode("utf-8", "replace"))
                    return resp.status, body
            except urllib.error.HTTPError as exc:
                body = exc.read().decode("utf-8", "replace")
                if exc.code in ok_statuses or not raise_on_error:
                    return exc.code, body.encode("utf-8")
                raise ApiError(method, url, exc.code, body) from None
            except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
                attempt += 1
                if attempt > retries:
                    if raise_on_error:
                        raise ApiError(method, url, 0, f"errore di rete: {exc}") from None
                    return 0, str(exc).encode()
                time.sleep(min(2 * attempt, 10))

    # -- helper JSON ----------------------------------------------------------
    def json(self, method: str, path: str, **kwargs):
        status, body = self.request(method, path, **kwargs)
        if not body:
            return None
        try:
            return json.loads(body.decode("utf-8"))
        except json.JSONDecodeError:
            return body.decode("utf-8", "replace")

    def get(self, path: str, **kwargs):
        return self.json("GET", path, **kwargs)

    def post(self, path: str, **kwargs):
        return self.json("POST", path, **kwargs)

    def put(self, path: str, **kwargs):
        return self.json("PUT", path, **kwargs)

    def try_post(self, path: str, **kwargs) -> tuple[int, object]:
        """POST che non solleva eccezioni: usata per gli endpoint /test."""
        # 401/403 fanno parte degli esiti da ispezionare (login fallito, ban,
        # permessi): non devono diventare eccezioni.
        kwargs.setdefault("ok_statuses", (200, 201, 202, 204, 400, 401, 403, 404, 409, 500))
        status, body = self.request("POST", path, **kwargs)
        try:
            return status, json.loads(body.decode("utf-8")) if body else None
        except json.JSONDecodeError:
            return status, body.decode("utf-8", "replace")

    # -- attesa ---------------------------------------------------------------
    def wait_ready(self, path: str, timeout: int = 180, *, label: str = "") -> bool:
        """Attende che l'endpoint risponda con un codice HTTP (servizio vivo).

        Un 401/403/404 conta come "vivo": ci interessa solo sapere che il
        processo sta ascoltando. Status 0 = nessuna connessione.
        """
        deadline = time.time() + timeout
        shown = False
        while time.time() < deadline:
            status, _ = self.request(
                "GET", path, retries=0, raise_on_error=False,
                ok_statuses=tuple(range(100, 599)),
            )
            if status > 0:
                return True
            if not shown:
                dim(f"in attesa di {label or self.base}{path} ...")
                shown = True
            time.sleep(3)
        return False


# -----------------------------------------------------------------------------
#  Configurazione
# -----------------------------------------------------------------------------
class Config:
    def __init__(self, stack_dir: Path, args: argparse.Namespace):
        self.stack_dir = stack_dir
        self.data_root = self._resolve(env("DATA_ROOT", "./data"))
        self.media_root = self._resolve(env("MEDIA_ROOT", "./media"))
        self.downloads_root = self._resolve(env("DOWNLOADS_ROOT", "./downloads"))
        self.wait = args.wait

        self.movies_path = env("MEDIA_MOVIES_PATH", "/data/media/movies")
        self.tv_path = env("MEDIA_TV_PATH", "/data/media/tv")
        self.complete_path = env("DOWNLOAD_COMPLETE_PATH", "/data/downloads/complete")
        self.incomplete_path = env("DOWNLOAD_INCOMPLETE_PATH", "/data/downloads/incomplete")
        self.torrents_path = env("DOWNLOAD_TORRENTS_PATH", "/data/downloads/torrents")

        self.ports = {
            "jellyfin": env_int("JELLYFIN_PORT", 8096),
            "jellyseerr": env_int("JELLYSEERR_PORT", 5055),
            "radarr": env_int("RADARR_PORT", 7878),
            "sonarr": env_int("SONARR_PORT", 8989),
            "prowlarr": env_int("PROWLARR_PORT", 9696),
            "qbittorrent": env_int("QBIT_WEBUI_PORT", 8080),
        }

        self.host_ip = env("HOST_IP") or self._detect_host_ip()

        # Credenziali
        self.qbit_user = env("QBIT_USERNAME", "admin")
        self.qbit_password = env("QBIT_PASSWORD", "")
        self.jellyfin_user = env("JELLYFIN_ADMIN_USER", "admin")
        self.jellyfin_password = env("JELLYFIN_ADMIN_PASSWORD", "")
        self.jellyfin_server_name = env("JELLYFIN_SERVER_NAME", "Hackflix")
        self.jellyfin_language = env("JELLYFIN_UI_LANGUAGE", "it-IT")
        self.jellyfin_country = env("JELLYFIN_COUNTRY", "IT")
        self.jellyseerr_title = env("JELLYSEERR_APPLICATION_TITLE", "Hackflix")
        self.vpn_port_forwarding = env("VPN_PORT_FORWARDING", "off").lower() in ("on", "1", "true", "yes")
        self.vpn_enabled = env_bool("VPN_ENABLED", True)

        # URL interni alla rete Docker (usati per il wiring tra container)
        # Senza VPN qBittorrent non vive piu' nel namespace di Gluetun: si chiama
        # con il nome del servizio e le porte pubblicate stanno su qbittorrent.
        qbit_host = "gluetun" if self.vpn_enabled else "qbittorrent"
        self.internal = {
            "prowlarr": "http://prowlarr:9696",
            "radarr": "http://radarr:7878",
            "sonarr": "http://sonarr:8989",
            "jellyfin": "http://jellyfin:8096",
            "qbittorrent": "http://%s:%d" % (qbit_host, self.ports["qbittorrent"]),
            "flaresolverr": "http://flaresolverr:8191",
        }

    # -- utilità --------------------------------------------------------------
    def _resolve(self, value: str) -> Path:
        p = Path(value).expanduser()
        return p if p.is_absolute() else (self.stack_dir / p).resolve()

    @staticmethod
    def _detect_host_ip() -> str:
        try:
            out = subprocess.run(
                ["bash", "-c", "ip -4 route get 1.1.1.1 2>/dev/null | awk '{for(i=1;i<=NF;i++) if($i==\"src\"){print $(i+1); exit}}'"],
                capture_output=True, text=True, timeout=10,
            ).stdout.strip()
            if out:
                return out
        except Exception:
            pass
        return "127.0.0.1"

    def host_url(self, service: str) -> str:
        return f"http://127.0.0.1:{self.ports[service]}"

    def config_dir(self, service: str) -> Path:
        return self.data_root / service


# -----------------------------------------------------------------------------
#  Utilità comuni
# -----------------------------------------------------------------------------
def set_field(payload: dict, names, value) -> bool:
    """Imposta il valore di un campo dentro payload['fields'] cercandolo per nome."""
    if isinstance(names, str):
        names = (names,)
    for field in payload.get("fields", []):
        if field.get("name") in names:
            field["value"] = value
            return True
    return False


def resolve_stack_dir(explicit: str = "") -> Path:
    """Determina la directory dello stack da configurare.

    Gli script possono essere lanciati dalla copia nel repository mentre lo
    stack e' installato altrove (di norma /srv/media-stack): si sceglie la prima
    directory che contiene SIA docker-compose.yml SIA .env.
    """
    script_parent = Path(__file__).resolve().parent.parent
    if explicit:
        return Path(explicit).expanduser().resolve()

    candidati = [script_parent, Path.cwd(), Path("/srv/media-stack"), Path.home() / "media-stack"]
    visti = set()
    for cand in candidati:
        cand = Path(cand)
        if cand in visti:
            continue
        visti.add(cand)
        try:
            if (cand / "docker-compose.yml").is_file() and (cand / ".env").is_file():
                return cand.resolve()
        except OSError:
            continue
    return script_parent


def read_api_key(service_dir: Path, timeout: int = 180) -> str:
    """Estrae <ApiKey> da config.xml, attendendo che Radarr/Sonarr lo generino."""
    xml_path = service_dir / "config.xml"
    deadline = time.time() + timeout
    shown = False
    while time.time() < deadline:
        if xml_path.is_file():
            try:
                root = ET.parse(xml_path).getroot()
                key = (root.findtext("ApiKey") or "").strip()
                if key:
                    return key
            except ET.ParseError:
                pass
        if not shown:
            dim(f"in attesa di {xml_path} ...")
            shown = True
        time.sleep(2)
    raise RuntimeError(f"API key non trovata in {xml_path} (il servizio è partito?)")


def validation_errors(body) -> str:
    """Rende leggibili gli errori di validazione restituiti dalle API *arr."""
    if isinstance(body, list):
        msgs = []
        for item in body:
            if isinstance(item, dict):
                msgs.append(item.get("errorMessage") or item.get("message") or json.dumps(item))
            else:
                msgs.append(str(item))
        return "; ".join(msgs)
    if isinstance(body, dict):
        return body.get("message") or json.dumps(body)
    return str(body)


def api_keys_from_disk(cfg: "Config") -> dict:
    """Legge le API key di Radarr/Sonarr gia' presenti su disco.

    Permette di eseguire una singola fase (es. --only=prowlarr) senza dover
    riconfigurare tutto lo stack.
    """
    keys: dict[str, str] = {}
    for kind in ("radarr", "sonarr"):
        path = cfg.config_dir(kind) / "config.xml"
        if not path.is_file():
            continue
        try:
            key = (ET.parse(path).getroot().findtext("ApiKey") or "").strip()
        except ET.ParseError:
            continue
        if key:
            keys[kind] = key
    return keys


# -----------------------------------------------------------------------------
#  FASE 1 - qBittorrent
# -----------------------------------------------------------------------------
def qbit_login_ok(status: int, testo: str) -> bool:
    """Dice se la risposta di qBittorrent indica un login riuscito.

    Dal sorgente (src/webui/api/authcontroller.cpp):
      * successo -> setStatus(APIStatus::Ok)  => 200/204 SENZA corpo
        (le versioni vecchie rispondevano 200 con il testo "Ok.")
      * credenziali errate -> APIErrorType::Unauthorized => 401 + "Unauthorized"
      * IP bannato -> 403 con "banned" nel corpo
    """
    if status not in (200, 204):
        return False
    t = (testo or "").strip().lower()
    return t == "" or t.startswith("ok")


def find_qbit_temp_password(since: str = "") -> str:
    """Legge la password temporanea generata da qBittorrent.

    Con "since" (timestamp ISO o durata tipo "2m") considera SOLO i log
    successivi a quell'istante: senza, si rischia di rileggere la password
    temporanea di un avvio precedente, che ovviamente non funziona piu'.
    """
    for cmd in (["docker", "logs", "qbittorrent", *(["--since", since] if since else []), "--tail", "400"],
                ["docker", "compose", "logs", "--tail=400", "qbittorrent"]):
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        except Exception:
            continue
        blob = (proc.stdout or "") + (proc.stderr or "")
        match = re.search(r"temporary password[^:]*:\s*(\S+)", blob, re.IGNORECASE)
        if match:
            return match.group(1).strip()
    return ""


def step_qbittorrent(cfg: Config) -> str | None:
    """Configura qBittorrent. Ritorna la password utilizzata (o None se fallito)."""
    step("qBittorrent")
    api = Http(cfg.host_url("qbittorrent"))

    if not api.wait_ready("/api/v2/app/version", cfg.wait, label="qBittorrent"):
        fail("qBittorrent non raggiungibile. Controlla: docker compose logs qbittorrent")
        return None
    # Nota: /api/v2/app/version richiede l'autenticazione (403 senza login),
    # quindi la versione si legge DOPO il login, non prima.

    # Prova la password del .env e, se non funziona, quella temporanea dei log:
    # cosi' il comando e' auto-riparante anche se la WebUI e' ancora quella di
    # primo avvio.
    candidati: list[tuple[str, bool]] = []
    if cfg.qbit_password:
        candidati.append((cfg.qbit_password, False))
    temporanea = find_qbit_temp_password()
    if temporanea and temporanea != cfg.qbit_password:
        candidati.append((temporanea, True))

    if not candidati:
        fail("nessuna password disponibile per la WebUI di qBittorrent.")
        dim("Recuperala con: docker compose logs qbittorrent | grep -i 'temporary password'")
        dim("poi inseriscila in .env come QBIT_PASSWORD e rilancia con --only=qbittorrent")
        return None

    password, used_temp, risposta = "", False, ""
    for tentativo, era_temporanea in candidati:
        status, body = api.try_post("/api/v2/auth/login",
                                    form={"username": cfg.qbit_user, "password": tentativo})
        risposta = body.decode() if isinstance(body, bytes) else str(body or "")
        if qbit_login_ok(status, risposta):
            password, used_temp = tentativo, era_temporanea
            break
        api.jar.clear()   # sessione pulita per il tentativo successivo
    else:
        fail(f"login WebUI fallito con utente '{cfg.qbit_user}' ({len(candidati)} password provate).")
        if risposta.strip():
            dim(f"risposta del server: {risposta.strip()[:200]}")
        if "bann" in risposta.lower():
            dim("qBittorrent ha BANNATO questo IP dopo troppi tentativi falliti.")
            dim("Azzera il ban riavviando il container:")
            dim("  cd " + str(cfg.stack_dir) + " && docker compose restart qbittorrent")
        dim("Non ricordi la password della WebUI? Reimpostala (serve il .env):")
        dim("  python3 scripts/bootstrap.py --reset-qbit-password")
        return None
    ok("login WebUI riuscito" + (" (password temporanea letta dai log)" if used_temp else ""))
    versione = api.request("GET", "/api/v2/app/version", raise_on_error=False, ok_statuses=(200,))[1]
    if versione:
        ok(f"versione {versione.decode('utf-8', 'replace').strip()}")

    # --- preferenze ---------------------------------------------------------
    prefs = api.get("/api/v2/app/preferences") or {}
    wanted = {
        "save_path": cfg.complete_path,
        "temp_path_enabled": True,
        "temp_path": cfg.incomplete_path,
        "scan_dirs": {cfg.torrents_path: 1},   # 1 = cartella sorvegliata
        "preallocate_all": False,
    }
    if cfg.vpn_port_forwarding:
        # Permette al comando di port-forwarding di Gluetun di aggiornare la
        # porta in ascolto senza autenticarsi (solo da 127.0.0.1 del container).
        wanted["bypass_local_auth"] = True

    def uguale(chiave: str, atteso, ottenuto) -> bool:
        # i percorsi possono tornare con o senza "/" finale
        if isinstance(atteso, str) and isinstance(ottenuto, str) and "/" in atteso:
            return atteso.rstrip("/") == ottenuto.rstrip("/")
        return atteso == ottenuto

    to_apply = {}
    for key, value in wanted.items():
        if not uguale(key, value, prefs.get(key)):
            to_apply[key] = value

    if not to_apply:
        ok("preferenze già corrette")
    else:
        api.post("/api/v2/app/setPreferences", form={"json": json.dumps(to_apply)})
        check = api.get("/api/v2/app/preferences") or {}
        applied = [k for k, v in to_apply.items() if uguale(k, v, check.get(k))]
        ok(f"preferenze applicate: {', '.join(applied) if applied else 'nessuna'}")
        for key in to_apply:
            if key not in applied:
                warn(f"non applicata: {key}")

    info(f"cartella download : {cfg.complete_path}")
    info(f"cartella temporanea: {cfg.incomplete_path}")
    info(f"cartella .torrent : {cfg.torrents_path}")

    # --- cambio password ----------------------------------------------------
    if used_temp and cfg.qbit_password:
        api.post("/api/v2/app/setPreferences", form={"json": json.dumps({
            "web_ui_username": cfg.qbit_user,
            "web_ui_password": cfg.qbit_password,
        })})
        probe = Http(cfg.host_url("qbittorrent"))
        status, body = probe.try_post("/api/v2/auth/login",
                                      form={"username": cfg.qbit_user, "password": cfg.qbit_password})
        text = body.decode() if isinstance(body, bytes) else str(body)
        if status == 200 and "Ok" in text:
            ok("password della WebUI aggiornata con il valore di QBIT_PASSWORD")
            password = cfg.qbit_password
        else:
            fail("il cambio password non ha avuto effetto: mantengo la password temporanea")
            dim(f"password attuale: {password}")
    elif used_temp:
        warn("QBIT_PASSWORD non impostata in .env: la password resta quella temporanea")
        dim(f"password attuale: {password}")

    return password


def abilita_legacy_auth(system_xml: Path) -> tuple[Path, bool]:
    """Attiva <EnableLegacyAuthorization> in system.xml.

    Jellyfin 10.12+ la imposta a false: i client che usano il vecchio header
    (Jellyseerr 2.7.3, molte app) non riescono piu' ad autenticarsi. Va fatto a
    server FERMO, altrimenti Jellyfin riscrive il file con i valori in memoria.

    Ritorna (percorso del backup, True se il file e' stato modificato).
    """
    originale = system_xml.read_text(encoding="utf-8", errors="replace")
    if "<EnableLegacyAuthorization>true</EnableLegacyAuthorization>" in originale:
        return system_xml, False
    if "<EnableLegacyAuthorization>false</EnableLegacyAuthorization>" in originale:
        aggiornato = originale.replace(
            "<EnableLegacyAuthorization>false</EnableLegacyAuthorization>",
            "<EnableLegacyAuthorization>true</EnableLegacyAuthorization>", 1)
    else:
        aggiornato = originale.replace(
            "</ServerConfiguration>",
            "  <EnableLegacyAuthorization>true</EnableLegacyAuthorization>\n</ServerConfiguration>", 1)
    backup = system_xml.with_name(system_xml.name + ".bak-" + time.strftime("%Y%m%d-%H%M%S"))
    shutil.copy2(system_xml, backup)
    system_xml.write_text(aggiornato, encoding="utf-8")
    return backup, True


def reset_jellyfin(cfg: Config) -> int:
    """Azzera la configurazione di Jellyfin (utenti, librerie, cronologia).

    Serve quando la password dell'amministratore non e' recuperabile. La
    cartella viene SPOSTATA in un backup con timestamp, mai cancellata: i media
    in media/ non vengono toccati. Dopo il riavvio, --only=jellyfin rifa' la
    procedura guidata usando JELLYFIN_ADMIN_USER e JELLYFIN_ADMIN_PASSWORD
    dal file .env.
    """
    step("Reset di Jellyfin")

    dir_jellyfin = cfg.data_root / "jellyfin"
    if not dir_jellyfin.is_dir():
        fail(f"cartella non trovata: {dir_jellyfin}")
        return 1

    contenuto = [p.name for p in dir_jellyfin.iterdir()] if dir_jellyfin.exists() else []
    warn("questa operazione azzera utenti, librerie e cronologia di Jellyfin.")
    dim(f"verranno spostati in un backup: {dir_jellyfin}")
    dim("i media in " + str(cfg.media_root) + " NON vengono toccati")
    if contenuto:
        dim("contenuto attuale: " + ", ".join(sorted(contenuto)[:8]))

    def compose(*args: str) -> int:
        proc = subprocess.run(["docker", "compose", *args], cwd=str(cfg.stack_dir),
                              capture_output=True, text=True)
        if proc.returncode != 0:
            dim((proc.stderr or proc.stdout).strip()[:300])
        return proc.returncode

    info("arresto di Jellyfin ...")
    if compose("stop", "jellyfin") != 0:
        fail("non riesco a fermare il container (Docker accessibile?)")
        return 1

    backup = dir_jellyfin.with_name("jellyfin.bak-" + time.strftime("%Y%m%d-%H%M%S"))
    shutil.move(str(dir_jellyfin), str(backup))
    dir_jellyfin.mkdir(parents=True)
    ok(f"configurazione spostata in {backup.name}")
    dim("per tornare indietro: ferma Jellyfin, cancella data/jellyfin e rinomina il backup")

    info("riavvio di Jellyfin (prima avvio: crea il database) ...")
    if compose("start", "jellyfin") != 0:
        fail("non riesco a riavviare il container")
        return 1

    api = JellyfinClient(cfg.host_url("jellyfin"))
    if not api.wait_ready("/System/Info/Public", 180, label="Jellyfin"):
        fail("Jellyfin non risponde: controlla i log con docker compose logs jellyfin")
        return 1
    ok("Jellyfin pronto")
    dim("Ora completa la configurazione:  python3 scripts/bootstrap.py --only=jellyfin,jellyseerr")
    return 0


def fix_jellyfin_legacy_auth(cfg: Config) -> int:
    """Abilita l'autorizzazione legacy in Jellyfin (fix per i client datati)."""
    step("Autorizzazione legacy di Jellyfin")

    candidati = [cfg.data_root / "jellyfin" / "system.xml",
                 cfg.data_root / "jellyfin" / "config" / "system.xml"]
    system_xml = next((c for c in candidati if c.is_file()), None)
    if system_xml is None:
        fail("system.xml non trovato: Jellyfin non e' mai stato avviato?")
        return 1

    def compose(*args: str) -> int:
        proc = subprocess.run(["docker", "compose", *args], cwd=str(cfg.stack_dir),
                              capture_output=True, text=True)
        if proc.returncode != 0:
            dim((proc.stderr or proc.stdout).strip()[:300])
        return proc.returncode

    info("arresto di Jellyfin (necessario: il file viene riscritto a caldo) ...")
    if compose("stop", "jellyfin") != 0:
        fail("non riesco a fermare il container (Docker accessibile?)")
        return 1

    backup, modificato = abilita_legacy_auth(system_xml)
    if modificato:
        ok("EnableLegacyAuthorization impostata a true")
        dim(f"backup: {backup.name}")
    else:
        ok("era gia' attiva")

    info("riavvio di Jellyfin ...")
    if compose("start", "jellyfin") != 0:
        fail("non riesco a riavviare il container")
        return 1

    api = JellyfinClient(cfg.host_url("jellyfin"))
    if not api.wait_ready("/System/Info/Public", 120, label="Jellyfin"):
        fail("Jellyfin non risponde dopo il riavvio")
        return 1
    ok("Jellyfin riavviato")

    if cfg.jellyfin_password:
        try:
            api.authenticate(cfg.jellyfin_user, cfg.jellyfin_password)
            ok(f"login verificato per l'utente '{cfg.jellyfin_user}'")
            dim("Ora completa il wiring: python3 scripts/bootstrap.py --only=jellyfin,jellyseerr")
        except ApiError:
            warn("login ancora fallito: controlla JELLYFIN_ADMIN_USER / JELLYFIN_ADMIN_PASSWORD")
            dim("Gli utenti reali si vedono con: python3 scripts/status.py")
    else:
        dim("JELLYFIN_ADMIN_PASSWORD non impostata: salto la verifica del login")
    return 0


def rimuovi_credenziali_qbit(conf: Path) -> tuple[int, Path]:
    """Toglie dal file di configurazione le righe di autenticazione della WebUI.

    Ritorna (numero di righe rimosse, percorso del backup). Le righe relative al
    ban vengono rimosse anch'esse: dopo troppi tentativi falliti qBittorrent
    blocca l'IP e senza questo passaggio il nuovo login fallirebbe ancora.
    """
    prefissi = (
        "WebUI\\Password_PBKDF2=",
        "WebUI\\Username=",
        "WebUI\\MaxAuthenticationFailCount=",
        "WebUI\\BanDuration=",
    )
    originale = conf.read_text(encoding="utf-8", errors="replace")
    tenute = [riga for riga in originale.splitlines() if not riga.startswith(prefissi)]
    rimosse = len(originale.splitlines()) - len(tenute)
    backup = conf.with_name(conf.name + ".bak-" + time.strftime("%Y%m%d-%H%M%S"))
    shutil.copy2(conf, backup)
    conf.write_text("\n".join(tenute) + "\n", encoding="utf-8")
    return rimosse, backup


def imposta_password_qbit(conf: Path, utente: str, password: str) -> Path:
    """Scrive utente e hash della password nel file di configurazione.

    Formato di qBittorrent (verificato su src/base/utils/password.cpp):
    PBKDF2-HMAC-SHA512, 100000 iterazioni, 64 byte di output, sale di 16 byte,
    salvato come  WebUI\\Password_PBKDF2="@ByteArray(base64(sale):base64(hash))".

    Scrivere l'hash e' deterministico: non dipende dai log ne' dalla password
    temporanea, che spesso non e' piu' reperibile.
    """
    sale = os.urandom(16)
    derivata = hashlib.pbkdf2_hmac("sha512", password.encode("utf-8"), sale, 100_000, dklen=64)
    valore = '"@ByteArray({}:{})"'.format(
        base64.b64encode(sale).decode("ascii"),
        base64.b64encode(derivata).decode("ascii"),
    )

    prefissi = (
        "WebUI\\Password_PBKDF2=",
        "WebUI\\Username=",
        "WebUI\\MaxAuthenticationFailCount=",
        "WebUI\\BanDuration=",
    )
    originale = conf.read_text(encoding="utf-8", errors="replace")
    righe = [r for r in originale.splitlines() if not r.startswith(prefissi)]

    nuove = [f"WebUI\\Username={utente}", f"WebUI\\Password_PBKDF2={valore}"]
    if any(r.strip() == "[Preferences]" for r in righe):
        risultato: list[str] = []
        for riga in righe:
            risultato.append(riga)
            if riga.strip() == "[Preferences]":
                risultato.extend(nuove)
                nuove = []
        righe = risultato
    if nuove:
        righe += ["[Preferences]", *nuove]

    backup = conf.with_name(conf.name + ".bak-" + time.strftime("%Y%m%d-%H%M%S"))
    shutil.copy2(conf, backup)
    conf.write_text("\n".join(righe) + "\n", encoding="utf-8")
    return backup


def reset_qbit_password(cfg: Config) -> int:
    """Reimposta la password della WebUI di qBittorrent partendo dal .env."""
    step("Reset della password di qBittorrent")

    conf = cfg.data_root / "qbittorrent" / "qBittorrent" / "qBittorrent.conf"
    if not conf.is_file():
        fail(f"configurazione non trovata: {conf}")
        dim("Avvia almeno una volta qBittorrent: cd %s && docker compose up -d" % cfg.stack_dir)
        return 1
    if not cfg.qbit_password:
        fail("QBIT_PASSWORD non e' impostata nel file .env: impostala e riprova.")
        return 1

    def compose(*args: str) -> int:
        proc = subprocess.run(["docker", "compose", *args], cwd=str(cfg.stack_dir),
                              capture_output=True, text=True)
        if proc.returncode != 0:
            dim((proc.stderr or proc.stdout).strip()[:300])
        return proc.returncode

    info("arresto di qBittorrent ...")
    if compose("stop", "qbittorrent") != 0:
        fail("non riesco a fermare il container (Docker accessibile? serve il gruppo docker o sudo)")
        return 1

    backup = imposta_password_qbit(conf, cfg.qbit_user, cfg.qbit_password)
    ok(f"password di '{cfg.qbit_user}' riscritta nel file di configurazione")
    dim(f"backup: {backup.name}")

    info("riavvio di qBittorrent ...")
    if compose("up", "-d", "qbittorrent") != 0:
        fail("non riesco a riavviare il container")
        return 1

    api = Http(cfg.host_url("qbittorrent"))
    if not api.wait_ready("/api/v2/app/version", 120, label="qBittorrent"):
        fail("qBittorrent non risponde dopo il riavvio")
        return 1
    # attende che la WebUI sia pronta ad accettare il login
    testo, status = "", 0
    for _ in range(20):
        status, corpo = api.try_post("/api/v2/auth/login",
                                     form={"username": cfg.qbit_user, "password": cfg.qbit_password})
        testo = corpo.decode() if isinstance(corpo, bytes) else str(corpo or "")
        if qbit_login_ok(status, testo):
            break
        time.sleep(3)

    print()
    if qbit_login_ok(status, testo):
        ok(f"login verificato: utente '{cfg.qbit_user}', password di QBIT_PASSWORD")
        dim("Ora allinea anche gli *arr:  python3 scripts/bootstrap.py --only=radarr,sonarr")
        return 0

    fail(f"la password scritta non e' stata accettata (HTTP {status}: {testo.strip()[:120]})")
    dim("Puo' succedere se questa versione di qBittorrent usa un formato di hash diverso.")
    dim("Ripristina il backup e imposta la password dall'interfaccia:")
    dim(f"  cp {backup} {conf} && docker compose restart qbittorrent")
    dim("Poi aggiorna QBIT_PASSWORD nel .env con la password scelta nella WebUI.")
    return 1


# -----------------------------------------------------------------------------
#  FASE 2/3 - Radarr e Sonarr
# -----------------------------------------------------------------------------
# Custom format per la lingua preferita: un punteggio alto fa scegliere a
# Radarr/Sonarr le release con quell'audio anche su tracker esteri.
# La regex di Radarr/Sonarr è già case-insensitive.
FORMATI_LINGUA = {
    "it": (
        ("Italiano", 1000, r"\b(ITA|iTALiAN|Italian|Italiano|iTASA)\b"),
        ("Multi audio", 200, r"\b(MULTI|MULTi)\b"),
    ),
}


def ensure_language_custom_formats(api: Http, label: str, codice: str) -> bool:
    """Crea i custom format della lingua e li applica ai profili di qualità.

    Ritorna True se qualcosa è cambiato.
    """
    formato = FORMATI_LINGUA.get(codice.lower())
    if not formato:
        return False

    schema = api.get("/api/v3/customformat/schema") or []
    spec_base = next((s for s in schema
                      if isinstance(s, dict) and s.get("implementation") == "ReleaseTitleSpecification"), None)
    if spec_base is None:
        warn(f"{label}: impossibile creare i custom format (schema non disponibile)")
        return False

    esistenti = {str(x.get("name")): x for x in (api.get("/api/v3/customformat") or []) if isinstance(x, dict)}
    ids: dict[str, int] = {}
    creati = []
    for nome, punteggio, regex in formato:
        if nome in esistenti:
            ids[nome] = int(esistenti[nome].get("id", 0))
            continue
        condizione = copy.deepcopy(spec_base)
        condizione["name"] = nome            # obbligatorio, altrimenti HTTP 400
        condizione["negate"] = False
        condizione["required"] = False
        for campo in condizione.get("fields", []):
            if campo.get("name") == "value":
                campo["value"] = regex
        creato = api.post("/api/v3/customformat",
                          json_body={"name": nome, "includeCustomFormatWhenRenaming": False,
                                     "specifications": [condizione]})
        ids[nome] = int(creato.get("id", 0))
        creati.append(nome)

    if creati:
        ok(f"{label}: custom format creati -> {', '.join(creati)}")

    # applica i punteggi a tutti i profili di qualità
    modificati = 0
    for profilo in api.get("/api/v3/qualityprofile") or []:
        if not isinstance(profilo, dict):
            continue
        attuali = {int(f.get("format", 0)): f for f in (profilo.get("formatItems") or [])}
        cambiato = False
        for nome, punteggio, _ in formato:
            voce = attuali.get(ids[nome])
            if voce is None:
                profilo.setdefault("formatItems", []).append(
                    {"format": ids[nome], "name": nome, "score": punteggio})
                cambiato = True
            elif int(voce.get("score", 0)) != punteggio:
                voce["score"] = punteggio
                cambiato = True
        # un file già in lingua non va "migliorato" all'infinito
        if profilo.get("cutoffFormatScore") != 1000:
            profilo["cutoffFormatScore"] = 1000
            cambiato = True
        if not profilo.get("upgradeAllowed"):
            profilo["upgradeAllowed"] = True   # permette di sostituire un file non in lingua
            cambiato = True
        if cambiato:
            api.put(f"/api/v3/qualityprofile/{profilo.get('id')}", json_body=profilo)
            modificati += 1

    if modificati:
        ok(f"{label}: lingua preferita '{codice}' applicata a {modificati} profili di qualità")
    else:
        ok(f"{label}: lingua preferita '{codice}' già configurata")
    return bool(creati) or bool(modificati)


def ensure_media_management(api: Http, label: str) -> None:
    mm = api.get("/api/v3/config/mediamanagement") or {}
    changed = {}
    if not mm.get("copyUsingHardlinks", True):
        changed["copyUsingHardlinks"] = True
    if not mm.get("importExtraFiles", True):
        changed["importExtraFiles"] = True
    if not mm.get("extraFileExtensions"):
        changed["extraFileExtensions"] = "srt,sub,idx,ass,ssa"
    if not changed:
        ok("gestione file già ottimizzata (hardlink attivi)")
        return
    mm.update(changed)
    api.put("/api/v3/config/mediamanagement", json_body=mm)
    ok(f"{label}: impostazioni media aggiornate ({', '.join(changed)})")


def ensure_download_client(api: Http, cfg: Config, kind: str, qbit_password: str) -> bool:
    label = kind.capitalize()
    existing = api.get("/api/v3/downloadclient") or []
    presente = next((c for c in existing
                     if str(c.get("implementation", "")).lower() == "qbittorrent"), None)
    if presente is not None:
        # Il client esiste: verifica che host, porta e password siano ancora
        # quelli giusti (la password di qBittorrent puo' essere cambiata).
        def campo(oggetto, nome):
            for f in oggetto.get("fields", []):
                if f.get("name") == nome:
                    return f.get("value")
            return None

        salvata = str(campo(presente, "password") or "")
        da_correggere = (
            salvata != qbit_password
            or str(campo(presente, "host") or "") != "gluetun"
            or str(campo(presente, "port") or "") != str(cfg.ports["qbittorrent"])
        )
        if not da_correggere:
            ok(f"{label}: client qBittorrent già configurato e allineato")
            return True
        for f in presente.get("fields", []):
            if f.get("name") == "password":
                f["value"] = qbit_password
            elif f.get("name") == "host":
                f["value"] = "gluetun"
            elif f.get("name") == "port":
                f["value"] = cfg.ports["qbittorrent"]
            elif f.get("name") == "username":
                f["value"] = cfg.qbit_user
        api.put(f"/api/v3/downloadclient/{presente.get('id')}", json_body=presente)
        status, body = api.try_post("/api/v3/downloadclient/test", json_body=presente)
        if status == 200:
            ok(f"{label}: credenziali del client qBittorrent aggiornate e verificate")
        else:
            warn(f"{label}: client aggiornato ma il test non passa -> {validation_errors(body)}")
        return True
    if not qbit_password:
        warn(f"{label}: salto il download client (password qBittorrent non disponibile)")
        dim("Imposta QBIT_PASSWORD nel file .env, oppure esegui prima --only=qbittorrent")
        return False

    schemas = api.get("/api/v3/downloadclient/schema") or []
    schema = next((s for s in schemas if str(s.get("implementation", "")).lower() == "qbittorrent"), None)
    if schema is None:
        fail(f"{label}: schema qBittorrent non trovato")
        return False

    payload = copy.deepcopy(schema)
    payload["id"] = 0
    payload["name"] = "qBittorrent"
    payload["enable"] = True
    payload["protocol"] = "torrent"
    payload["priority"] = 1
    payload["removeCompletedDownloads"] = False   # lascia seminare qBittorrent
    payload["removeFailedDownloads"] = True
    set_field(payload, "host", "gluetun")          # qBittorrent vive nel netns di Gluetun
    set_field(payload, "port", cfg.ports["qbittorrent"])
    set_field(payload, "useSsl", False)
    set_field(payload, "username", cfg.qbit_user)
    set_field(payload, "password", qbit_password)
    for candidate in ("movieCategory", "tvCategory", "category"):
        if set_field(payload, candidate, kind):
            break
    set_field(payload, "initialState", 0)          # avvia subito i torrent

    status, body = api.try_post("/api/v3/downloadclient/test", json_body=payload)
    if status != 200:
        warn(f"{label}: test del client non superato -> {validation_errors(body)}")
        dim("Il client verrà creato comunque: correggilo dalla WebUI se necessario.")

    api.post("/api/v3/downloadclient", json_body=payload)
    ok(f"{label}: client qBittorrent aggiunto (gluetun:{cfg.ports['qbittorrent']}, categoria '{kind}')")
    return True


def step_arr(cfg: Config, kind: str, qbit_password: str) -> str:
    """Configura Radarr o Sonarr. Ritorna l'API key."""
    label = kind.capitalize()
    step(label)

    api_key = read_api_key(cfg.config_dir(kind), cfg.wait)
    api = Http(cfg.host_url(kind), headers={"X-Api-Key": api_key})
    if not api.wait_ready("/api/v3/system/status", cfg.wait, label=label):
        raise RuntimeError(f"{label} non raggiungibile sulla porta {cfg.ports[kind]}")

    status = api.get("/api/v3/system/status") or {}
    ok(f"versione {status.get('version', '?')} (API key letta da config.xml)")

    # --- root folder --------------------------------------------------------
    root_path = cfg.movies_path if kind == "radarr" else cfg.tv_path

    def percorsi_root() -> list:
        elenco = api.get("/api/v3/rootfolder") or []
        if not isinstance(elenco, list):
            return []
        return [str(r.get("path", "")).rstrip("/") for r in elenco if isinstance(r, dict)]

    if root_path.rstrip("/") in percorsi_root():
        ok(f"root folder già presente: {root_path}")
    else:
        try:
            api.post("/api/v3/rootfolder", json_body={"path": root_path})
        except ApiError as exc:
            # alcuni server rispondono con errore se il percorso esiste già
            if "exist" not in str(exc.body).lower():
                raise
        # verifica il risultato reale invece di fidarsi dell'esito della POST
        if root_path.rstrip("/") in percorsi_root():
            ok(f"root folder configurata: {root_path}")
        else:
            fail(f"{label}: root folder non configurata ({root_path})")
            dim(f"Aggiungila a mano da {label} -> Settings -> Media Management")

    # --- download client ----------------------------------------------------
    ensure_download_client(api, cfg, kind, qbit_password)

    # --- gestione file ------------------------------------------------------
    ensure_media_management(api, label)

    # --- lingua preferita (custom format + punteggio) -----------------------
    lingua = env("PREFERRED_LANGUAGE", "").strip()
    if lingua:
        try:
            ensure_language_custom_formats(api, label, lingua)
        except ApiError as exc:
            warn(f"{label}: custom format della lingua non applicati ({exc.status})")

    # --- verifica finale ----------------------------------------------------
    health = api.get("/api/v3/health") or []
    errors = [h for h in health if isinstance(h, dict) and h.get("type") == "error"]
    for item in errors:
        warn(f"{label}: {item.get('message', '')}")
    if not errors:
        ok(f"{label}: nessun errore di configurazione")

    return api_key


# -----------------------------------------------------------------------------
#  FASE 4 - Prowlarr
# -----------------------------------------------------------------------------
def ensure_tag(api: Http, etichetta: str) -> int:
    """Crea il tag se non esiste e ne ritorna l'id."""
    for tag in api.get("/api/v1/tag") or []:
        if isinstance(tag, dict) and str(tag.get("label", "")).lower() == etichetta.lower():
            return int(tag.get("id", 0))
    creato = api.post("/api/v1/tag", json_body={"label": etichetta})
    if isinstance(creato, dict) and creato.get("id") is not None:
        return int(creato["id"])
    raise RuntimeError(f"non riesco a creare il tag '{etichetta}' in Prowlarr")


def ensure_flaresolverr_proxy(api: Http, url: str, etichetta_tag: str = "flaresolverr") -> str:
    """Configura il proxy FlareSolverr CON il suo tag.

    In Prowlarr un indexer proxy si applica solo agli indexer che portano lo
    stesso tag: senza tag il proxy non viene mai usato e l'indexer continua a
    fallire con "blocked by CloudFlare Protection" (verificato: il proxy senza
    tag non compare nemmeno nei log).

    Ritorna "creato", "aggiornato" o "ok".
    """
    tag_id = ensure_tag(api, etichetta_tag)
    proxies = api.get("/api/v1/indexerproxy") or []
    esistente = next((p for p in proxies
                      if isinstance(p, dict) and str(p.get("implementation")) == "FlareSolverr"), None)

    if esistente is not None:
        tags = [int(x) for x in (esistente.get("tags") or [])]
        if tag_id in tags:
            return "ok"
        esistente["tags"] = sorted(set(tags + [tag_id]))
        api.put(f"/api/v1/indexerproxy/{esistente.get('id')}", json_body=esistente)
        return "aggiornato"

    schemi = api.get("/api/v1/indexerproxy/schema") or []
    schema = next((s for s in schemi
                   if isinstance(s, dict) and str(s.get("implementation")) == "FlareSolverr"), None)
    if schema is None:
        raise RuntimeError("schema FlareSolverr non disponibile in questa versione di Prowlarr")
    payload = copy.deepcopy(schema)
    payload["id"] = 0
    payload["name"] = "FlareSolverr"
    payload["tags"] = [tag_id]
    set_field(payload, "host", url)
    set_field(payload, "requestTimeout", 60)
    api.post("/api/v1/indexerproxy", json_body=payload)
    return "creato"


def step_prowlarr(cfg: Config, arr_keys: dict) -> str:
    step("Prowlarr")

    api_key = read_api_key(cfg.config_dir("prowlarr"), cfg.wait)
    api = Http(cfg.host_url("prowlarr"), headers={"X-Api-Key": api_key})
    if not api.wait_ready("/api/v1/system/status", cfg.wait, label="Prowlarr"):
        raise RuntimeError(f"Prowlarr non raggiungibile sulla porta {cfg.ports['prowlarr']}")
    status = api.get("/api/v1/system/status") or {}
    ok(f"versione {status.get('version', '?')}")

    # --- applicazioni collegate (Radarr / Sonarr) ---------------------------
    apps = api.get("/api/v1/applications") or []
    schemas = api.get("/api/v1/applications/schema") or []

    for kind, impl in (("radarr", "Radarr"), ("sonarr", "Sonarr")):
        key = arr_keys.get(kind)
        if not key:
            warn(f"{impl}: API key non disponibile, sincronizzazione saltata")
            continue
        if any(str(a.get("implementation")) == impl for a in apps):
            ok(f"{impl}: già collegato a Prowlarr")
            continue
        schema = next((s for s in schemas if str(s.get("implementation")) == impl), None)
        if schema is None:
            fail(f"{impl}: schema non trovato in Prowlarr")
            continue

        payload = copy.deepcopy(schema)
        payload["id"] = 0
        payload["name"] = impl
        payload["syncLevel"] = "fullSync"
        set_field(payload, "prowlarrUrl", cfg.internal["prowlarr"])
        set_field(payload, "baseUrl", cfg.internal[kind])
        set_field(payload, "apiKey", key)

        status_code, body = api.try_post("/api/v1/applications/test", json_body=payload)
        if status_code != 200:
            warn(f"{impl}: test di connessione non superato -> {validation_errors(body)}")
        api.post("/api/v1/applications", json_body=payload)
        ok(f"{impl}: collegato a Prowlarr (sync completa degli indexer)")

    # --- proxy FlareSolverr (con il suo tag) --------------------------------
    try:
        esito = ensure_flaresolverr_proxy(api, cfg.internal["flaresolverr"])
        if esito == "creato":
            ok(f"FlareSolverr: proxy aggiunto ({cfg.internal['flaresolverr']}) con tag 'flaresolverr'")
        elif esito == "aggiornato":
            ok("FlareSolverr: tag 'flaresolverr' assegnato al proxy esistente")
        else:
            ok("FlareSolverr: proxy già configurato con il tag corretto")
        info("Per un tracker protetto da Cloudflare aggiungi il tag 'flaresolverr'")
        info("anche all'indexer (Indexers -> il tuo tracker -> Tags).")
    except (ApiError, RuntimeError) as exc:
        warn(f"FlareSolverr: configurazione saltata ({exc})")

    # --- forza la sincronizzazione ------------------------------------------
    try:
        api.post("/api/v1/command", json_body={"name": "ApplicationIndexerSync"})
        ok("sincronizzazione degli indexer avviata")
    except ApiError:
        dim("sincronizzazione: verrà eseguita automaticamente da Prowlarr")

    info("Ricordati di aggiungere i tuoi indexer in Prowlarr (Indexers -> Add Indexer):")
    info("verranno distribuiti automaticamente a Radarr e Sonarr.")
    return api_key


# -----------------------------------------------------------------------------
#  FASE 5 - Jellyfin
# -----------------------------------------------------------------------------
class JellyfinClient(Http):
    CLIENT = "Hackflix Bootstrap"
    DEVICE = "server"
    DEVICE_ID = "hackflix-bootstrap"
    VERSION = "1.0.0"

    @classmethod
    def _auth_header(cls, token: "str | None" = None) -> str:
        """Costruisce l'header di autorizzazione.

        Formato richiesto da Jellyfin: scheme "MediaBrowser" seguito da coppie
        Chiave="Valore". Il TOKEN va DENTRO questo header: gli header storici
        (X-Emby-Token, X-Emby-Authorization) vengono letti da Jellyfin solo se
        EnableLegacyAuthorization e' true (verificato su
        Jellyfin.Server.Implementations/Security/AuthorizationContext.cs).
        """
        parti = [f'Client="{cls.CLIENT}"', f'Device="{cls.DEVICE}"',
                 f'DeviceId="{cls.DEVICE_ID}"', f'Version="{cls.VERSION}"']
        if token:
            parti.insert(0, f'Token="{token}"')
        return "MediaBrowser " + ", ".join(parti)

    def __init__(self, base_url: str, timeout: int = 60):
        super().__init__(base_url, timeout=timeout)
        self.token = ""
        auth = self._auth_header()
        self.headers["Authorization"] = auth
        # inviato anche nella forma storica: utile con Jellyfin <= 10.11
        self.headers["X-Emby-Authorization"] = auth

    def set_token(self, token: str) -> None:
        self.token = token
        # Il token va nell'header Authorization: con l'autorizzazione legacy
        # disattivata Jellyfin ignora X-Emby-Token e risponderebbe 401.
        self.headers["Authorization"] = self._auth_header(token)
        self.headers["X-Emby-Authorization"] = self._auth_header(token)
        self.headers["X-Emby-Token"] = token

    def authenticate(self, username: str, password: str) -> dict:
        """Prova le varianti note del corpo della richiesta di login.

        Alcune versioni accettano "Pw", altre "Password": tentarle tutte evita
        un fallimento difficilmente diagnosticabile.
        """
        ultimo = (0, "")
        for corpo in ({"Username": username, "Pw": password},
                      {"Username": username, "Password": password}):
            status, raw = self.request(
                "POST", "/Users/AuthenticateByName",
                json_body=corpo, ok_statuses=(200, 400, 401, 403), raise_on_error=False,
            )
            testo = raw.decode("utf-8", "replace") if raw else ""
            if status == 200 and testo:
                try:
                    dati = json.loads(testo)
                except json.JSONDecodeError:
                    dati = {}
                if isinstance(dati, dict) and dati.get("AccessToken"):
                    self.set_token(str(dati["AccessToken"]))
                    return dati
            ultimo = (status, testo[:300])
        raise ApiError("POST", "/Users/AuthenticateByName", ultimo[0], ultimo[1])


def classifica_errore_login_jellyfin(status: int) -> str:
    """Distingue le due cause di un login Jellyfin fallito.

    * "legacy"      -> 400/404: header di autorizzazione legacy rifiutato
                       (Jellyfin 10.12+/12 con EnableLegacyAuthorization=false)
    * "credenziali" -> 401/403: utente o password errati
    * "altro"       -> problemi di rete o errori inattesi
    """
    if status in (400, 404):
        return "legacy"
    if status in (401, 403):
        return "credenziali"
    return "altro"


def _legacy_auth_disabilitata(cfg: Config) -> bool:
    """True se Jellyfin ha EnableLegacyAuthorization=false (rompe i client vecchi)."""
    for candidato in (cfg.data_root / "jellyfin" / "system.xml",
                      cfg.data_root / "jellyfin" / "config" / "system.xml"):
        try:
            if candidato.is_file():
                testo = candidato.read_text(encoding="utf-8", errors="replace")
                return "<EnableLegacyAuthorization>false</EnableLegacyAuthorization>" in testo
        except OSError:
            continue
    return False


def step_jellyfin(cfg: Config) -> tuple[str, str]:
    """Configura Jellyfin. Ritorna (token_admin, api_key_per_jellyseerr)."""
    step("Jellyfin")
    api = JellyfinClient(cfg.host_url("jellyfin"))

    if not api.wait_ready("/System/Info/Public", cfg.wait, label="Jellyfin"):
        raise RuntimeError(f"Jellyfin non raggiungibile sulla porta {cfg.ports['jellyfin']}")
    public = api.get("/System/Info/Public") or {}
    server_id = public.get("Id", "")
    ok(f"Jellyfin {public.get('Version', '?')} (server id {server_id or '?'})")

    # --- procedura guidata --------------------------------------------------
    if not public.get("StartupWizardCompleted"):
        if not cfg.jellyfin_password:
            raise RuntimeError("JELLYFIN_ADMIN_PASSWORD non impostata nel file .env")
        info("esecuzione della procedura guidata iniziale ...")
        api.post("/Startup/Configuration", json_body={
            "ServerName": cfg.jellyfin_server_name,
            "UICulture": cfg.jellyfin_language,
            "MetadataCountryCode": cfg.jellyfin_country,
            "PreferredMetadataLanguage": cfg.jellyfin_language.split("-")[0],
        })
        api.post("/Startup/User", json_body={
            "Name": cfg.jellyfin_user,
            "Password": cfg.jellyfin_password,
        })
        try:
            api.post("/Startup/RemoteAccess", json_body={"EnableRemoteAccess": True})
        except ApiError:
            pass
        api.post("/Startup/Complete", json_body={})
        ok(f"procedura guidata completata (utente amministratore '{cfg.jellyfin_user}')")
        public = api.get("/System/Info/Public") or {}
    else:
        ok("procedura guidata già completata")

    # --- autenticazione -----------------------------------------------------
    try:
        auth = api.authenticate(cfg.jellyfin_user, cfg.jellyfin_password)
        ok(f"autenticato come '{auth.get('User', {}).get('Name', cfg.jellyfin_user)}'")
    except ApiError as exc:
        causa = classifica_errore_login_jellyfin(exc.status)

        if causa == "legacy":
            fail(f"Jellyfin rifiuta l'header di autorizzazione legacy (HTTP {exc.status})")
            dim("Jellyfin 10.12+ e 12.x impostano EnableLegacyAuthorization=false. Soluzioni:")
            dim("  A) usa l'immagine del progetto rinominato Seerr:")
            dim("     JELLYSEERR_IMAGE=ghcr.io/seerr-team/seerr   (nel file .env)")
            dim("  B) abilita l'autorizzazione legacy:")
            dim("     python3 scripts/bootstrap.py --fix-jellyfin-legacy-auth")
            raise RuntimeError("autenticazione Jellyfin bloccata dall'autorizzazione legacy") from None

        if causa == "credenziali":
            fail(f"credenziali Jellyfin rifiutate per l'utente '{cfg.jellyfin_user}' (HTTP {exc.status}).")
            dim("JELLYFIN_ADMIN_USER deve essere un utente ESISTENTE e AMMINISTRATORE di Jellyfin,")
            dim("e JELLYFIN_ADMIN_PASSWORD la sua password. Verifica cosi':")
            if _legacy_auth_disabilitata(cfg):
                dim("Nota: su questo server l'autorizzazione legacy e' disattivata, ma un")
                dim("HTTP 401/403 indica credenziali errate, non l'header: se la password")
                dim("fosse giusta vedresti un 400/404.")
            dim(f"  python3 scripts/status.py        # utenti reali + prova di login dal vivo")
            dim("Test manuale del login:")
            dim(f"  curl -s -X POST http://127.0.0.1:{cfg.ports['jellyfin']}/Users/AuthenticateByName \\")
            dim("    -H 'Authorization: MediaBrowser Client=\"prova\", Device=\"cli\", DeviceId=\"prova\", Version=\"1.0\"' \\")
            dim("    -H 'Content-Type: application/json' \\")
            dim(f"    -d '{{\"Username\":\"{cfg.jellyfin_user}\",\"Pw\":\"LA_TUA_PASSWORD\"}}' | head -c 200")
            raise RuntimeError("autenticazione Jellyfin fallita") from None
        raise

    # --- librerie -----------------------------------------------------------
    folders = api.get("/Library/VirtualFolders") or []
    existing = {str(f.get("Name", "")).lower() for f in folders if isinstance(f, dict)}
    libraries = (
        ("Film", "movies", cfg.movies_path),
        ("Serie TV", "tvshows", cfg.tv_path),
    )
    created = 0
    for name, collection_type, path in libraries:
        if name.lower() in existing:
            ok(f"libreria già presente: {name}")
            continue
        api.post(
            "/Library/VirtualFolders",
            params={"name": name, "collectionType": collection_type,
                    "paths": path, "refreshLibrary": "false"},
            json_body={"LibraryOptions": {"PathInfos": [{"Path": path}]}},
        )
        ok(f"libreria creata: {name} -> {path}")
        created += 1

    if created:
        try:
            api.post("/Library/Refresh", json_body={})
            ok("scansione delle librerie avviata")
        except ApiError:
            dim("la scansione partirà automaticamente")

    # --- API key per Jellyseerr ---------------------------------------------
    api_key = ensure_jellyfin_api_key(api, "Jellyseerr")
    return api.token, api_key


def ensure_jellyfin_api_key(api: JellyfinClient, app_name: str) -> str:
    """Crea (o recupera) una API key Jellyfin con il nome indicato."""
    def fetch() -> str:
        try:
            keys = api.get("/Auth/Keys") or {}
        except ApiError:
            return ""
        items = keys.get("Items", keys if isinstance(keys, list) else [])
        for item in items:
            if isinstance(item, dict) and str(item.get("AppName", "")).lower() == app_name.lower():
                return str(item.get("AccessToken", ""))
        return ""

    existing = fetch()
    if existing:
        ok(f"API key Jellyfin per {app_name} già presente")
        return existing

    for attempt in ({"params": {"App": app_name}}, {"json_body": {"App": app_name}}):
        try:
            api.post("/Auth/Keys", **attempt)
            break
        except ApiError as exc:
            if exc.status in (404, 405):
                continue
            warn(f"creazione API key Jellyfin non riuscita ({exc.status})")
            break

    created = fetch()
    if created:
        ok(f"API key Jellyfin creata per {app_name}")
    else:
        warn("API key Jellyfin non creata automaticamente.")
        dim("Creala a mano: Jellyfin -> Dashboard -> API Keys -> '+' (nome: Jellyseerr)")
    return created


# -----------------------------------------------------------------------------
#  FASE 6 - Jellyseerr
#
#  Contratto API verificato sul sorgente di seerr-team/seerr (ex Jellyseerr):
#   * "hostname" e' un hostname NUDO: Jellyseerr costruisce http://<hostname>:<port>
#   * serverType=2 (Jellyfin) e' obbligatorio al primo avvio, altrimenti NO_ADMIN_USER
#   * /auth/jellyfin crea da solo l'utente admin, la API key di Jellyfin e la sessione
#   * /settings/initialize richiede la sessione admin e NON vuole body
#   * /settings/main non conosce csrfProtection: quella sta in /settings/network
# -----------------------------------------------------------------------------
JELLYSEERR_ERRORI = {
    "NOT_ADMIN": "l'utente Jellyfin indicato non e' amministratore",
    "NO_ADMIN_USER": "parametro serverType mancante o errato",
    "INVALID_URL": "URL di Jellyfin non valido o non raggiungibile",
    "CONNECTION_ERROR": "Jellyseerr non riesce a contattare Jellyfin",
    "INVALID_CREDENTIALS": "username o password di Jellyfin errati",
}


def jellyseerr_error(body) -> str:
    if isinstance(body, dict):
        code = str(body.get("message") or body.get("error") or "")
        if code in JELLYSEERR_ERRORI:
            return f"{code}: {JELLYSEERR_ERRORI[code]}"
    return validation_errors(body)


def fetch_jellyseerr_api_key(api: Http) -> str:
    """Legge la API key di Jellyseerr dall'endpoint /settings/main (solo admin)."""
    try:
        main = api.get("/api/v1/settings/main") or {}
    except ApiError:
        return ""
    return str(main.get("apiKey", "") or "") if isinstance(main, dict) else ""


def jellyseerr_auth_body(cfg: Config, *, include_hostname: bool) -> dict:
    body = {
        "username": cfg.jellyfin_user,
        "password": cfg.jellyfin_password,
        "serverType": 2,          # 2 = Jellyfin
    }
    if include_hostname:
        body.update({
            "hostname": "jellyfin",   # nudo, senza schema: lo aggiunge Jellyseerr
            "port": cfg.ports["jellyfin"],
            "useSsl": False,
            "urlBase": "",
        })
    return body


def initialize_jellyseerr(cfg: Config, api: Http) -> bool:
    """Prima configurazione di Jellyseerr: login Jellyfin + initialize + main."""
    if not cfg.jellyfin_password:
        raise RuntimeError("JELLYFIN_ADMIN_PASSWORD non impostata: impossibile inizializzare Jellyseerr")

    info("prima configurazione: accesso con l'amministratore Jellyfin ...")
    try:
        api.post("/api/v1/auth/jellyfin", json_body=jellyseerr_auth_body(cfg, include_hostname=True))
    except ApiError as exc:
        fail(f"login su Jellyfin non riuscito -> {jellyseerr_error(exc.as_json() or exc.body)}")
        dim("Se il messaggio e' generico ('Something went wrong'), la causa piu' probabile e'")
        dim("Jellyfin 10.12+/12 con EnableLegacyAuthorization=false, che Jellyseerr 2.7.3 non")
        dim("supporta. Usa l'immagine del progetto rinominato Seerr:")
        dim("  JELLYSEERR_IMAGE=ghcr.io/seerr-team/seerr        (nel file .env)")
        dim("  cd " + str(cfg.stack_dir) + " && docker compose pull jellyseerr && docker compose up -d jellyseerr")
        dim("oppure abilita l'autorizzazione legacy in Jellyfin:")
        dim("  python3 scripts/bootstrap.py --fix-jellyfin-legacy-auth")
        dim(f"Configurazione manuale: http://{cfg.host_ip}:{cfg.ports['jellyseerr']}")
        return False
    ok("login riuscito: creati utente admin, API key di Jellyfin e sessione")

    app_url = f"http://{cfg.host_ip}:{cfg.ports['jellyseerr']}"
    passi = (
        ("/api/v1/settings/initialize", None, "inizializzazione completata"),
        ("/api/v1/settings/main",
         {"applicationTitle": cfg.jellyseerr_title, "applicationUrl": app_url, "locale": "it"},
         f"titolo impostato su '{cfg.jellyseerr_title}'"),
        ("/api/v1/settings/network",
         {"csrfProtection": False},
         "protezione CSRF disattivata (necessario per l'automazione)"),
    )
    for path, body, messaggio in passi:
        try:
            if body is None:
                api.post(path)                 # /settings/initialize non accetta body
            else:
                api.post(path, json_body=body)
            ok(messaggio)
        except ApiError as exc:
            warn(f"{path}: non applicato ({exc.status}) -> {jellyseerr_error(exc.as_json() or exc.body)}")
    return True


def authenticate_jellyseerr_admin(cfg: Config, api: Http) -> None:
    """Se non abbiamo una API key, prova a ottenere una sessione admin."""
    if api.headers.get("X-Api-Key") or not cfg.jellyfin_password:
        return
    try:
        api.post("/api/v1/auth/jellyfin", json_body=jellyseerr_auth_body(cfg, include_hostname=False))
        ok("sessione amministratore ottenuta")
    except ApiError as exc:
        warn(f"autenticazione amministratore non riuscita ({exc.status})")


def verify_jellyfin_settings(cfg: Config, api: Http, jellyfin_api_key: str) -> None:
    """Controlla che Jellyseerr abbia davvero la API key di Jellyfin."""
    try:
        current = api.get("/api/v1/settings/jellyfin") or {}
    except ApiError:
        return
    if not isinstance(current, dict):
        return
    if current.get("apiKey"):
        ok(f"server Jellyfin collegato ({current.get('ip')}:{current.get('port')})")
        return

    warn("Jellyseerr non ha una API key di Jellyfin: tento il collegamento manuale")
    if not jellyfin_api_key:
        dim("Crea una API key in Jellyfin (Dashboard -> API Keys) e inseriscila in Jellyseerr -> Settings -> Jellyfin")
        return
    try:
        api.post("/api/v1/settings/jellyfin", json_body={
            "ip": "jellyfin",              # attenzione: "ip", non "hostname"
            "port": cfg.ports["jellyfin"],
            "useSsl": False,
            "urlBase": "",
            "apiKey": jellyfin_api_key,
        })
        ok("impostazioni Jellyfin salvate (fallback)")
    except ApiError as exc:
        warn(f"settings/jellyfin: non applicato ({exc.status})")


def sync_jellyseerr_libraries(api: Http) -> None:
    """Sincronizza e abilita le librerie Jellyfin dentro Jellyseerr (best effort)."""
    synced = False
    for method, path in (("POST", "/api/v1/settings/jellyfin/library/sync"),
                         ("GET", "/api/v1/settings/jellyfin/library?sync=true")):
        try:
            api.json(method, path, retries=0)
            synced = True
            break
        except ApiError:
            continue
    if not synced:
        dim("sincronizzazione librerie non disponibile in questa versione")
        return

    try:
        current = api.get("/api/v1/settings/jellyfin") or {}
    except ApiError:
        return
    libraries = current.get("libraries") or [] if isinstance(current, dict) else []
    if not libraries:
        dim("nessuna libreria rilevata: Jellyseerr le sincronizzera' a intervalli regolari")
        return

    da_abilitare = [lib for lib in libraries if isinstance(lib, dict) and not lib.get("enabled")]
    abilitate = 0
    for lib in da_abilitare:
        try:
            api.json("PUT", f"/api/v1/settings/jellyfin/library/{lib.get('id')}",
                     json_body={"enabled": True}, retries=0)
            abilitate += 1
        except ApiError:
            break

    if abilitate:
        ok(f"librerie Jellyfin abilitate in Jellyseerr: {abilitate}/{len(libraries)}")
    elif da_abilitare:
        dim("abilita le librerie da Jellyseerr -> Settings -> Jellyfin (una volta sola)")
    else:
        ok(f"librerie Jellyfin gia' abilitate ({len(libraries)})")


def step_jellyseerr(cfg: Config, jellyfin_api_key: str, arr_keys: dict) -> None:
    step("Jellyseerr")
    api = Http(cfg.host_url("jellyseerr"), timeout=60)

    if not api.wait_ready("/api/v1/status", cfg.wait, label="Jellyseerr"):
        raise RuntimeError(f"Jellyseerr non raggiungibile sulla porta {cfg.ports['jellyseerr']}")
    ok("Jellyseerr raggiungibile")

    # La API key sta in settings.json; se c'e' la usiamo subito per le chiamate admin.
    own_key = read_jellyseerr_api_key(cfg)
    if own_key:
        api.headers["X-Api-Key"] = own_key

    try:
        public = api.get("/api/v1/settings/public") or {}
    except ApiError:
        public = {}
    if public.get("initialized"):
        ok("Jellyseerr gia' inizializzato")
        authenticate_jellyseerr_admin(cfg, api)
    else:
        initialize_jellyseerr(cfg, api)

    own_key = read_jellyseerr_api_key(cfg) or fetch_jellyseerr_api_key(api) or api.headers.get("X-Api-Key", "")
    if own_key:
        api.headers["X-Api-Key"] = own_key
        ok("API key di Jellyseerr acquisita")

    verify_jellyfin_settings(cfg, api, jellyfin_api_key)
    sync_jellyseerr_libraries(api)

    for kind, path in (("radarr", "/api/v1/settings/radarr"), ("sonarr", "/api/v1/settings/sonarr")):
        configure_jellyseerr_service(cfg, api, kind, path, arr_keys.get(kind, ""))


def read_jellyseerr_api_key(cfg: Config) -> str:
    settings = cfg.config_dir("jellyseerr") / "settings.json"
    if not settings.is_file():
        return ""
    try:
        data = json.loads(settings.read_text(encoding="utf-8", errors="replace"))
    except (json.JSONDecodeError, OSError):
        return ""
    return str(data.get("main", {}).get("apiKey", "") or "")


# Profili preferiti, in ordine: "Any" farebbe scaricare il file più grande
# (tipicamente un REMUX 4K da 60 GB) per ogni richiesta.
PROFILI_PREFERITI = (
    "HD-1080p",
    "HD - 720p/1080p",
    "WEB 1080p",
    "HD-720p",
    "WEB 720p",
    "SD",
)


def scegli_profilo(profili: list) -> dict:
    """Sceglie il profilo di qualità piu' adatto fra quelli disponibili.

    Radarr/Sonarr mettono "Any" per primo: usarlo significa accettare anche i
    REMUX 4K da decine di GB. Si preferisce un 1080p, se esiste.
    """
    if not profili:
        return {}
    per_nome = {str(p.get("name", "")).strip().lower(): p for p in profili if isinstance(p, dict)}
    for preferito in PROFILI_PREFERITI:
        trovato = per_nome.get(preferito.lower())
        if trovato:
            return trovato
    # nessun nome noto: il primo profilo che non sia "Any"
    for p in profili:
        if isinstance(p, dict) and str(p.get("name", "")).strip().lower() != "any":
            return p
    return profili[0]


def profili_disponibili(api: Http, path: str, sonda: dict) -> list:
    """Chiede a Jellyseerr i profili di qualità del servizio (*arr) indicato."""
    try:
        status, body = api.try_post(f"{path}/test", json_body=sonda)
        if status == 200 and isinstance(body, dict):
            return body.get("profiles") or []
    except ApiError:
        pass
    return []


def configure_jellyseerr_service(cfg: Config, api: Http, kind: str, path: str, api_key: str) -> None:
    """Registra Radarr o Sonarr dentro Jellyseerr, scegliendo profilo e root folder."""
    label = kind.capitalize()
    if not api_key:
        warn(f"{label}: API key non disponibile, configurazione saltata")
        return

    try:
        existing = api.get(path) or []
    except ApiError:
        existing = []

    # --- servizio già presente: verifica il profilo di qualità --------------
    configurato = None
    if isinstance(existing, list):
        configurato = next((s for s in existing
                            if isinstance(s, dict) and str(s.get("hostname", "")).strip()), None)
    if configurato is not None:
        nome_attuale = str(configurato.get("activeProfileName") or "").strip()
        if nome_attuale and nome_attuale.lower() != "any":
            ok(f"{label}: già configurato (profilo '{nome_attuale}')")
            return
        # "Any" fa scaricare il file piu' grande disponibile (REMUX 4K da 60 GB):
        # se il servizio offre profili migliori, aggiorna la scelta.
        sonda = dict(configurato)
        sonda.setdefault("apiKey", api_key)
        profili = profili_disponibili(api, path, sonda)
        scelto = scegli_profilo(profili)
        nuovo_nome = str(scelto.get("name", "")).strip()
        if nuovo_nome and nuovo_nome.lower() != (nome_attuale or "any").lower():
            configurato["activeProfileId"] = scelto.get("id", 0)
            configurato["activeProfileName"] = nuovo_nome
            # "id" è read-only nel body secondo il validatore OpenAPI di Seerr:
            # va tolto (l'identificativo è già nel percorso della PUT).
            corpo = {k: v for k, v in configurato.items() if k != "id"}
            api.put(f"{path}/{configurato.get('id')}", json_body=corpo)
            ok(f"{label}: profilo aggiornato da '{nome_attuale or 'Any'}' a '{nuovo_nome}'")
        else:
            ok(f"{label}: già configurato (profilo '{nome_attuale or 'Any'}')")
        return

    probe = {
        "name": label,
        "hostname": kind,
        "port": cfg.ports[kind],
        "apiKey": api_key,
        "useSsl": False,
        "baseUrl": "",
        "activeProfileId": 0,
        "activeProfileName": "",
        "activeDirectory": "",
        "tags": [],
        "isDefault": True,
        "is4k": False,
        "syncEnabled": True,
        "preventSearch": False,
    }
    if kind == "radarr":
        probe["minimumAvailability"] = "released"
    else:
        probe["activeAnimeProfileId"] = 0
        probe["activeAnimeDirectory"] = ""
        probe["enableSeasonFolders"] = True

    # L'endpoint /test restituisce profili e root folder disponibili sul servizio.
    profiles, root_folders = [], []
    try:
        status, body = api.try_post(f"{path}/test", json_body=probe)
        if status == 200 and isinstance(body, dict):
            profiles = body.get("profiles") or []
            root_folders = body.get("rootFolders") or []
        else:
            warn(f"{label}: test di connessione non superato -> {validation_errors(body)}")
    except ApiError as exc:
        warn(f"{label}: test non eseguibile ({exc.status})")

    if profiles:
        profile = scegli_profilo(profiles)
        probe["activeProfileId"] = profile.get("id", 0)
        probe["activeProfileName"] = profile.get("name", "")
        nomi = ", ".join(str(p.get("name")) for p in profiles[:6] if isinstance(p, dict))
        info(f"{label}: profili disponibili -> {nomi}")
    else:
        warn(f"{label}: nessun profilo di qualità rilevato, uso il primo disponibile")
    if root_folders:
        probe["activeDirectory"] = root_folders[0].get("path", "")

    try:
        api.post(path, json_body=probe)
        ok(f"{label}: aggiunto (profilo '{probe['activeProfileName']}', cartella '{probe['activeDirectory']}')")
    except ApiError as exc:
        fail(f"{label}: creazione non riuscita ({exc.status}) -> {validation_errors(exc.as_json() or exc.body)}")
        dim(f"Configuralo a mano da Jellyseerr -> Settings -> {label}")


# -----------------------------------------------------------------------------
#  Orchestramento
# -----------------------------------------------------------------------------
PHASES = ("qbittorrent", "radarr", "sonarr", "prowlarr", "jellyfin", "jellyseerr")


def preflight_checks(cfg: Config) -> None:
    """Avvisa sulle incoerenze di configurazione piu' comuni."""
    step("Controlli preliminari")

    if not cfg.vpn_enabled:
        warn("modalita' senza VPN: il traffico torrent esce con l'IP pubblico dell'host.")
        warn("Nessun kill-switch: attiva la VPN con VPN_ENABLED=true se non lo vuoi.")
        if env("VPN_PORT_FORWARDING", "off").lower() in ("on", "1", "true", "yes"):
            warn("VPN_PORT_FORWARDING ignorata: non c'e' un tunnel.")
        if cfg.qbit_password:
            ok("qBittorrent: client configurato con http://qbittorrent:%d" % cfg.ports["qbittorrent"])
        else:
            dim("QBIT_PASSWORD vuota: verra' usata la password temporanea dei log di qBittorrent")
        ok("controlli preliminari completati")
        return

    firewall_ports = {p.strip() for p in env("FIREWALL_INPUT_PORTS", "8080").split(",") if p.strip()}
    webui = str(cfg.ports["qbittorrent"])
    if webui in firewall_ports:
        ok(f"il firewall di Gluetun apre la porta {webui} (WebUI di qBittorrent)")
    else:
        warn(f"FIREWALL_INPUT_PORTS non include la porta {webui} della WebUI di qBittorrent.")
        warn("Radarr e Sonarr non riusciranno a contattare il client di download.")
        dim(f"Aggiungi {webui} a FIREWALL_INPUT_PORTS nel file .env e riavvia gluetun.")

    provider = env("VPN_SERVICE_PROVIDER", "mullvad").strip().lower()
    is_mullvad = provider == "mullvad"

    if not env("WIREGUARD_PRIVATE_KEY") and env("VPN_TYPE", "wireguard") == "wireguard":
        warn("WIREGUARD_PRIVATE_KEY non impostata: la VPN non si connettera'.")
        if is_mullvad:
            dim("Con Mullvad basta: ./scripts/mullvad-setup.sh ~/Scaricati/mullvad-wireguard-config.zip")
        else:
            dim("Vedi docs/04-vpn-gluetun.md per ottenere le chiavi dal tuo provider.")

    if is_mullvad:
        ok("provider VPN: Mullvad (WireGuard)")
        if cfg.vpn_port_forwarding:
            warn("Mullvad non offre il port forwarding: imposta VPN_PORT_FORWARDING=off nel .env.")
        if env("VPN_PORT_FORWARDING_PROVIDER"):
            warn("VPN_PORT_FORWARDING_PROVIDER va lasciato vuoto con Mullvad.")
        if env("WIREGUARD_PUBLIC_KEY") or env("WIREGUARD_ENDPOINT_IP"):
            warn("Con Mullvad lascia vuoti WIREGUARD_PUBLIC_KEY e WIREGUARD_ENDPOINT_IP:")
            dim("Gluetun ricava endpoint e chiave pubblica dall'elenco server ufficiale.")
        if env("SERVER_HOSTNAMES"):
            dim("Nota: fissare SERVER_HOSTNAMES e' rischioso: il server puo' sparire dall'elenco Mullvad.")
    else:
        dim(f"provider VPN: {provider or 'non impostato'}")

    if not cfg.qbit_password:
        dim("QBIT_PASSWORD vuota: verra' usata la password temporanea dei log di qBittorrent")

    if cfg.jellyfin_password in ("", "CambiaQuestaPassword!"):
        warn("JELLYFIN_ADMIN_PASSWORD non personalizzata: cambiala nel file .env.")

    ok("controlli preliminari completati")


def main() -> int:
    global DRY_RUN

    parser = argparse.ArgumentParser(
        description="Configura automaticamente lo stack Hackflix tramite le API dei servizi.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="Esempi:\n"
               "  python3 scripts/bootstrap.py\n"
               "  python3 scripts/bootstrap.py --only=prowlarr,jellyfin\n"
               "  python3 scripts/bootstrap.py --dry-run\n",
    )
    parser.add_argument("--only", default="", help="fasi da eseguire, separate da virgola (default: tutte)")
    parser.add_argument("--skip", default="", help="fasi da saltare, separate da virgola")
    parser.add_argument("--wait", type=int, default=180, help="secondi di attesa per ogni servizio (default: 180)")
    parser.add_argument("--stack-dir", default="",
                        help="directory dello stack (default: rilevata automaticamente)")
    parser.add_argument("--dry-run", action="store_true", help="mostra le operazioni senza eseguirle")
    parser.add_argument("--list", action="store_true", help="elenca le fasi disponibili ed esce")
    parser.add_argument("--reset-qbit-password", action="store_true",
                        help="reimposta la password della WebUI di qBittorrent usando QBIT_PASSWORD dal .env")
    parser.add_argument("--fix-jellyfin-legacy-auth", action="store_true",
                        help="abilita EnableLegacyAuthorization in Jellyfin (client datati come Jellyseerr 2.7.3)")
    parser.add_argument("--reset-jellyfin", action="store_true",
                        help="azzera la configurazione di Jellyfin (utenti/librerie) spostandola in un backup")
    args = parser.parse_args()

    if args.list:
        print("Fasi disponibili (in ordine di esecuzione):")
        for name in PHASES:
            print(f"  - {name}")
        return 0

    DRY_RUN = args.dry_run
    script_parent = Path(__file__).resolve().parent.parent
    stack_dir = resolve_stack_dir(args.stack_dir)
    load_env_file(stack_dir / ".env")
    cfg = Config(stack_dir, args)

    selected = [p.strip().lower() for p in args.only.split(",") if p.strip()] or list(PHASES)
    skipped = {p.strip().lower() for p in args.skip.split(",") if p.strip()}
    unknown = [p for p in selected if p not in PHASES]
    if unknown:
        die(f"fasi sconosciute: {', '.join(unknown)} (usa --list)")
    planned = [p for p in PHASES if p in selected and p not in skipped]

    print(_c("1;36", "\n╔══════════════════════════════════════════════════════════╗"))
    print(_c("1;36", "║   Hackflix - configurazione automatica dello stack       ║"))
    print(_c("1;36", "╚══════════════════════════════════════════════════════════╝"))
    info(f"directory stack : {stack_dir}")
    if stack_dir != script_parent:
        dim(f"stack individuato automaticamente (gli script sono in {script_parent})")
        dim("usa --stack-dir per forzare un percorso diverso")
    info(f"dati            : {cfg.data_root}")
    info(f"media           : {cfg.media_root}")
    info(f"download        : {cfg.downloads_root}")
    info(f"fasi            : {', '.join(planned)}")
    if DRY_RUN:
        warn("modalità dry-run: nessuna modifica verrà scritta")

    preflight_checks(cfg)

    if args.reset_qbit_password:
        return reset_qbit_password(cfg)
    if args.fix_jellyfin_legacy_auth:
        return fix_jellyfin_legacy_auth(cfg)
    if args.reset_jellyfin:
        return reset_jellyfin(cfg)

    results: dict[str, str] = {}
    qbit_password = cfg.qbit_password
    arr_keys: dict[str, str] = {}
    jellyfin_token = ""
    jellyfin_api_key = ""

    # 1. qBittorrent
    if "qbittorrent" in planned:
        try:
            found = step_qbittorrent(cfg)
            if found:
                qbit_password = found
                results["qbittorrent"] = "ok"
            else:
                results["qbittorrent"] = "da completare a mano"
        except ApiError as exc:
            fail(f"qBittorrent: {exc}")
            results["qbittorrent"] = f"errore ({exc.status})"

    # 2-3. Radarr e Sonarr
    for kind in ("radarr", "sonarr"):
        if kind not in planned:
            continue
        try:
            arr_keys[kind] = step_arr(cfg, kind, qbit_password)
            results[kind] = "ok"
        except (ApiError, RuntimeError) as exc:
            fail(f"{kind.capitalize()}: {exc}")
            results[kind] = "errore"

    # Recupera dall'host le API key già generate (utile con --only=prowlarr ecc.)
    for kind, key in api_keys_from_disk(cfg).items():
        arr_keys.setdefault(kind, key)

    # 4. Prowlarr
    if "prowlarr" in planned:
        try:
            step_prowlarr(cfg, arr_keys)
            results["prowlarr"] = "ok"
        except (ApiError, RuntimeError) as exc:
            fail(f"Prowlarr: {exc}")
            results["prowlarr"] = "errore"

    # 5. Jellyfin
    if "jellyfin" in planned:
        try:
            jellyfin_token, jellyfin_api_key = step_jellyfin(cfg)
            results["jellyfin"] = "ok"
        except (ApiError, RuntimeError) as exc:
            fail(f"Jellyfin: {exc}")
            results["jellyfin"] = "errore"

    # 6. Jellyseerr
    if "jellyseerr" in planned:
        try:
            step_jellyseerr(cfg, jellyfin_api_key, arr_keys)
            results["jellyseerr"] = "ok"
        except (ApiError, RuntimeError) as exc:
            fail(f"Jellyseerr: {exc}")
            results["jellyseerr"] = "errore"

    # --- riepilogo ----------------------------------------------------------
    print()
    step("Riepilogo")
    for name in PHASES:
        if name in results:
            state = results[name]
            marker = _c("32", "✔") if state == "ok" else _c("33", "!")
            info(f"{marker} {name:<12} {state}")

    print()
    print("  Prossimi passi:")
    print("    1. Apri Prowlarr e aggiungi i tuoi indexer (verranno sincronizzati):")
    print(f"       http://{cfg.host_ip}:{cfg.ports['prowlarr']}")
    print("    2. Verifica la VPN prima di scaricare:")
    print("       ./scripts/verify-vpn.sh")
    print("    3. Cerca un film su Jellyseerr e premi Richiedi:")
    print(f"       http://{cfg.host_ip}:{cfg.ports['jellyseerr']}")
    print("    4. Guardalo su Jellyfin (o su VLC del Fire TV, vedi docs/06-vlc-fire-tv.md):")
    print(f"       http://{cfg.host_ip}:{cfg.ports['jellyfin']}")
    print()

    failed = [k for k, v in results.items() if v.startswith("errore")]
    return 1 if failed else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print()
        die("interrotto dall'utente", 130)
