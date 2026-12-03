#!/usr/bin/env python3
# =============================================================================
#  Hackflix - "dove sono arrivato?"
#
#  Controlla l'intera catena e mostra una checklist con lo stato di ogni
#  passaggio: container, VPN, qBittorrent, Radarr/Sonarr, Prowlarr, Jellyfin,
#  Jellyseerr. Alla fine dice qual e' il prossimo comando da eseguire.
#
#  E' di SOLA LETTURA: non modifica nulla, apre i database in modalita'
#  read-only e non contatta i servizi se non per i controlli di rete.
#
#     python3 scripts/status.py
#     python3 scripts/status.py --stack-dir /srv/media-stack
# =============================================================================
from __future__ import annotations

import argparse
import glob
import json
import os
import re
import sqlite3
import subprocess
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

import bootstrap  # noqa: E402  (riuso di resolve_stack_dir, Config, colori)

OK = "\u2714"
NO = "\u2718"
MEH = "!"


def c(code: str, text: str) -> str:
    return bootstrap._c(code, text)


class Stato:
    """Raccoglie le voci di una sezione.

    I problemi vengono accumulati ANCHE in una lista condivisa: il riepilogo
    finale deve considerare tutte le sezioni, non solo l'ultima.
    """

    problemi_globali: list[str] = []

    def __init__(self) -> None:
        self.blocchi: list[tuple[str, str, str]] = []   # (esito, titolo, dettaglio)

    def voce(self, esito: str, titolo: str, dettaglio: str = "") -> None:
        self.blocchi.append((esito, titolo, dettaglio))
        if esito == "no":
            Stato.problemi_globali.append(titolo)

    def mostra(self) -> None:
        for esito, titolo, dettaglio in self.blocchi:
            simbolo = {"ok": c("32", OK), "no": c("31", NO), "warn": c("33", MEH),
                       "info": c("2", "-")}[esito]
            print(f"  {simbolo} {titolo}")
            if dettaglio:
                for riga in dettaglio.strip().splitlines():
                    print(f"      {riga}")


def docker(args: list[str], timeout: int = 15) -> str:
    try:
        proc = subprocess.run(["docker", *args], capture_output=True, text=True, timeout=timeout)
        return (proc.stdout or "").strip()
    except Exception:
        return ""


def inspect(campo: str, container: str) -> str:
    return docker(["inspect", "-f", campo, container])


def sqlite_rows(db: Path, sql: str):
    """Esegue una query in sola lettura. Ritorna None se il database non e' leggibile."""
    if not db.is_file():
        return None
    for uri in (f"file:{db}?mode=ro", f"file:{db}?mode=ro&immutable=1"):
        try:
            con = sqlite3.connect(uri, uri=True, timeout=3)
            try:
                return con.execute(sql).fetchall()
            finally:
                con.close()
        except Exception:
            continue
    return None


def primo(*patterns: str) -> Path | None:
    for pattern in patterns:
        trovati = sorted(glob.glob(pattern, recursive=True))
        if trovati:
            return Path(trovati[0])
    return None


def verifica_hash_qbit(valore_config: str, password: str):
    """Verifica offline l'hash PBKDF2 di qBittorrent.

    Formato: "@ByteArray(base64(sale):base64(hash))" con PBKDF2-HMAC-SHA512,
    100000 iterazioni, 64 byte. Ritorna True/False, oppure una stringa di errore.
    """
    import base64
    import hashlib
    import re

    trovato = re.search(r"@ByteArray\(([^:]+):([^)]+)\)", valore_config)
    if not trovato:
        return "formato non riconosciuto"
    try:
        sale = base64.b64decode(trovato.group(1))
        atteso = base64.b64decode(trovato.group(2))
    except Exception as exc:  # base64 non valido
        return f"base64 non valido ({exc})"
    calcolato = hashlib.pbkdf2_hmac("sha512", password.encode("utf-8"), sale,
                                   100_000, dklen=len(atteso) or 64)
    return calcolato == atteso


def leggi_conf(path: Path) -> dict:
    valori: dict[str, str] = {}
    if not path.is_file():
        return valori
    for riga in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if "=" in riga and not riga.strip().startswith(("#", "[")):
            chiave, valore = riga.split("=", 1)
            valori[chiave.strip()] = valore.strip()
    return valori


def main() -> int:
    parser = argparse.ArgumentParser(description="Mostra lo stato di avanzamento dello stack Hackflix.")
    parser.add_argument("--stack-dir", default="", help="directory dello stack (default: rilevata)")
    args = parser.parse_args()

    stack = bootstrap.resolve_stack_dir(args.stack_dir)
    bootstrap.load_env_file(stack / ".env")
    cfg = bootstrap.Config(stack, argparse.Namespace(wait=10))
    data = cfg.data_root

    print()
    print(c("1;36", "=" * 68))
    print(c("1;36", "  HACKFLIX - stato di avanzamento"))
    print(c("1;36", "=" * 68))
    print(f"  stack: {stack}")
    print(f"  IP   : {cfg.host_ip}    (porte: jellyseerr {cfg.ports['jellyseerr']}, jellyfin {cfg.ports['jellyfin']})")
    print()

    accesso_docker = subprocess.run(["docker", "info"], capture_output=True).returncode == 0

    st = Stato()

    # ------------------------------------------------------------------ 1. container
    print(c("1", "1. Container"))
    if not accesso_docker:
        print(f"  {c('33', MEH)} non riesco a parlare con Docker: i controlli su container e VPN")
        print("      non sono disponibili. Abilita l'accesso senza sudo con:")
        print("        sudo usermod -aG docker $USER && newgrp docker")
        print("      (poi esci e rientra nella sessione). Proseguo con i controlli sui file.")
    attesi = ["gluetun", "qbittorrent", "prowlarr", "radarr", "sonarr", "jellyfin", "jellyseerr", "flaresolverr"]
    stato_servizi: dict[str, str] = {}
    for nome in (attesi if accesso_docker else []):
        stato = inspect("{{.State.Status}}", nome)
        salute = inspect('{{if .State.Health}}{{.State.Health.Status}}{{else}}-{{end}}', nome)
        if not stato:
            stato_servizi[nome] = "assente"
            st.voce("no", f"{nome}: container assente", "avvia lo stack: cd %s && docker compose up -d" % stack)
        elif stato != "running" or salute == "unhealthy":
            stato_servizi[nome] = f"{stato}/{salute}"
            st.voce("no", f"{nome}: {stato} (health: {salute})",
                    f"controlla: docker compose logs --tail=50 {nome}")
        else:
            stato_servizi[nome] = "ok"
            st.voce("ok", f"{nome}: running (health: {salute})")
    st.mostra()

    # ------------------------------------------------------------------ 2. VPN
    print()
    print(c("1", "2. VPN (kill-switch)"))
    st = Stato()
    if not accesso_docker:
        st.voce("info", "controlli VPN saltati (Docker non accessibile)",
                "verifica manuale: ./scripts/verify-vpn.sh")
    elif stato_servizi.get("gluetun") == "ok":
        netmode = inspect("{{.HostConfig.NetworkMode}}", "qbittorrent")
        gluetun_id = inspect("{{.Id}}", "gluetun")
        if netmode == f"container:{gluetun_id}":
            st.voce("ok", "qBittorrent condivide la rete di Gluetun (kill-switch attivo)")
        else:
            st.voce("no", f"qBittorrent NON e' nel namespace di Gluetun (network_mode={netmode})",
                    "controlla docker-compose.yml: network_mode: service:gluetun")
        chiave = bootstrap.env("WIREGUARD_PRIVATE_KEY")
        st.voce("ok" if chiave else "no",
                "chiave WireGuard presente nel .env" if chiave else "chiave WireGuard MANCANTE nel .env",
                "" if chiave else "importala: ./scripts/mullvad-setup.sh ~/Downloads")
        ip_container = docker(["exec", "gluetun", "sh", "-c",
                               "wget -qO- -T 8 https://api.ipify.org 2>/dev/null"], timeout=25)
        ip_host = ""
        try:
            import urllib.request
            ip_host = urllib.request.urlopen("https://api.ipify.org", timeout=10).read().decode().strip()
        except Exception:
            pass
        if ip_container and ip_host and ip_container != ip_host:
            st.voce("ok", f"nessun leak: IP tunnel {ip_container} (host {ip_host})")
        elif ip_container and ip_container == ip_host:
            st.voce("no", f"LEAK: l'IP del tunnel coincide con quello di casa ({ip_container})")
        else:
            st.voce("warn", "IP del tunnel non verificabile ora",
                    "riprova: ./scripts/verify-vpn.sh")
    else:
        st.voce("warn", "Gluetun non e' attivo: salto i controlli VPN",
                "diagnostica: ./scripts/diagnose-gluetun.sh")
    st.mostra()

    # ------------------------------------------------------------------ 3. qBittorrent
    print()
    print(c("1", "3. qBittorrent (cartelle di download)"))
    st = Stato()
    qb_conf = primo(str(data / "qbittorrent" / "qBittorrent" / "qBittorrent.conf"),
                    str(data / "qbittorrent" / "**" / "qBittorrent.conf"))
    conf = leggi_conf(qb_conf) if qb_conf else {}
    save = conf.get("Session\\DefaultSavePath") or conf.get("Downloads\\SavePath") or ""
    temp = conf.get("Session\\TempPath") or conf.get("Downloads\\TempPath") or ""
    atteso_save = cfg.complete_path.rstrip("/") + "/"
    if not conf:
        st.voce("warn", "configurazione di qBittorrent non trovata (container mai avviato?)")
    elif save.rstrip("/") == cfg.complete_path.rstrip("/"):
        st.voce("ok", f"cartella di download corretta: {save}")
    else:
        st.voce("no", f"cartella di download ERRATA: {save or '(vuota)'} (attesa {atteso_save})",
                "i file finirebbero DENTRO il container e Radarr non li importerebbe mai.\n"
                "Correggi con: python3 scripts/bootstrap.py --only=qbittorrent")
    if temp and temp.rstrip("/") != cfg.incomplete_path.rstrip("/"):
        st.voce("warn", f"cartella dei download incompleti: {temp} (attesa {cfg.incomplete_path}/)")
    elif temp:
        st.voce("ok", f"cartella dei download incompleti: {temp}")
    password_env = bootstrap.env("QBIT_PASSWORD")
    if not password_env:
        st.voce("no", "QBIT_PASSWORD vuota nel file .env",
                "impostala e rilancia: python3 scripts/bootstrap.py --reset-qbit-password")
    elif conf.get("WebUI\\Password_PBKDF2"):
        # Verifica OFFLINE: ricalcola il PBKDF2 con il sale salvato e confronta.
        esito = verifica_hash_qbit(conf.get("WebUI\\Password_PBKDF2"), password_env)
        if esito is True:
            st.voce("ok", "la password nel .env corrisponde a quella di qBittorrent")
        elif esito is False:
            st.voce("no", "la password nel .env NON corrisponde a quella di qBittorrent",
                    "Correggi con: python3 scripts/bootstrap.py --reset-qbit-password")
        else:
            st.voce("warn", f"hash della password non leggibile ({esito})")
    else:
        st.voce("warn", "qBittorrent non ha una password configurata",
                "impostala con: python3 scripts/bootstrap.py --reset-qbit-password")
    if conf.get("WebUI\\Username") and conf.get("WebUI\\Username") != bootstrap.env("QBIT_USERNAME", "admin"):
        st.voce("warn", f"utente WebUI '{conf.get('WebUI\\Username')}' diverso da QBIT_USERNAME "
                        f"'{bootstrap.env('QBIT_USERNAME', 'admin')}'")
    st.mostra()

    # ------------------------------------------------------------------ 4-5. Radarr / Sonarr / Prowlarr
    for servizio, percorso_atteso in (("radarr", cfg.movies_path), ("sonarr", cfg.tv_path)):
        print()
        print(c("1", f"4. {servizio.capitalize()}"))
        st = Stato()
        db = primo(str(data / servizio / f"{servizio}.db"), str(data / servizio / "**" / f"{servizio}.db"))
        root = sqlite_rows(db, "SELECT Path FROM RootFolders") if db else None
        client = sqlite_rows(db, "SELECT Name, Implementation FROM DownloadClients") if db else None
        api_key = ((primo(str(data / servizio / "config.xml")) or Path("/dev/null")).is_file()
                   and _api_key(data / servizio / "config.xml"))
        if root is None:
            st.voce("warn", f"{servizio}: database non leggibile (servizio mai avviato?)")
        elif not root:
            st.voce("no", "root folder non configurata",
                    f"attesa: {percorso_atteso}\nCorreggi con: python3 scripts/bootstrap.py --only={servizio}")
        elif str(root[0][0]).rstrip("/") == percorso_atteso.rstrip("/"):
            st.voce("ok", f"root folder: {root[0][0]}")
        else:
            st.voce("warn", f"root folder: {root[0][0]} (attesa {percorso_atteso})")
        if client:
            st.voce("ok", "client di download: " + ", ".join(f"{n} ({i})" for n, i in client))
        elif client is not None:
            st.voce("no", "nessun client di download configurato",
                    f"Correggi con: python3 scripts/bootstrap.py --only={servizio}")
        st.voce("ok" if api_key else "warn", "API key presente in config.xml" if api_key else "API key non leggibile")
        st.mostra()

    print()
    print(c("1", "5. Prowlarr (indexer)"))
    st = Stato()
    db = primo(str(data / "prowlarr" / "prowlarr.db"), str(data / "prowlarr" / "**" / "prowlarr.db"))
    apps = sqlite_rows(db, "SELECT Name FROM Applications") if db else None
    indexers = sqlite_rows(db, "SELECT Name FROM Indexers") if db else None
    if apps is None:
        st.voce("warn", "database di Prowlarr non leggibile (servizio mai avviato?)")
    else:
        mancanti = {"Radarr", "Sonarr"} - {a[0] for a in apps}
        if mancanti:
            st.voce("no", f"applicazioni collegate: {[a[0] for a in apps] or 'nessuna'} (mancano {sorted(mancanti)})",
                    "Correggi con: python3 scripts/bootstrap.py --only=prowlarr")
        else:
            st.voce("ok", f"applicazioni collegate: {', '.join(a[0] for a in apps)}")
    righe_proxy = sqlite_rows(db, "SELECT Name, Tags FROM IndexerProxies") if db else None
    if righe_proxy:
        nome_proxy, tags_proxy = righe_proxy[0][0], (righe_proxy[0][1] or "")
        has_tag = any(c.isdigit() for c in str(tags_proxy))
        if has_tag:
            st.voce("ok", f"proxy FlareSolverr configurato con tag ({tags_proxy})")
        else:
            st.voce("no", "proxy FlareSolverr SENZA tag: non verra' mai usato",
                    "In Prowlarr il proxy si applica solo agli indexer con lo stesso tag.\n"
                    "Correggi con: python3 scripts/bootstrap.py --only=prowlarr\n"
                    "Poi assegna il tag 'flaresolverr' anche all'indexer (Indexers -> Tags).")
    else:
        st.voce("info", "proxy FlareSolverr non configurato (serve solo per tracker Cloudflare)")
    if indexers is not None:
        if indexers:
            st.voce("ok", f"indexer configurati: {len(indexers)} ({', '.join(i[0] for i in indexers[:4])}"
                          + ("…" if len(indexers) > 4 else "") + ")")
        else:
            st.voce("no", "NESSUN indexer configurato: senza indexer non si scarica nulla",
                    f"E' l'unico passaggio manuale: apri http://{cfg.host_ip}:{cfg.ports['prowlarr']}\n"
                    "Indexers -> Add Indexer -> inserisci il tuo tracker -> Save\n"
                    "Verranno sincronizzati automaticamente a Radarr e Sonarr.")
    st.mostra()

    # ------------------------------------------------------------------ 6. Jellyfin
    print()
    print(c("1", "6. Jellyfin"))
    st = Stato()
    system_xml = primo(str(data / "jellyfin" / "system.xml"), str(data / "jellyfin" / "config" / "system.xml"))
    wizard = None
    if system_xml:
        testo = system_xml.read_text(encoding="utf-8", errors="replace")
        wizard = re.search(r"<IsStartupWizardCompleted>\s*([a-zA-Z]+)", testo)
        wizard = wizard.group(1).lower() == "true" if wizard else None
    if wizard is None:
        st.voce("warn", "procedura guidata: stato non rilevabile (Jellyfin mai avviato?)")
    elif wizard:
        st.voce("ok", "procedura guidata completata")
    else:
        st.voce("no", "procedura guidata NON completata",
                "puoi completarla dallo script: python3 scripts/bootstrap.py --only=jellyfin")

    jf_db = primo(str(data / "jellyfin" / "**" / "jellyfin.db"))
    utenti = sqlite_rows(jf_db, "SELECT Username FROM Users") if jf_db else None
    if utenti:
        nomi = [u[0] for u in utenti]
        st.voce("ok", f"utenti: {', '.join(nomi)}")
        utente_env = bootstrap.env("JELLYFIN_ADMIN_USER", "admin")
        if utente_env not in nomi:
            st.voce("no", f"JELLYFIN_ADMIN_USER='{utente_env}' non esiste in Jellyfin (utenti reali: {', '.join(nomi)})",
                    f"Correggi il .env:  JELLYFIN_ADMIN_USER={nomi[0]}\n"
                    "e assicurati che JELLYFIN_ADMIN_PASSWORD sia la password di quell'utente.\n"
                    "Senza questo, bootstrap.py non puo' creare librerie ne' inizializzare Jellyseerr.")
    elif utenti is not None:
        st.voce("warn", "nessun utente Jellyfin (procedura guidata da completare)")

    # Prova di login dal vivo: distingue "password errata" da "header legacy"
    utente = bootstrap.env("JELLYFIN_ADMIN_USER", "admin")
    password = bootstrap.env("JELLYFIN_ADMIN_PASSWORD", "")
    if password:
        try:
            client = bootstrap.JellyfinClient(cfg.host_url("jellyfin"))
            dati = client.authenticate(utente, password)
            nome = (dati.get("User") or {}).get("Name", utente)
            st.voce("ok", f"login Jellyfin riuscito come '{nome}'")
        except Exception as exc:  # ApiError o errore di rete
            stato = getattr(exc, "status", 0)
            causa = bootstrap.classifica_errore_login_jellyfin(stato)
            if causa == "legacy":
                st.voce("no", f"Jellyfin rifiuta l'header legacy (HTTP {stato})",
                        "usa JELLYSEERR_IMAGE=ghcr.io/seerr-team/seerr (già impostata) oppure\n"
                        "python3 scripts/bootstrap.py --fix-jellyfin-legacy-auth")
            elif causa == "credenziali":
                st.voce("no", f"password di '{utente}' ERRATA (HTTP {stato})",
                        "JELLYFIN_ADMIN_PASSWORD nel .env non è la password dell'utente Jellyfin.\n"
                        "Opzioni: reimpostarla dal web (login -> Password dimenticata), oppure\n"
                        "azzerare Jellyfin (non hai librerie né cronologia):\n"
                        "  python3 scripts/bootstrap.py --reset-jellyfin")
            else:
                st.voce("warn", f"login non verificabile ora ({exc})")
    else:
        st.voce("warn", "JELLYFIN_ADMIN_PASSWORD vuota nel .env: salto la prova di login")

    righe_lib = sqlite_rows(jf_db, "SELECT Name FROM BaseItems WHERE Type LIKE '%CollectionFolder%'") if jf_db else None
    librerie = sorted(r[0] for r in righe_lib if r[0] and not str(r[0]).startswith(".")) if righe_lib else []
    if librerie:
        st.voce("ok", f"librerie: {', '.join(librerie)}")
    else:
        st.voce("no", "nessuna libreria multimediale configurata",
                "Correggi con: python3 scripts/bootstrap.py --only=jellyfin")
    st.mostra()

    # ------------------------------------------------------------------ 7. Jellyseerr
    print()
    print(c("1", "7. Jellyseerr (interfaccia di richieste)"))
    st = Stato()
    settings_file = data / "jellyseerr" / "settings.json"
    if not settings_file.is_file():
        st.voce("no", "mai inizializzato (settings.json assente)",
                "Correggi con: python3 scripts/bootstrap.py --only=jellyseerr")
    else:
        try:
            impostazioni = json.loads(settings_file.read_text(encoding="utf-8", errors="replace"))
        except json.JSONDecodeError:
            impostazioni = {}
        pubblici = impostazioni.get("public", {})
        jf = impostazioni.get("jellyfin", {})
        if pubblici.get("initialized"):
            st.voce("ok", "inizializzato")
        else:
            st.voce("no", "NON inizializzato",
                    "Correggi con: python3 scripts/bootstrap.py --only=jellyseerr")
        if jf.get("apiKey"):
            st.voce("ok", f"Jellyfin collegato ({jf.get('ip')}:{jf.get('port')}, API key presente)")
        else:
            st.voce("no", "Jellyfin non collegato (manca la API key)",
                    "Correggi con: python3 scripts/bootstrap.py --only=jellyseerr")
        for chiave, etichetta in (("radarr", "Radarr"), ("sonarr", "Sonarr")):
            voci = impostazioni.get(chiave) or []
            if voci:
                st.voce("ok", f"{etichetta}: configurato ({len(voci)} server)")
            else:
                st.voce("no", f"{etichetta}: non configurato in Jellyseerr",
                        "Correggi con: python3 scripts/bootstrap.py --only=jellyseerr")
    st.mostra()

    # ------------------------------------------------------------------ 8. prossimo passo
    print()
    print(c("1", "8. Prossimo passo consigliato"))
    problemi = list(Stato.problemi_globali)
    print()
    if any("indexer" in t.lower() for t in problemi):
        print(f"  → Aggiungi un indexer in Prowlarr:  http://{cfg.host_ip}:{cfg.ports['prowlarr']}")
    elif problemi:
        print("  → Esegui il wiring automatico:  python3 scripts/bootstrap.py")
    else:
        print("  → Tutto configurato. Prova una richiesta:")
        print(f"    http://{cfg.host_ip}:{cfg.ports['jellyseerr']}  ->  cerca un film  ->  Richiedi")
        print(f"    Poi guardalo su Jellyfin: http://{cfg.host_ip}:{cfg.ports['jellyfin']}")
    print()
    print(c("2", "  Dettagli e diagnosi: docs/00-guida-completa.md | ./scripts/healthcheck.sh"))
    print()
    return 0


def _api_key(config_xml: Path) -> bool:
    try:
        import xml.etree.ElementTree as ET
        return bool((ET.parse(config_xml).getroot().findtext("ApiKey") or "").strip())
    except Exception:
        return False


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
