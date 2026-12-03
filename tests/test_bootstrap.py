#!/usr/bin/env python3
# =============================================================================
#  Hackflix - test unitari degli script
#
#  Verificano la logica "pura" (parsing .env, costruzione dei payload, percorsi)
#  senza bisogno di Docker o di servizi attivi.
#
#     python3 -m unittest discover -s tests -v
#     make test
# =============================================================================
from __future__ import annotations

import contextlib
import importlib.util
import io
import http.server
import threading
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
import urllib.parse
from argparse import Namespace
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "bootstrap.py"

spec = importlib.util.spec_from_file_location("hackflix_bootstrap", SCRIPT)
bootstrap = importlib.util.module_from_spec(spec)
sys.modules["hackflix_bootstrap"] = bootstrap
spec.loader.exec_module(bootstrap)


def make_config(tmpdir: Path, **env_overrides) -> "bootstrap.Config":
    base_env = {
        "HOST_IP": "192.168.1.50",
        "DATA_ROOT": "./data",
        "MEDIA_ROOT": "./media",
        "DOWNLOADS_ROOT": "./downloads",
        "QBIT_WEBUI_PORT": "8080",
        "RADARR_PORT": "7878",
        "SONARR_PORT": "8989",
        "PROWLARR_PORT": "9696",
        "JELLYFIN_PORT": "8096",
        "JELLYSEERR_PORT": "5055",
        "QBIT_USERNAME": "admin",
        "QBIT_PASSWORD": "segretissima",
        "JELLYFIN_ADMIN_USER": "admin",
        "JELLYFIN_ADMIN_PASSWORD": "password-jellyfin",
    }
    base_env.update(env_overrides)
    with mock.patch.dict(os.environ, base_env, clear=True):
        cfg = bootstrap.Config(tmpdir, Namespace(wait=5))
        # copia i valori: dopo il context manager os.environ viene ripristinato
        return cfg


class TestEnvParsing(unittest.TestCase):
    def test_load_env_file_gestisce_commenti_virgolette_e_spazi(self):
        with tempfile.TemporaryDirectory() as tmp:
            env_file = Path(tmp) / ".env"
            env_file.write_text(
                "# commento\n"
                "\n"
                "HACKFLIX_TEST_SEMPLICE=valore\n"
                "HACKFLIX_TEST_VIRGOLETTE=\"con spazi\"\n"
                "HACKFLIX_TEST_APICI='apici singoli'\n"
                "  HACKFLIX_TEST_INDENTATO = valore-indentato  \n"
                "riga-non-valida-senza-uguale\n"
                "HACKFLIX_TEST_VUOTO=\n",
                encoding="utf-8",
            )
            keys = [k for k in os.environ if k.startswith("HACKFLIX_TEST_")]
            for key in keys:
                del os.environ[key]

            bootstrap.load_env_file(env_file)

            self.assertEqual(os.environ.get("HACKFLIX_TEST_SEMPLICE"), "valore")
            self.assertEqual(os.environ.get("HACKFLIX_TEST_VIRGOLETTE"), "con spazi")
            self.assertEqual(os.environ.get("HACKFLIX_TEST_APICI"), "apici singoli")
            self.assertEqual(os.environ.get("HACKFLIX_TEST_INDENTATO"), "valore-indentato")
            self.assertEqual(os.environ.get("HACKFLIX_TEST_VUOTO"), "")

            for key in [k for k in os.environ if k.startswith("HACKFLIX_TEST_")]:
                del os.environ[key]

    def test_load_env_file_non_sovrascrive_ambiente_esistente(self):
        with tempfile.TemporaryDirectory() as tmp:
            env_file = Path(tmp) / ".env"
            env_file.write_text("HACKFLIX_TEST_PRECEDENZA=da-file\n", encoding="utf-8")
            with mock.patch.dict(os.environ, {"HACKFLIX_TEST_PRECEDENZA": "da-ambiente"}):
                bootstrap.load_env_file(env_file)
                self.assertEqual(os.environ["HACKFLIX_TEST_PRECEDENZA"], "da-ambiente")

    def test_load_env_file_inesistente_non_esplode(self):
        bootstrap.load_env_file(Path("/percorso/che/non/esiste/.env"))


class TestSetField(unittest.TestCase):
    def test_imposta_il_campo_per_nome(self):
        payload = {"fields": [{"name": "host", "value": ""}, {"name": "port", "value": 0}]}
        self.assertTrue(bootstrap.set_field(payload, "host", "gluetun"))
        self.assertEqual(payload["fields"][0]["value"], "gluetun")

    def test_accetta_una_lista_di_nomi_alternativi(self):
        payload = {"fields": [{"name": "tvCategory", "value": ""}]}
        self.assertTrue(bootstrap.set_field(payload, ("movieCategory", "tvCategory"), "sonarr"))
        self.assertEqual(payload["fields"][0]["value"], "sonarr")

    def test_ritorna_false_se_il_campo_non_esiste(self):
        payload = {"fields": [{"name": "host", "value": ""}]}
        self.assertFalse(bootstrap.set_field(payload, "inesistente", "x"))

    def test_payload_senza_fields(self):
        self.assertFalse(bootstrap.set_field({}, "host", "x"))


class TestValidationErrors(unittest.TestCase):
    def test_lista_di_errori(self):
        body = [{"errorMessage": "Unable to connect to qBittorrent"}, {"errorMessage": "Host non valido"}]
        self.assertEqual(
            bootstrap.validation_errors(body),
            "Unable to connect to qBittorrent; Host non valido",
        )

    def test_oggetto_con_message(self):
        self.assertEqual(bootstrap.validation_errors({"message": "non autorizzato"}), "non autorizzato")

    def test_stringa_semplice(self):
        self.assertEqual(bootstrap.validation_errors("errore generico"), "errore generico")


class TestConfig(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.stack = Path(self.tmp.name)
        self.cfg = make_config(self.stack)

    def tearDown(self):
        self.tmp.cleanup()

    def test_percorsi_interni_ai_container(self):
        self.assertEqual(self.cfg.movies_path, "/data/media/movies")
        self.assertEqual(self.cfg.tv_path, "/data/media/tv")
        self.assertEqual(self.cfg.complete_path, "/data/downloads/complete")
        self.assertEqual(self.cfg.incomplete_path, "/data/downloads/incomplete")
        self.assertEqual(self.cfg.torrents_path, "/data/downloads/torrents")

    def test_qbittorrent_e_raggiungibile_solo_tramite_gluetun(self):
        # qBittorrent condivide il namespace di rete di Gluetun: l'hostname
        # interno deve essere "gluetun", non "qbittorrent".
        self.assertEqual(self.cfg.internal["qbittorrent"], "http://gluetun:8080")
        self.assertEqual(self.cfg.internal["radarr"], "http://radarr:7878")
        self.assertEqual(self.cfg.internal["sonarr"], "http://sonarr:8989")
        self.assertEqual(self.cfg.internal["jellyfin"], "http://jellyfin:8096")
        self.assertEqual(self.cfg.internal["flaresolverr"], "http://flaresolverr:8191")

    def test_url_host_per_le_interfacce_web(self):
        self.assertEqual(self.cfg.host_url("radarr"), "http://127.0.0.1:7878")
        self.assertEqual(self.cfg.host_url("jellyseerr"), "http://127.0.0.1:5055")

    def test_risoluzione_percorsi_relativi(self):
        self.assertEqual(self.cfg.data_root, (self.stack / "data").resolve())
        self.assertEqual(self.cfg.media_root, (self.stack / "media").resolve())

    def test_percorsi_assoluti_rispettati(self):
        cfg = make_config(self.stack, MEDIA_ROOT="/mnt/pool/media")
        self.assertEqual(cfg.media_root, Path("/mnt/pool/media"))

    def test_port_forwarding_flag(self):
        self.assertFalse(make_config(self.stack).vpn_port_forwarding)
        self.assertTrue(make_config(self.stack, VPN_PORT_FORWARDING="on").vpn_port_forwarding)

    def test_credenziali_lette_dall_ambiente(self):
        self.assertEqual(self.cfg.qbit_password, "segretissima")
        self.assertEqual(self.cfg.jellyfin_password, "password-jellyfin")


class TestDryRun(unittest.TestCase):
    def setUp(self):
        self._original = bootstrap.DRY_RUN
        bootstrap.DRY_RUN = True

    def tearDown(self):
        bootstrap.DRY_RUN = self._original

    def test_dry_run_non_esegue_scritture(self):
        api = bootstrap.Http("http://127.0.0.1:9999")
        with contextlib.redirect_stdout(io.StringIO()):
            status, body = api.request("POST", "/qualcosa", json_body={"a": 1})
        self.assertEqual(status, 200)
        self.assertEqual(body, b"")

    def test_dry_run_con_try_post(self):
        api = bootstrap.Http("http://127.0.0.1:9999")
        with contextlib.redirect_stdout(io.StringIO()):
            status, body = api.try_post("/api/v3/downloadclient/test", json_body={"x": 1})
        self.assertEqual(status, 200)


class TestApiKeyReading(unittest.TestCase):
    def test_legge_api_key_da_config_xml(self):
        with tempfile.TemporaryDirectory() as tmp:
            service_dir = Path(tmp)
            (service_dir / "config.xml").write_text(
                '<?xml version="1.0" encoding="utf-8"?>\n'
                "<Config>\n"
                "  <BindAddress>*</BindAddress>\n"
                "  <Port>7878</Port>\n"
                "  <ApiKey>a1b2c3d4e5f6478899aabbccddeeff00</ApiKey>\n"
                "</Config>\n",
                encoding="utf-8",
            )
            key = bootstrap.read_api_key(service_dir, timeout=2)
            self.assertEqual(key, "a1b2c3d4e5f6478899aabbccddeeff00")

    def test_legge_api_key_di_jellyseerr(self):
        with tempfile.TemporaryDirectory() as tmp:
            stack = Path(tmp)
            cfg = make_config(stack)
            config_dir = cfg.config_dir("jellyseerr")
            config_dir.mkdir(parents=True)
            (config_dir / "settings.json").write_text(
                json.dumps({"main": {"apiKey": "chiave-jellyseerr", "applicationTitle": "Hackflix"}}),
                encoding="utf-8",
            )
            self.assertEqual(bootstrap.read_jellyseerr_api_key(cfg), "chiave-jellyseerr")

    def test_jellyseerr_senza_settings_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = make_config(Path(tmp))
            self.assertEqual(bootstrap.read_jellyseerr_api_key(cfg), "")


class TestComposeCoerenza(unittest.TestCase):
    """Controlli di coerenza tra docker-compose.yml e bootstrap.py."""

    @classmethod
    def setUpClass(cls):
        try:
            import yaml  # type: ignore
        except ImportError:
            raise unittest.SkipTest("PyYAML non installato")
        cls.compose = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))

    # --- helper: risolve le interpolazioni ${VAR:-default} del compose --------
    @staticmethod
    def _expand(valore: str) -> str:
        import re
        def sostituisci(match):
            return match.group(1) if match.group(1) is not None else "PARAM"
        return re.sub(r"\$\{[A-Za-z_][A-Za-z0-9_]*:?-?([^}]*)\}", sostituisci, str(valore))

    @classmethod
    def _percorso_container(cls, volume: str) -> str:
        parti = cls._expand(volume).split(":")
        if len(parti) > 1 and parti[-1] in ("ro", "rw", "z", "Z", "cached", "delegated", "consistent"):
            parti = parti[:-1]
        return parti[-1] if len(parti) > 1 else ""

    @classmethod
    def _porta_host(cls, mapping) -> tuple[str, str] | None:
        testo = cls._expand(mapping)
        proto = "udp" if testo.endswith("/udp") else "tcp"
        parti = testo.split("/")[0].split(":")
        if len(parti) < 2:
            return None
        host = parti[-2]
        return (host, proto) if host.isdigit() else None

    # --- test ----------------------------------------------------------------
    def test_tutti_i_servizi_attesi_esistono(self):
        attesi = {"gluetun", "qbittorrent", "prowlarr", "radarr", "sonarr",
                  "jellyfin", "jellyseerr", "flaresolverr"}
        self.assertEqual(set(self.compose["services"]), attesi)

    def test_qbittorrent_usa_la_rete_di_gluetun(self):
        self.assertEqual(
            self.compose["services"]["qbittorrent"]["network_mode"], "service:gluetun"
        )

    def test_qbittorrent_dipende_da_gluetun_sano(self):
        depends = self.compose["services"]["qbittorrent"]["depends_on"]
        self.assertEqual(depends["gluetun"]["condition"], "service_healthy")

    def test_flaresolverr_non_pubblica_porte(self):
        self.assertNotIn("ports", self.compose["services"]["flaresolverr"])

    def test_permessi_e_fuso_orario_su_tutti_i_servizi(self):
        for nome, servizio in self.compose["services"].items():
            if nome == "flaresolverr":
                continue
            env = servizio.get("environment") or {}
            for chiave in ("PUID", "PGID", "TZ"):
                self.assertIn(chiave, env, f"{nome} non definisce {chiave}")

    def test_gli_arr_vedono_media_e_download_negli_stessi_percorsi(self):
        for nome in ("radarr", "sonarr", "qbittorrent"):
            volumi = self.compose["services"][nome]["volumes"]
            targets = {self._percorso_container(v) for v in volumi}
            self.assertIn("/data/media", targets, f"{nome} non monta /data/media")
            self.assertIn("/data/downloads", targets, f"{nome} non monta /data/downloads")

    def test_jellyfin_monta_la_libreria(self):
        volumi = self.compose["services"]["jellyfin"]["volumes"]
        targets = {self._percorso_container(v) for v in volumi}
        self.assertIn("/data/media", targets)

    def test_port_forwarding_di_qbittorrent_esposto_da_gluetun(self):
        porte = {self._porta_host(p) for p in self.compose["services"]["gluetun"]["ports"]}
        self.assertIn(("8080", "tcp"), porte)
        self.assertIn(("6881", "tcp"), porte)
        self.assertIn(("6881", "udp"), porte)

    def test_firewall_di_gluetun_apre_la_webui_di_qbittorrent(self):
        env = self.compose["services"]["gluetun"]["environment"]
        self.assertIn("8080", str(env["FIREWALL_INPUT_PORTS"]))
        self.assertIn("FIREWALL_OUTBOUND_SUBNETS", env)

    def test_porte_host_non_in_conflitto(self):
        assegnate = {}
        for nome, servizio in self.compose["services"].items():
            for mapping in servizio.get("ports", []) or []:
                chiave = self._porta_host(mapping)
                if chiave is None:
                    continue  # valore parametrico senza default numerico
                self.assertNotIn(
                    chiave, assegnate,
                    f"porta {chiave} pubblica sia da {assegnate.get(chiave)} sia da {nome}",
                )
                assegnate[chiave] = nome

    def test_il_compose_non_usa_la_chiave_version(self):
        self.assertNotIn("version", self.compose)


class TestReadmeEDocs(unittest.TestCase):
    @staticmethod
    def _slug(titolo: str) -> str:
        """Riproduce la generazione degli anchor di GitHub."""
        import re
        s = titolo.strip().lower()
        s = re.sub(r"[^\w\s-]", "", s)
        return s.strip().replace(" ", "-")

    @classmethod
    def _anchor_validi(cls, file_md: Path) -> set:
        import re
        anchor = set()
        for riga in file_md.read_text(encoding="utf-8").splitlines():
            if riga.startswith("#"):
                anchor.add(cls._slug(riga.lstrip("#")))
        return anchor

    def test_ogni_documento_citato_dal_readme_esiste(self):
        import re
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        for percorso in re.findall(r"\]\((docs/[^)#]+)", readme):
            self.assertTrue((ROOT / percorso).is_file(), f"documento mancante: {percorso}")

    def test_tutti_i_link_interni_risolvono_file_e_anchor(self):
        import re
        for sorgente in [ROOT / "README.md", *sorted((ROOT / "docs").glob("*.md"))]:
            testo = sorgente.read_text(encoding="utf-8")
            for destinazione, ancora in re.findall(r"\]\(([^)\s#]+\.md)(?:#([^)\s]+))?\)", testo):
                target = (sorgente.parent / destinazione).resolve()
                self.assertTrue(target.is_file(), f"{sorgente.name}: file mancante {destinazione}")
                if ancora:
                    self.assertIn(
                        ancora, self._anchor_validi(target),
                        f"{sorgente.name}: anchor inesistente '{ancora}' in {destinazione}",
                    )

    def test_i_documenti_esistono(self):
        attesi = [
            "00-guida-completa.md",
            "01-prerequisiti.md", "02-installazione.md", "03-configurazione-servizi.md",
            "04-vpn-gluetun.md", "05-storage-hardlink.md", "06-vlc-fire-tv.md",
            "07-operazioni-manutenzione.md", "08-sicurezza-legale.md",
        ]
        for nome in attesi:
            self.assertTrue((ROOT / "docs" / nome).is_file(), f"manca docs/{nome}")

    def test_scripts_eseguibili_e_presenti(self):
        for nome in ("install.sh", "verify-vpn.sh", "healthcheck.sh", "backup.sh",
                     "update.sh", "bootstrap.py", "mullvad-setup.sh", "diagnose-gluetun.sh",
                     "status.py", "install-service.sh"):
            self.assertTrue((ROOT / "scripts" / nome).is_file(), f"manca scripts/{nome}")
        self.assertTrue((ROOT / "get.sh").is_file(), "manca get.sh")


class TestMullvadSetup(unittest.TestCase):
    """Test di comportamento di scripts/mullvad-setup.sh (senza Docker)."""

    SCRIPT = ROOT / "scripts" / "mullvad-setup.sh"
    CHIAVE = "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA="

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.env_file = self.dir / ".env"
        # .env minimale con le variabili che lo script deve modificare
        self.env_file.write_text(
            "PUID=1000\n"
            "PGID=1000\n"
            "TZ=Europe/Rome\n"
            "VPN_SERVICE_PROVIDER=mullvad\n"
            "VPN_TYPE=wireguard\n"
            "WIREGUARD_PRIVATE_KEY=\n"
            "WIREGUARD_ADDRESSES=\n"
            "WIREGUARD_PUBLIC_KEY=chiave-vecchia\n"
            "WIREGUARD_ENDPOINT_IP=1.2.3.4\n"
            "SERVER_COUNTRIES=Sweden\n"
            "SERVER_CITIES=\n"
            "VPN_PORT_FORWARDING=on\n",
            encoding="utf-8",
        )

    def tearDown(self):
        self.tmp.cleanup()

    # -- helper ---------------------------------------------------------------
    def _run(self, *args, expect_ok=True):
        proc = subprocess.run(
            ["bash", str(self.SCRIPT), *args, "--env", str(self.env_file)],
            capture_output=True, text=True, timeout=60,
        )
        if expect_ok:
            self.assertEqual(proc.returncode, 0, f"stdout={proc.stdout}\nstderr={proc.stderr}")
        return proc

    def _env(self) -> dict:
        out = {}
        for line in self.env_file.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.strip().startswith("#"):
                key, value = line.split("=", 1)
                out[key.strip()] = value
        return out

    def _scrivi_json(self, address="10.64.222.21/32,fc00:bbbb:bbbb:bbbb::1/128") -> Path:
        path = self.dir / "mullvad-se-sto-wg-001.json"
        path.write_text(json.dumps({
            "PrivateKey": self.CHIAVE,
            "Address": address,
            "DNS": "10.64.0.1",
            "Endpoint": "193.138.218.190:51820",
        }), encoding="utf-8")
        return path

    # -- test -----------------------------------------------------------------
    def test_importa_json_e_scrive_i_valori_attesi(self):
        cfg = self._scrivi_json()
        proc = self._run(str(cfg))
        env = self._env()

        self.assertEqual(env["WIREGUARD_PRIVATE_KEY"], self.CHIAVE)
        # solo l'IPv4 viene usato
        self.assertEqual(env["WIREGUARD_ADDRESSES"], "10.64.222.21/32")
        self.assertEqual(env["VPN_SERVICE_PROVIDER"], "mullvad")
        self.assertEqual(env["VPN_TYPE"], "wireguard")
        # con Mullvad questi campi devono essere svuotati...
        self.assertEqual(env["WIREGUARD_PUBLIC_KEY"], "")
        self.assertEqual(env["WIREGUARD_ENDPOINT_IP"], "")
        # ...e il port forwarding disattivato
        self.assertEqual(env["VPN_PORT_FORWARDING"], "off")
        # le altre variabili restano intatte
        self.assertEqual(env["PUID"], "1000")
        self.assertEqual(env["SERVER_COUNTRIES"], "Sweden")
        # la chiave privata non compare in chiaro nell'output
        self.assertNotIn(self.CHIAVE, proc.stdout)

    def test_keep_ipv6_include_anche_ipv6(self):
        cfg = self._scrivi_json()
        self._run(str(cfg), "--keep-ipv6")
        self.assertEqual(
            self._env()["WIREGUARD_ADDRESSES"],
            "10.64.222.21/32,fc00:bbbb:bbbb:bbbb::1/128",
        )

    def test_dry_run_non_modifica_il_file(self):
        cfg = self._scrivi_json()
        originale = self.env_file.read_text(encoding="utf-8")
        proc = self._run(str(cfg), "--dry-run")
        self.assertEqual(self.env_file.read_text(encoding="utf-8"), originale)
        self.assertIn("[dry-run]", proc.stdout)

    def test_legge_anche_il_formato_conf(self):
        cfg = self.dir / "wg0.conf"
        cfg.write_text(
            "[Interface]\n"
            f"PrivateKey = {self.CHIAVE}\n"
            "Address = 10.67.0.5/32\n"
            "DNS = 10.64.0.1\n",
            encoding="utf-8",
        )
        self._run(str(cfg))
        env = self._env()
        self.assertEqual(env["WIREGUARD_PRIVATE_KEY"], self.CHIAVE)
        self.assertEqual(env["WIREGUARD_ADDRESSES"], "10.67.0.5/32")

    def test_citta_paese_e_owned_only(self):
        cfg = self._scrivi_json()
        self._run(str(cfg), "--cities", "Stockholm", "--countries", "Sweden,Germany", "--owned-only")
        env = self._env()
        self.assertEqual(env["SERVER_CITIES"], "Stockholm")
        self.assertEqual(env["SERVER_COUNTRIES"], "Sweden,Germany")
        self.assertEqual(env["OWNED_ONLY"], "yes")

    def test_crea_backup_con_permessi_ristretti(self):
        cfg = self._scrivi_json()
        self._run(str(cfg))
        backups = list(self.dir.glob(".env.bak-*"))
        self.assertEqual(len(backups), 1, "deve creare esattamente un backup")
        self.assertEqual(backups[0].stat().st_mode & 0o777, 0o600,
                         "il backup contiene la chiave VPN: permessi 600")
        self.assertEqual(self.env_file.stat().st_mode & 0o777, 0o600)

    def test_file_senza_chiave_fallisce(self):
        cfg = self.dir / "brutto.txt"
        cfg.write_text("ciao", encoding="utf-8")
        proc = self._run(str(cfg), expect_ok=False)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("PrivateKey", proc.stderr + proc.stdout)

    def test_chiave_malformata_fallisce(self):
        cfg = self._scrivi_json()
        cfg.write_text(cfg.read_text().replace(self.CHIAVE, "troppo-corta"), encoding="utf-8")
        proc = self._run(str(cfg), expect_ok=False)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("formato", proc.stderr + proc.stdout)
        # il file .env non deve essere toccato
        self.assertEqual(self._env()["WIREGUARD_PRIVATE_KEY"], "")

    def test_env_mancante_fallisce_con_istruzione(self):
        self.env_file.unlink()
        cfg = self._scrivi_json()
        proc = self._run(str(cfg), expect_ok=False)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("install.sh", proc.stderr + proc.stdout)

    def test_lo_script_e_eseguibile(self):
        self.assertTrue(os.access(self.SCRIPT, os.X_OK), "scripts/mullvad-setup.sh deve essere eseguibile")


class TestMullvadSetupFileDiscovery(unittest.TestCase):
    """Ricerca del file di configurazione e robustezza della scrittura."""

    SCRIPT = ROOT / "scripts" / "mullvad-setup.sh"
    CHIAVE = "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA="

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.home = self.dir / "home"
        (self.home / "Downloads").mkdir(parents=True)
        self.env_file = self.dir / ".env"
        self.env_file.write_text("VPN_SERVICE_PROVIDER=mullvad\nWIREGUARD_PRIVATE_KEY=\n"
                                 "WIREGUARD_ADDRESSES=\nVPN_PORT_FORWARDING=on\n", encoding="utf-8")
        self.json_cfg = self.home / "Downloads" / "mullvad-se-sto-wg-001.json"
        self.json_cfg.write_text(json.dumps({
            "PrivateKey": self.CHIAVE, "Address": "10.64.222.21/32"}), encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def _run(self, *args, expect_ok=True):
        env = dict(os.environ, HOME=str(self.home))
        proc = subprocess.run(
            ["bash", str(self.SCRIPT), *args, "--env", str(self.env_file)],
            capture_output=True, text=True, timeout=60, env=env,
        )
        if expect_ok:
            self.assertEqual(proc.returncode, 0, f"stdout={proc.stdout}\nstderr={proc.stderr}")
        return proc

    def test_accetta_una_directory_come_argomento(self):
        proc = self._run(str(self.home / "Downloads"))
        self.assertIn("directory indicata", proc.stdout)
        self.assertIn(self.CHIAVE, self.env_file.read_text(encoding="utf-8"))

    def test_file_mancante_suggerisce_i_candidati_trovati(self):
        proc = self._run(str(self.home / "Scaricati" / "mullvad-wireguard-config.zip"), expect_ok=False)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("file non trovato", proc.stderr)
        # deve proporre il file realmente presente in ~/Downloads
        self.assertIn(str(self.json_cfg), proc.stderr + proc.stdout)

    def test_interruzione_non_lascia_il_file_a_meta(self):
        import shlex
        originale = self.env_file.read_text(encoding="utf-8")
        # head chiude la pipe: il processo riceve SIGPIPE durante l'output
        comando = (
            f"bash {shlex.quote(str(self.SCRIPT))} {shlex.quote(str(self.json_cfg))} "
            f"--env {shlex.quote(str(self.env_file))} 2>/dev/null | head -1"
        )
        subprocess.run(["bash", "-c", comando], capture_output=True, text=True, timeout=60)
        contenuto = self.env_file.read_text(encoding="utf-8")
        if self.CHIAVE in contenuto:
            # scrittura arrivata a termine: deve essere coerente in ogni parte
            self.assertIn("VPN_SERVICE_PROVIDER=mullvad", contenuto)
            self.assertIn("WIREGUARD_ADDRESSES=10.64.222.21/32", contenuto)
            self.assertIn("VPN_PORT_FORWARDING=off", contenuto)
        else:
            self.assertEqual(contenuto, originale, "il file e' stato modificato solo in parte")


class TestInstallScript(unittest.TestCase):
    """Test di scripts/install.sh (eseguito sempre in --dry-run: nessun effetto)."""

    SCRIPT = ROOT / "scripts" / "install.sh"

    def _run(self, *args, sudo_env=True, extra_env=None):
        env = dict(os.environ)
        if sudo_env:
            # simula l'invocazione con sudo: SUDO_UID/SUDO_GID devono essere
            # l'utente reale del processo. Con un uid fisso (es. 1000) il chown
            # renderebbe il .env (mode 600) illeggibile su un runner con uid
            # diverso, facendo fallire i test in CI.
            env.update({"SUDO_UID": str(os.getuid()), "SUDO_GID": str(os.getgid()),
                        "SUDO_USER": "tester"})
        if extra_env:
            env.update(extra_env)
        return subprocess.run(
            ["bash", str(self.SCRIPT), *args], capture_output=True, text=True, timeout=120, env=env,
        )

    @unittest.skipUnless(shutil.which("docker"), "docker non installato: preflight non superabile")
    def test_usa_sudo_uid_e_non_root_per_puid_pgid(self):
        """Con sudo, id -u sarebbe 0: deve invece usare l'utente che ha invocato sudo."""
        with tempfile.TemporaryDirectory() as tmp:
            proc = self._run("--target", str(Path(tmp) / "stack"), "--dry-run")
            self.assertIn(f"PUID:PGID           : {os.getuid()}:{os.getgid()}", proc.stdout)

    @unittest.skipUnless(shutil.which("docker"), "docker non installato: preflight non superabile")
    def test_avvisa_se_il_env_esistente_ha_puid_zero(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "stack"
            target.mkdir()
            (target / ".env").write_text("PUID=0\nPGID=0\nTZ=Europe/Rome\n", encoding="utf-8")
            proc = self._run("--target", str(target), "--dry-run")
            self.assertIn("PUID=0", proc.stderr)
            # avviso e suggerimento devono stare insieme, sullo stesso stream
            self.assertIn(f"--puid {os.getuid()} --pgid {os.getgid()}", proc.stderr)

    @unittest.skipUnless(shutil.which("docker"), "docker non installato: preflight non superabile")
    def test_dry_run_non_crea_nulla(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "stack"
            self._run("--target", str(target), "--dry-run")
            self.assertFalse(target.exists(), "il dry-run non deve creare directory")

    def test_esiste_ed_e_eseguibile(self):
        self.assertTrue(self.SCRIPT.is_file())
        self.assertTrue(os.access(self.SCRIPT, os.X_OK), "scripts/install.sh deve essere eseguibile")


class TestResolveStackDir(unittest.TestCase):
    """Verifica resolve_stack_dir: gli script devono trovare lo stack anche se
    vengono lanciati dalla copia nel repository invece che da /srv/media-stack."""

    @staticmethod
    def _resolve(preferito: str, *candidati: str) -> str:
        script = (
            f'source "{ROOT}/scripts/lib/common.sh" >/dev/null 2>&1; '
            f'resolve_stack_dir {shlex.quote(preferito)} '
            + " ".join(shlex.quote(c) for c in candidati)
        )
        proc = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30)
        return proc.stdout.strip()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.repo = self.base / "repo"          # solo docker-compose.yml (come il repository)
        self.deploy = self.base / "deploy"      # stack completo (come /srv/media-stack)
        for d in (self.repo, self.deploy):
            d.mkdir(parents=True)
            (d / "docker-compose.yml").write_text("services: {}\n", encoding="utf-8")
        (self.deploy / ".env").write_text("PUID=1000\n", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_preferisce_la_cartella_dello_script_se_ha_un_env(self):
        self.assertEqual(self._resolve(str(self.deploy), str(self.repo)), str(self.deploy))

    def test_ripiega_su_un_altro_candidato_con_env(self):
        # tipico: script nel repository (senza .env), stack in /srv
        self.assertEqual(self._resolve(str(self.repo), str(self.deploy)), str(self.deploy))

    def test_ignora_directory_senza_env(self):
        vuota = self.base / "vuota"
        vuota.mkdir()
        (vuota / "docker-compose.yml").write_text("services: {}\n", encoding="utf-8")
        self.assertEqual(self._resolve(str(vuota)), str(vuota))

    def test_ritorna_il_preferito_se_non_ce_null_altro(self):
        self.assertEqual(self._resolve(str(self.repo)), str(self.repo))


class TestInstallAggiornamento(unittest.TestCase):
    """Verifica che install.sh aggiorni l'infrastruttura senza toccare la config."""

    SCRIPT = ROOT / "scripts" / "install.sh"

    @unittest.skipUnless(shutil.which("docker"), "docker non installato: preflight non superabile")
    def test_aggiorna_il_compose_conservando_un_backup_e_il_env(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "stack"
            target.mkdir()
            # compose "vecchio" con una personalizzazione locale
            compose_originale = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
            (target / "docker-compose.yml").write_text(
                compose_originale.replace("name: mediastack", "name: personalizzato"),
                encoding="utf-8",
            )
            (target / ".env").write_text("PUID=4242\nPGID=4242\n", encoding="utf-8")

            # nessun --puid/--pgid: il .env non deve essere toccato
            proc = subprocess.run(
                ["bash", str(self.SCRIPT), "--target", str(target)],
                capture_output=True, text=True, timeout=180,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

            # il compose e' stato aggiornato...
            aggiornato = (target / "docker-compose.yml").read_text(encoding="utf-8")
            self.assertIn("name: mediastack", aggiornato)
            # ...la versione precedente e' conservata...
            backup = target / "docker-compose.yml.bak"
            self.assertTrue(backup.is_file(), "deve conservare la versione precedente")
            self.assertIn("personalizzato", backup.read_text(encoding="utf-8"))
            # ...e il .env non e' stato toccato
            self.assertEqual((target / ".env").read_text(encoding="utf-8"), "PUID=4242\nPGID=4242\n")
            # lo script avvisa delle personalizzazioni tramite override
            self.assertIn("docker-compose.override.yml", proc.stdout + proc.stderr)

    @unittest.skipUnless(shutil.which("docker"), "docker non installato: preflight non superabile")
    def test_puid_esplicito_aggiorna_il_env_esistente(self):
        """E' il percorso documentato per correggere un .env creato con sudo."""
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "stack"
            target.mkdir()
            (target / "docker-compose.yml").write_text("services: {}\n", encoding="utf-8")
            (target / ".env").write_text("PUID=0\nPGID=0\n", encoding="utf-8")

            # L'uid deve essere quello reale del processo: con un valore fisso
            # (es. 1000) il chown renderebbe il .env (mode 600) illeggibile su
            # un runner con uid diverso, facendo fallire i test in CI.
            uid, gid = str(os.getuid()), str(os.getgid())
            proc = subprocess.run(
                ["bash", str(self.SCRIPT), "--target", str(target),
                 "--puid", uid, "--pgid", gid],
                capture_output=True, text=True, timeout=180,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            contenuto = (target / ".env").read_text(encoding="utf-8")
            self.assertEqual(contenuto, f"PUID={uid}\nPGID={gid}\n")


class TestDiagnoseGluetun(unittest.TestCase):
    """Esegue la diagnosi con un 'docker' finto: nessun demone richiesto.

    Riproduce il caso reale in cui il container e' stato creato da una directory
    senza .env (quindi con WIREGUARD_PRIVATE_KEY vuota) mentre lo stack in uso
    ha la chiave corretta.
    """

    SCRIPT = ROOT / "scripts" / "diagnose-gluetun.sh"
    CHIAVE = "6Kz7YMqJd0FvEXAMPLEKEY0000000000000000000q2A="

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        # stack "vero": compose + .env con la chiave
        self.stack = self.base / "media-stack"
        self.stack.mkdir()
        shutil.copy(ROOT / "docker-compose.yml", self.stack / "docker-compose.yml")
        (self.stack / ".env").write_text(
            "PUID=1000\nPGID=1000\nVPN_SERVICE_PROVIDER=mullvad\nVPN_TYPE=wireguard\n"
            f"WIREGUARD_PRIVATE_KEY={self.CHIAVE}\nWIREGUARD_ADDRESSES=10.74.36.184/32\n",
            encoding="utf-8",
        )
        # directory "trappola": compose senza .env (come il repository)
        self.repo = self.base / "repo"
        self.repo.mkdir()
        shutil.copy(ROOT / "docker-compose.yml", self.repo / "docker-compose.yml")

        # file di test leggibili e scrivibili da chiunque: lo stub "docker" gira
        # come lo stesso utente, ma su un runner con umask diverso i file del
        # backup possono risultare illeggibili. Rende il test deterministico.
        for f in (self.stack / "docker-compose.yml", self.stack / ".env"):
            f.chmod(0o644)

        # log finti: Gluetun rifiuta la configurazione
        self.logs = self.base / "logs.txt"
        self.logs.write_text(
            "2026-09-12T17:13:14+02:00 ERROR VPN settings: Wireguard settings: private key is not set\n"
            "2026-09-12T17:13:14+02:00 INFO Shutdown successful\n",
            encoding="utf-8",
        )
        self._crea_docker_finto()

    def tearDown(self):
        self.tmp.cleanup()

    def _crea_docker_finto(self):
        """Un 'docker' che risponde a inspect/logs e delega 'compose' al vero CLI."""
        stub = self.base / "bin" / "docker"
        stub.parent.mkdir()
        stub.write_text(f"""#!/usr/bin/env bash
case "$1" in
  compose) exec /usr/bin/docker "$@" ;;
  inspect)
    if [[ "${{2:-}}" == "-f" ]]; then
      case "$3" in
        *State.Status*)        echo "restarting" ;;
        *Created*)             echo "2026-09-12T15:13:12Z" ;;
        *project.working_dir*) echo "{self.repo}" ;;
        *config_files*)        echo "{self.repo}/docker-compose.yml" ;;
        *State.Health*)        echo "unhealthy" ;;
        *ExitCode*)            echo "1" ;;
        *RestartCount*)        echo "6" ;;
        *StartedAt*)           echo "2026-09-12T15:13:12Z" ;;
        *NetworkMode*)         echo "mediastack" ;;
        *Config.Env*)
          # il container NON ha la chiave: e' il caso da diagnosticare
          printf 'PATH=/usr/bin\nVPN_SERVICE_PROVIDER=mullvad\nWIREGUARD_ADDRESSES=10.74.36.184/32\n'
          ;;
        *) echo "" ;;
      esac
      exit 0
    fi
    exit 0 ;;
  logs)  cat "{self.logs}" ;;
  exec)  exit 1 ;;
esac
exit 0
""", encoding="utf-8")
        stub.chmod(0o755)

    def _diagnosi(self, cwd: Path, home: Path | None = None):
        env = dict(os.environ)
        env["PATH"] = f"{self.base / 'bin'}:{env['PATH']}"
        env["NO_COLOR"] = "1"
        if home is not None:
            env["HOME"] = str(home)
        return subprocess.run(
            ["bash", str(self.SCRIPT)],
            capture_output=True, text=True, timeout=120, cwd=str(cwd), env=env,
        )

    def test_rileva_il_container_creato_senza_la_chiave(self):
        proc = self._diagnosi(self.stack)
        out = proc.stdout + proc.stderr
        # la diagnosi deve mostrare sia il valore reso da Compose sia quello nel container
        self.assertIn("***mascherata***", out)
        self.assertIn("VUOTO: ecco perche' Gluetun si ferma", out)
        # e indicare la contraddizione con la directory sbagliata
        self.assertIn("contraddizione", out)
        self.assertIn(str(self.repo), out)
        # con il comando esatto, eseguito dalla directory giusta
        self.assertIn(f"cd {self.stack} && docker compose up -d --force-recreate", out)

    def test_rileva_la_directory_trappola(self):
        """Lanciato dal repository (compose senza .env) deve avvisare.

        L'avviso scatta quando lo stack vero e' un'altra directory: qui lo si
        costruisce in una HOME temporanea (~/media-stack), cosi' il test non
        dipende dal fatto che /srv/media-stack esista o meno sulla macchina
        (in CI non esiste).
        """
        home = self.base / "home"
        stack = home / "media-stack"
        stack.mkdir(parents=True)
        shutil.copy(ROOT / "docker-compose.yml", stack / "docker-compose.yml")
        (stack / ".env").write_text("PUID=1000\nPGID=1000\nVPN_ENABLED=true\n", encoding="utf-8")

        proc = self._diagnosi(self.repo, home=home)
        out = proc.stdout + proc.stderr
        self.assertIn("NON un .env", out)


class TestBootstrapStackDir(unittest.TestCase):
    """bootstrap.py deve trovare lo stack anche se lanciato dal repository."""

    def test_percorso_esplicito_ha_la_precedenza(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(bootstrap.resolve_stack_dir(tmp), Path(tmp).resolve())

    def test_rileva_la_directory_dello_stack(self):
        script_parent = ROOT
        atteso = script_parent
        if (Path("/srv/media-stack/.env").is_file()
                and (Path("/srv/media-stack/docker-compose.yml").is_file())):
            atteso = Path("/srv/media-stack")
        self.assertEqual(bootstrap.resolve_stack_dir(""), atteso)

    def test_la_directory_scelta_contiene_un_env_o_e_quella_degli_script(self):
        scelta = bootstrap.resolve_stack_dir("")
        self.assertTrue(
            (scelta / "docker-compose.yml").is_file() or scelta == ROOT,
            f"directory inattesa: {scelta}",
        )


# =============================================================================
#  Server HTTP finti: permettono di testare i client senza servizi reali.
# =============================================================================
class _ServerFinto:
    def __init__(self, handler):
        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self) -> str:
        self.thread.start()
        return f"http://127.0.0.1:{self.httpd.server_address[1]}"

    def __exit__(self, *exc):
        self.httpd.shutdown()
        self.httpd.server_close()
        return False


class _HandlerQbittorrent(http.server.BaseHTTPRequestHandler):
    richieste: list = []

    def log_message(self, *args):
        pass

    def _rispondi(self, codice, corpo=b"", extra=None):
        self.send_response(codice)
        for chiave, valore in (extra or {}).items():
            self.send_header(chiave, valore)
        self.send_header("Content-Length", str(len(corpo)))
        self.end_headers()
        if corpo:
            self.wfile.write(corpo)

    def do_GET(self):
        _HandlerQbittorrent.richieste.append(("GET", self.path, ""))
        if self.path.startswith("/api/v2/app/version"):
            # qBittorrent risponde 403 se non sei autenticato: era la causa del
            # fallimento dello step prima della correzione.
            self._rispondi(403, b"Forbidden")
        elif self.path.startswith("/api/v2/app/preferences"):
            corpo = json.dumps({
                "save_path": "/downloads/",
                "temp_path_enabled": False,
                "temp_path": "/downloads/incomplete",
                "scan_dirs": {},
            }).encode()
            self._rispondi(200, corpo, {"Content-Type": "application/json"})
        else:
            self._rispondi(404)

    def do_POST(self):
        lunghezza = int(self.headers.get("Content-Length") or 0)
        corpo = self.rfile.read(lunghezza).decode("utf-8", "replace")
        _HandlerQbittorrent.richieste.append(("POST", self.path, corpo))
        if self.path.startswith("/api/v2/auth/login"):
            # come qBittorrent >= 5: 204 senza corpo quando le credenziali sono giuste
            self._rispondi(204, b"", {"Set-Cookie": "SID=abc; path=/"})
        elif self.path.startswith("/api/v2/app/setPreferences"):
            self._rispondi(200, b"")
        else:
            self._rispondi(404)


class _HandlerJellyfin(http.server.BaseHTTPRequestHandler):
    """Finto Jellyfin con autorizzazione legacy DISATTIVATA (come Jellyfin 12).

    Il token viene accettato solo dentro l'header Authorization, scheme
    MediaBrowser: X-Emby-Token viene ignorato e la richiesta riceve 401.
    """

    intestazioni: list = []
    richieste: list = []
    richieste_protette: list = []

    def log_message(self, *args):
        pass

    def _token_valido(self) -> bool:
        # confronto tutto in minuscolo (il valore del token è TOKEN-123)
        auth = (self.headers.get("Authorization") or "").lower()
        return auth.startswith("mediabrowser") and 'token="token-123"' in auth

    def do_GET(self):
        _HandlerJellyfin.intestazioni.append({k.lower(): v for k, v in self.headers.items()})
        _HandlerJellyfin.richieste_protette.append(self.path)
        if not self._token_valido():
            self.send_response(401)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        risposta = json.dumps([{"Name": "Film"}, {"Name": "Serie TV"}]).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(risposta)))
        self.end_headers()
        self.wfile.write(risposta)

    def do_POST(self):
        lunghezza = int(self.headers.get("Content-Length") or 0)
        corpo = self.rfile.read(lunghezza).decode("utf-8", "replace")
        _HandlerJellyfin.richieste.append(self.path)
        _HandlerJellyfin.intestazioni.append({k.lower(): v for k, v in self.headers.items()})
        if self.path.startswith("/Users/AuthenticateByName"):
            try:
                dati = json.loads(corpo)
            except json.JSONDecodeError:
                dati = {}
            # solo la variante "Password" funziona: verifica il fallback
            if dati.get("Pw"):
                self.send_response(401)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            risposta = json.dumps({"AccessToken": "TOKEN-123",
                                   "User": {"Name": "tuoutente", "Id": "abc"}}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(risposta)))
            self.end_headers()
            self.wfile.write(risposta)
        else:
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()


class TestClientQbittorrent(unittest.TestCase):
    """Regressione: lo step non deve interrompersi sul 403 di /app/version."""

    def setUp(self):
        _HandlerQbittorrent.richieste = []
        self.tmp = tempfile.TemporaryDirectory()
        self.stack = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_login_e_applicazione_delle_cartelle(self):
        with _ServerFinto(_HandlerQbittorrent) as url:
            porta = url.rsplit(":", 1)[1]
            cfg = make_config(self.stack, QBIT_WEBUI_PORT=porta, QBIT_PASSWORD="segretissima")
            esito = bootstrap.step_qbittorrent(cfg)

        self.assertEqual(esito, "segretissima", "lo step deve completarsi nonostante il 403 iniziale")

        percorsi = [r[1] for r in _HandlerQbittorrent.richieste]
        self.assertIn("/api/v2/auth/login", percorsi, "deve fare il login")
        self.assertIn("/api/v2/app/version", percorsi, "la versione viene letta (dopo il login)")

        setpref = [urllib.parse.unquote_plus(c) for m, p, c in _HandlerQbittorrent.richieste
                   if m == "POST" and p.startswith("/api/v2/app/setPreferences")]
        self.assertTrue(setpref, "deve applicare le preferenze")
        self.assertIn('"save_path": "/data/downloads/complete"', setpref[0],
                      "la cartella di download deve essere quella interna allo stack")
        self.assertIn('"temp_path": "/data/downloads/incomplete"', setpref[0])
        self.assertIn('"scan_dirs": {"/data/downloads/torrents": 1}', setpref[0])

    def test_la_versione_non_viene_letta_prima_del_login(self):
        with _ServerFinto(_HandlerQbittorrent) as url:
            porta = url.rsplit(":", 1)[1]
            cfg = make_config(self.stack, QBIT_WEBUI_PORT=porta, QBIT_PASSWORD="segretissima")
            bootstrap.step_qbittorrent(cfg)
        sequenza = [(m, p) for m, p, _ in _HandlerQbittorrent.richieste]
        if ("GET", "/api/v2/app/version") in sequenza:
            posizione_versione = sequenza.index(("GET", "/api/v2/app/version"))
            posizione_login = sequenza.index(("POST", "/api/v2/auth/login"))
            # l'unica GET alla versione prima del login è quella di attesa,
            # che deve tollerare il 403 (non sollevare)
            self.assertLessEqual(posizione_versione, posizione_login)


class TestClientJellyfin(unittest.TestCase):
    """Regressione: il login deve tollerare le varianti di header e di campo."""

    def setUp(self):
        _HandlerJellyfin.intestazioni = []
        _HandlerJellyfin.richieste = []

    def test_autenticazione_con_fallback_sul_nome_del_campo(self):
        with _ServerFinto(_HandlerJellyfin) as url:
            client = bootstrap.JellyfinClient(url)
            risultato = client.authenticate("tuoutente", "password-giusta")

        self.assertEqual(risultato.get("AccessToken"), "TOKEN-123")
        # entrambe le varianti provate, la seconda va a buon fine
        self.assertEqual(_HandlerJellyfin.richieste.count("/Users/AuthenticateByName"), 2)
        # vengono inviati entrambi i nomi dell'header di autorizzazione
        intestazioni = _HandlerJellyfin.intestazioni[0]
        self.assertIn("authorization", intestazioni)
        self.assertIn("x-emby-authorization", intestazioni)
        # il token viene usato per le chiamate successive
        self.assertEqual(client.headers.get("X-Emby-Token"), "TOKEN-123")


class TestRecuperoQbittorrent(unittest.TestCase):
    """Il reset della password rimuove solo le righe di autenticazione."""

    def test_rimuove_solo_le_credenziali_e_conserva_il_resto(self):
        with tempfile.TemporaryDirectory() as tmp:
            conf = Path(tmp) / "qBittorrent.conf"
            conf.write_text(
                "[Preferences]\n"
                "WebUI\\Address=*\n"
                'WebUI\\Password_PBKDF2="@ByteArray(abc:def)"\n'
                "WebUI\\Username=mio-utente\n"
                "WebUI\\MaxAuthenticationFailCount=5\n"
                "WebUI\\BanDuration=3600\n"
                "Session\\DefaultSavePath=/downloads/\n"
                "WebUI\\ServerDomains=*\n",
                encoding="utf-8",
            )
            rimosse, backup = bootstrap.rimuovi_credenziali_qbit(conf)
            contenuto = conf.read_text(encoding="utf-8")

            self.assertEqual(rimosse, 4)
            self.assertTrue(backup.is_file(), "deve creare un backup prima di modificare")
            self.assertIn("Password_PBKDF2", backup.read_text(encoding="utf-8"))
            # credenziali e contatori di ban rimossi
            for chiave in ("Password_PBKDF2", "WebUI\\Username=", "MaxAuthenticationFailCount", "BanDuration"):
                self.assertNotIn(chiave, contenuto, f"{chiave} doveva essere rimosso")
            # il resto della configurazione resta intatto
            self.assertIn("WebUI\\Address=*", contenuto)
            self.assertIn("Session\\DefaultSavePath=/downloads/", contenuto)
            self.assertIn("WebUI\\ServerDomains=*", contenuto)

    def test_rimozione_idempotente(self):
        with tempfile.TemporaryDirectory() as tmp:
            conf = Path(tmp) / "qBittorrent.conf"
            conf.write_text("[Preferences]\nWebUI\\Address=*\n", encoding="utf-8")
            rimosse, _ = bootstrap.rimuovi_credenziali_qbit(conf)
            self.assertEqual(rimosse, 0)


class _HandlerArr(http.server.BaseHTTPRequestHandler):
    """Finto Radarr: il client qBittorrent esiste con una password vecchia."""

    richieste: list = []

    def log_message(self, *args):
        pass

    def _json(self, codice, dati):
        corpo = json.dumps(dati).encode()
        self.send_response(codice)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(corpo)))
        self.end_headers()
        self.wfile.write(corpo)

    def do_GET(self):
        _HandlerArr.richieste.append(("GET", self.path, ""))
        if self.path.startswith("/api/v3/downloadclient/schema"):
            self._json(200, [{"implementation": "QBittorrent", "name": "qBittorrent",
                              "fields": [{"name": "host", "value": "vecchio-host"},
                                         {"name": "port", "value": 9999},
                                         {"name": "password", "value": "password-vecchia"},
                                         {"name": "movieCategory", "value": ""}]}])
        elif self.path.startswith("/api/v3/downloadclient"):
            self._json(200, [{"id": 7, "name": "qBittorrent", "implementation": "QBittorrent",
                              "fields": [{"name": "host", "value": "vecchio-host"},
                                         {"name": "port", "value": 9999},
                                         {"name": "password", "value": "password-vecchia"},
                                         {"name": "movieCategory", "value": "radarr"}]}])
        else:
            self._json(200, [])

    def do_PUT(self):
        lunghezza = int(self.headers.get("Content-Length") or 0)
        corpo = self.rfile.read(lunghezza).decode()
        _HandlerArr.richieste.append(("PUT", self.path, corpo))
        self._json(200, {})

    def do_POST(self):
        lunghezza = int(self.headers.get("Content-Length") or 0)
        corpo = self.rfile.read(lunghezza).decode()
        _HandlerArr.richieste.append(("POST", self.path, corpo))
        self._json(200, {})


class TestAllineamentoClient(unittest.TestCase):
    """Se la password di qBittorrent cambia, il client negli *arr va aggiornato."""

    def test_aggiorna_host_porta_e_password_del_client_esistente(self):
        _HandlerArr.richieste = []
        with _ServerFinto(_HandlerArr) as url:
            porta = url.rsplit(":", 1)[1]
            cfg = make_config(Path(tempfile.gettempdir()),
                              QBIT_WEBUI_PORT=porta, QBIT_PASSWORD="password-nuova")
            api = bootstrap.Http(url, headers={"X-Api-Key": "chiave"})
            esito = bootstrap.ensure_download_client(api, cfg, "radarr", "password-nuova")

        self.assertTrue(esito)
        put = [c for m, p, c in _HandlerArr.richieste if m == "PUT"]
        self.assertTrue(put, "deve aggiornare il client con una PUT")
        aggiornato = json.loads(put[0])
        campi = {f["name"]: f["value"] for f in aggiornato["fields"]}
        self.assertEqual(campi["password"], "password-nuova")
        self.assertEqual(campi["host"], "gluetun")
        self.assertEqual(campi["port"], int(porta))

    def test_non_tocca_nulla_se_e_gia_allineato(self):
        _HandlerArr.richieste = []

        class HandlerAllineato(_HandlerArr):
            def do_GET(self):
                if self.path.startswith("/api/v3/downloadclient"):
                    self._json(200, [{"id": 7, "name": "qBittorrent", "implementation": "QBittorrent",
                                      "fields": [{"name": "host", "value": "gluetun"},
                                                 {"name": "port", "value": 8080},
                                                 {"name": "password", "value": "password-nuova"}]}])
                else:
                    self._json(200, [])

        with _ServerFinto(HandlerAllineato) as url:
            cfg = make_config(Path(tempfile.gettempdir()), QBIT_WEBUI_PORT="8080",
                              QBIT_PASSWORD="password-nuova")
            api = bootstrap.Http(url, headers={"X-Api-Key": "chiave"})
            bootstrap.ensure_download_client(api, cfg, "radarr", "password-nuova")

        self.assertFalse([r for r in _HandlerArr.richieste if r[0] == "PUT"],
                         "non deve fare PUT se i valori sono corretti")


class TestLegacyAuthJellyfin(unittest.TestCase):
    """Fix per Jellyfin 10.12+/12: EnableLegacyAuthorization=false."""

    def _system_xml(self, contenuto: str) -> Path:
        self.tmp = tempfile.TemporaryDirectory()
        path = Path(self.tmp.name) / "system.xml"
        path.write_text(contenuto, encoding="utf-8")
        return path

    def tearDown(self):
        if hasattr(self, "tmp"):
            self.tmp.cleanup()

    def test_attiva_il_flag_esistente_e_fa_il_backup(self):
        xml = self._system_xml(
            '<?xml version="1.0" encoding="utf-8"?>\n'
            '<ServerConfiguration xmlns:xsd="http://www.w3.org/2001/XMLSchema">\n'
            "  <ServerName>Home</ServerName>\n"
            "  <EnableLegacyAuthorization>false</EnableLegacyAuthorization>\n"
            "</ServerConfiguration>\n"
        )
        backup, modificato = bootstrap.abilita_legacy_auth(xml)
        self.assertTrue(modificato)
        self.assertTrue(backup.is_file())
        self.assertIn("false", backup.read_text(encoding="utf-8"))
        testo = xml.read_text(encoding="utf-8")
        self.assertIn("<EnableLegacyAuthorization>true</EnableLegacyAuthorization>", testo)
        self.assertIn("<ServerName>Home</ServerName>", testo, "il resto del file resta intatto")

    def test_inserisce_il_flag_se_assente(self):
        xml = self._system_xml(
            '<?xml version="1.0" encoding="utf-8"?>\n'
            '<ServerConfiguration>\n  <ServerName>Home</ServerName>\n</ServerConfiguration>\n'
        )
        _, modificato = bootstrap.abilita_legacy_auth(xml)
        self.assertTrue(modificato)
        testo = xml.read_text(encoding="utf-8")
        self.assertIn("<EnableLegacyAuthorization>true</EnableLegacyAuthorization>", testo)
        # il tag deve stare dentro l'elemento radice
        self.assertLess(testo.index("EnableLegacyAuthorization"), testo.index("</ServerConfiguration>"))

    def test_non_modifica_se_gia_attiva(self):
        xml = self._system_xml(
            "<ServerConfiguration>\n"
            "  <EnableLegacyAuthorization>true</EnableLegacyAuthorization>\n"
            "</ServerConfiguration>\n"
        )
        _, modificato = bootstrap.abilita_legacy_auth(xml)
        self.assertFalse(modificato, "non deve riscrivere il file se è già a posto")

    def test_rileva_il_flag_disabilitato(self):
        with tempfile.TemporaryDirectory() as tmp:
            stack = Path(tmp)
            (stack / "data" / "jellyfin").mkdir(parents=True)
            (stack / "data" / "jellyfin" / "system.xml").write_text(
                "<ServerConfiguration><EnableLegacyAuthorization>false</EnableLegacyAuthorization></ServerConfiguration>",
                encoding="utf-8")
            cfg = make_config(stack)
            self.assertTrue(bootstrap._legacy_auth_disabilitata(cfg))

    def test_flag_assente_non_e_un_problema(self):
        with tempfile.TemporaryDirectory() as tmp:
            stack = Path(tmp)
            (stack / "data" / "jellyfin").mkdir(parents=True)
            (stack / "data" / "jellyfin" / "system.xml").write_text(
                "<ServerConfiguration><ServerName>x</ServerName></ServerConfiguration>", encoding="utf-8")
            cfg = make_config(stack)
            self.assertFalse(bootstrap._legacy_auth_disabilitata(cfg))


class TestImmagineJellyseerr(unittest.TestCase):
    """L'immagine di Jellyseerr/Seerr deve essere configurabile dal .env."""

    def test_limmagine_e_configurabile(self):
        import yaml
        compose = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
        image = compose["services"]["jellyseerr"]["image"]
        self.assertIn("JELLYSEERR_IMAGE", image)
        self.assertIn("seerr-team/seerr", image, "default: il progetto rinominato")

    def test_env_example_documenta_limmagine(self):
        esempio = (ROOT / ".env.example").read_text(encoding="utf-8")
        self.assertIn("JELLYSEERR_IMAGE=", esempio)


class TestScritturaHashQbittorrent(unittest.TestCase):
    """L'hash scritto deve essere nel formato che qBittorrent si aspetta.

    Formato verificato su src/base/utils/password.cpp:
    PBKDF2-HMAC-SHA512, 100000 iterazioni, 64 byte, sale di 16 byte.
    """

    def _conf(self, contenuto: str) -> Path:
        self.tmp = tempfile.TemporaryDirectory()
        path = Path(self.tmp.name) / "qBittorrent.conf"
        path.write_text(contenuto, encoding="utf-8")
        return path

    def tearDown(self):
        if hasattr(self, "tmp"):
            self.tmp.cleanup()

    def test_hash_verificabile_con_i_parametri_di_qbittorrent(self):
        import base64
        import hashlib
        import re as _re

        conf = self._conf("[Preferences]\nWebUI\\Address=*\n")
        bootstrap.imposta_password_qbit(conf, "admin", "la-mia-password")
        testo = conf.read_text(encoding="utf-8")

        trovato = _re.search(r'WebUI\\Password_PBKDF2="@ByteArray\(([^:]+):([^)]+)\)"', testo)
        self.assertIsNotNone(trovato, "formato @ByteArray(sale:hash) non trovato")
        sale = base64.b64decode(trovato.group(1))
        hash_salvato = base64.b64decode(trovato.group(2))
        self.assertEqual(len(sale), 16, "il sale deve essere di 16 byte")
        self.assertEqual(len(hash_salvato), 64, "l'hash deve essere di 64 byte")

        ricalcolato = hashlib.pbkdf2_hmac("sha512", b"la-mia-password", sale, 100_000, dklen=64)
        self.assertEqual(ricalcolato, hash_salvato, "l'hash deve corrispondere alla password")
        # e una password diversa non deve corrispondere
        sbagliato = hashlib.pbkdf2_hmac("sha512", b"password-sbagliata", sale, 100_000, dklen=64)
        self.assertNotEqual(sbagliato, hash_salvato)

    def test_scrive_utente_e_sostituisce_le_credenziali_vecchie(self):
        conf = self._conf(
            "[Preferences]\n"
            "WebUI\\Address=*\n"
            'WebUI\\Password_PBKDF2="@ByteArray(vecchio:vecchio)"\n'
            "WebUI\\Username=altro\n"
            "WebUI\\BanDuration=3600\n"
            "Connection\\PortRangeMin=6881\n"
        )
        backup = bootstrap.imposta_password_qbit(conf, "admin", "nuova-password")
        testo = conf.read_text(encoding="utf-8")

        self.assertTrue(backup.is_file())
        self.assertIn("WebUI\\Username=admin", testo)
        self.assertNotIn("WebUI\\Username=altro", testo)
        self.assertNotIn("vecchio:vecchio", testo)
        self.assertNotIn("BanDuration", testo)
        # le altre voci restano
        self.assertIn("WebUI\\Address=*", testo)
        self.assertIn("Connection\\PortRangeMin=6881", testo)
        # le nuove righe stanno nella sezione [Preferences]
        self.assertLess(testo.index("[Preferences]"), testo.index("WebUI\\Username=admin"))

    def test_crea_la_sezione_preferences_se_manca(self):
        conf = self._conf("[BitTorrent]\nSession\\Port=6881\n")
        bootstrap.imposta_password_qbit(conf, "admin", "pw")
        testo = conf.read_text(encoding="utf-8")
        self.assertIn("[Preferences]", testo)
        self.assertLess(testo.index("[Preferences]"), testo.index("WebUI\\Username=admin"))


class TestLoginQbittorrent(unittest.TestCase):
    """qBittorrent >= 5 risponde 200/204 SENZA corpo al login riuscito."""

    def test_riconosce_il_successo_senza_corpo(self):
        for codice in (200, 204):
            for corpo in ("", "   "):
                self.assertTrue(bootstrap.qbit_login_ok(codice, corpo),
                                f"{codice} con corpo vuoto deve essere un successo")

    def test_riconosce_il_vecchio_formato_ok(self):
        self.assertTrue(bootstrap.qbit_login_ok(200, "Ok."))
        self.assertTrue(bootstrap.qbit_login_ok(200, "ok"))

    def test_riconosce_il_fallimento(self):
        self.assertFalse(bootstrap.qbit_login_ok(401, "Unauthorized"))
        self.assertFalse(bootstrap.qbit_login_ok(403, "banned"))
        self.assertFalse(bootstrap.qbit_login_ok(200, "Fails."))
        self.assertFalse(bootstrap.qbit_login_ok(500, ""))


class TestDiagnosiLoginJellyfin(unittest.TestCase):
    """Distingue 'header legacy rifiutato' da 'credenziali errate'."""

    def test_400_e_404_indicano_lheader_legacy(self):
        self.assertEqual(bootstrap.classifica_errore_login_jellyfin(400), "legacy")
        self.assertEqual(bootstrap.classifica_errore_login_jellyfin(404), "legacy")

    def test_401_e_403_indicano_credenziali_errate(self):
        self.assertEqual(bootstrap.classifica_errore_login_jellyfin(401), "credenziali")
        self.assertEqual(bootstrap.classifica_errore_login_jellyfin(403), "credenziali")

    def test_altri_codici(self):
        for codice in (0, 500, 502):
            self.assertEqual(bootstrap.classifica_errore_login_jellyfin(codice), "altro")


class TestComandiDiRecupero(unittest.TestCase):
    """I comandi di recupero devono essere elencati e non richiedere Docker."""

    def test_help_elenca_i_comandi_di_recupero(self):
        proc = subprocess.run([sys.executable, str(ROOT / "scripts" / "bootstrap.py"), "--help"],
                              capture_output=True, text=True, timeout=60)
        for flag in ("--reset-qbit-password", "--fix-jellyfin-legacy-auth", "--reset-jellyfin"):
            self.assertIn(flag, proc.stdout, f"manca {flag} nell'help")

    def test_classificazione_usata_anche_da_status(self):
        testo = (ROOT / "scripts" / "status.py").read_text(encoding="utf-8")
        self.assertIn("classifica_errore_login_jellyfin", testo,
                      "status.py deve usare la stessa classificazione del bootstrap")


class TestAutenticazioneJellyfin12(unittest.TestCase):
    """Il token deve viaggiare nell'header Authorization (scheme MediaBrowser).

    Jellyfin 10.12+/12 ignora X-Emby-Token quando EnableLegacyAuthorization e'
    false: e' la causa del 401 su /Library/VirtualFolders.
    """

    def setUp(self):
        _HandlerJellyfin.intestazioni = []
        _HandlerJellyfin.richieste = []
        _HandlerJellyfin.richieste_protette = []

    def test_il_token_finisce_nellheader_authorization(self):
        with _ServerFinto(_HandlerJellyfin) as url:
            client = bootstrap.JellyfinClient(url)
            client.authenticate("tuoutente", "password-giusta")
            self.assertIn('Token="TOKEN-123"', client.headers["Authorization"])
            self.assertTrue(client.headers["Authorization"].startswith("MediaBrowser"))
            # inviato anche nella forma storica, per le versioni precedenti
            self.assertEqual(client.headers["X-Emby-Token"], "TOKEN-123")

    def test_endpoint_protetto_accessibile_dopo_il_login(self):
        with _ServerFinto(_HandlerJellyfin) as url:
            client = bootstrap.JellyfinClient(url)
            client.authenticate("tuoutente", "password-giusta")
            # equivalente di GET /Library/VirtualFolders con Jellyfin 12
            cartelle = client.get("/Library/VirtualFolders")
        self.assertEqual([c["Name"] for c in cartelle], ["Film", "Serie TV"])

    def test_senza_token_lendpoint_risponde_401(self):
        """Riproduce il guasto: solo X-Emby-Token non basta più."""
        with _ServerFinto(_HandlerJellyfin) as url:
            client = bootstrap.JellyfinClient(url)
            client.headers["X-Emby-Token"] = "TOKEN-123"   # header legacy
            client.headers["Authorization"] = bootstrap.JellyfinClient._auth_header()
            with self.assertRaises(bootstrap.ApiError) as ctx:
                client.get("/Library/VirtualFolders")
        self.assertEqual(ctx.exception.status, 401)


class TestRiepilogoStatus(unittest.TestCase):
    """Il 'prossimo passo' deve considerare tutte le sezioni, non l'ultima."""

    def setUp(self):
        sys.path.insert(0, str(ROOT / "scripts"))
        import importlib
        self.status = importlib.import_module("status")
        self.status.Stato.problemi_globali = []

    def tearDown(self):
        sys.path.pop(0)

    def test_i_problemi_di_ogni_sezione_finiscono_nel_riepilogo(self):
        prima = self.status.Stato()
        prima.voce("ok", "sezione 1 tutto a posto")
        prima.voce("no", "NESSUN indexer configurato")
        seconda = self.status.Stato()          # nuova sezione, come nel report reale
        seconda.voce("ok", "sezione 2 tutto a posto")

        self.assertIn("NESSUN indexer configurato", self.status.Stato.problemi_globali)
        # il riepilogo finale usa la lista globale
        testo = (ROOT / "scripts" / "status.py").read_text(encoding="utf-8")
        self.assertIn("problemi = list(Stato.problemi_globali)", testo)


class _HandlerProwlarr(http.server.BaseHTTPRequestHandler):
    """Finto Prowlarr per verificare il tag del proxy FlareSolverr."""

    proxy_iniziale: dict | None = None
    tag_esistenti: list = []
    richieste: list = []

    def log_message(self, *args):
        pass

    def _json(self, codice, dati):
        corpo = json.dumps(dati).encode()
        self.send_response(codice)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(corpo)))
        self.end_headers()
        self.wfile.write(corpo)

    def do_GET(self):
        _HandlerProwlarr.richieste.append(("GET", self.path, ""))
        if self.path.startswith("/api/v1/tag"):
            self._json(200, _HandlerProwlarr.tag_esistenti)
        elif self.path.startswith("/api/v1/indexerproxy/schema"):
            self._json(200, [{"implementation": "FlareSolverr", "name": "FlareSolverr",
                              "fields": [{"name": "host", "value": ""},
                                         {"name": "requestTimeout", "value": 60}]}])
        elif self.path.startswith("/api/v1/indexerproxy"):
            self._json(200, [_HandlerProwlarr.proxy_iniziale] if _HandlerProwlarr.proxy_iniziale else [])
        else:
            self._json(200, [])

    def do_POST(self):
        lunghezza = int(self.headers.get("Content-Length") or 0)
        corpo = self.rfile.read(lunghezza).decode()
        _HandlerProwlarr.richieste.append(("POST", self.path, corpo))
        if self.path.startswith("/api/v1/tag"):
            _HandlerProwlarr.tag_esistenti = [{"id": 7, "label": json.loads(corpo)["label"]}]
            self._json(201, {"id": 7, "label": json.loads(corpo)["label"]})
        else:
            self._json(201, {"id": 1})

    def do_PUT(self):
        lunghezza = int(self.headers.get("Content-Length") or 0)
        corpo = self.rfile.read(lunghezza).decode()
        _HandlerProwlarr.richieste.append(("PUT", self.path, corpo))
        self._json(200, json.loads(corpo))


class TestProxyFlareSolverr(unittest.TestCase):
    """Senza tag il proxy non viene mai usato: e' la causa del blocco Cloudflare."""

    def setUp(self):
        _HandlerProwlarr.richieste = []
        _HandlerProwlarr.tag_esistenti = []
        _HandlerProwlarr.proxy_iniziale = None

    def test_crea_il_proxy_con_il_tag(self):
        with _ServerFinto(_HandlerProwlarr) as url:
            api = bootstrap.Http(url, headers={"X-Api-Key": "k"})
            esito = bootstrap.ensure_flaresolverr_proxy(api, "http://flaresolverr:8191")
        self.assertEqual(esito, "creato")
        creazioni = [c for m, p, c in _HandlerProwlarr.richieste
                     if m == "POST" and p.startswith("/api/v1/indexerproxy")]
        self.assertTrue(creazioni)
        payload = json.loads(creazioni[0])
        self.assertEqual(payload["tags"], [7], "il proxy deve avere il tag")
        self.assertEqual(payload["fields"][0]["value"], "http://flaresolverr:8191")

    def test_aggiunge_il_tag_a_un_proxy_esistente_senza_tag(self):
        """È il caso reale: proxy creato senza tag, indexer bloccato da Cloudflare."""
        _HandlerProwlarr.proxy_iniziale = {
            "id": 1, "name": "FlareSolverr", "implementation": "FlareSolverr",
            "tags": [], "fields": [{"name": "host", "value": "http://flaresolverr:8191"}],
        }
        with _ServerFinto(_HandlerProwlarr) as url:
            api = bootstrap.Http(url, headers={"X-Api-Key": "k"})
            esito = bootstrap.ensure_flaresolverr_proxy(api, "http://flaresolverr:8191")
        self.assertEqual(esito, "aggiornato")
        aggiornamenti = [c for m, p, c in _HandlerProwlarr.richieste if m == "PUT"]
        self.assertTrue(aggiornamenti, "deve aggiornare il proxy esistente")
        self.assertEqual(json.loads(aggiornamenti[0])["tags"], [7])

    def test_non_tocca_nulla_se_il_tag_ce_gia(self):
        _HandlerProwlarr.proxy_iniziale = {
            "id": 1, "name": "FlareSolverr", "implementation": "FlareSolverr", "tags": [1],
        }
        _HandlerProwlarr.tag_esistenti = [{"id": 1, "label": "flaresolverr"}]
        with _ServerFinto(_HandlerProwlarr) as url:
            api = bootstrap.Http(url, headers={"X-Api-Key": "k"})
            esito = bootstrap.ensure_flaresolverr_proxy(api, "http://flaresolverr:8191")
        self.assertEqual(esito, "ok")
        self.assertFalse([r for r in _HandlerProwlarr.richieste if r[0] == "PUT"])

    def test_riusa_un_tag_esistente(self):
        _HandlerProwlarr.tag_esistenti = [{"id": 3, "label": "flaresolverr"}]
        with _ServerFinto(_HandlerProwlarr) as url:
            api = bootstrap.Http(url, headers={"X-Api-Key": "k"})
            bootstrap.ensure_flaresolverr_proxy(api, "http://flaresolverr:8191")
        creazioni_tag = [r for r in _HandlerProwlarr.richieste
                         if r[0] == "POST" and r[1].startswith("/api/v1/tag")]
        self.assertFalse(creazioni_tag, "il tag esiste già: non va ricreato")
        payload = json.loads([c for m, p, c in _HandlerProwlarr.richieste
                              if m == "POST" and p.startswith("/api/v1/indexerproxy")][0])
        self.assertEqual(payload["tags"], [3])


class TestSceltaProfilo(unittest.TestCase):
    """Con "Any" si scaricano REMUX da 60 GB: meglio preferire un 1080p."""

    PROFILI = [{"id": 1, "name": "Any"}, {"id": 2, "name": "SD"},
               {"id": 4, "name": "HD-1080p"}, {"id": 3, "name": "HD-720p"}]

    def test_preferisce_1080p_ad_any(self):
        scelto = bootstrap.scegli_profilo(self.PROFILI)
        self.assertEqual(scelto["name"], "HD-1080p")

    def test_usa_il_preferito_esistente_piu_alto_in_lista(self):
        profili = [{"id": 1, "name": "Any"}, {"id": 6, "name": "HD - 720p/1080p"},
                   {"id": 4, "name": "HD-1080p"}]
        self.assertEqual(bootstrap.scegli_profilo(profili)["name"], "HD-1080p")

    def test_senza_profili_noti_evita_any(self):
        profili = [{"id": 1, "name": "Any"}, {"id": 9, "name": "IlMioProfilo"}]
        self.assertEqual(bootstrap.scegli_profilo(profili)["name"], "IlMioProfilo")

    def test_solo_any_resta_any(self):
        self.assertEqual(bootstrap.scegli_profilo([{"id": 1, "name": "Any"}])["name"], "Any")

    def test_lista_vuota(self):
        self.assertEqual(bootstrap.scegli_profilo([]), {})


class _HandlerSeerr(http.server.BaseHTTPRequestHandler):
    """Finto Jellyseerr con un server Radarr già configurato con profilo 'Any'."""

    richieste: list = []

    def log_message(self, *args):
        pass

    def _json(self, codice, dati):
        corpo = json.dumps(dati).encode()
        self.send_response(codice)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(corpo)))
        self.end_headers()
        self.wfile.write(corpo)

    def do_GET(self):
        _HandlerSeerr.richieste.append(("GET", self.path, ""))
        if self.path.startswith("/api/v1/settings/radarr"):
            self._json(200, [{"id": 0, "name": "Radarr", "hostname": "radarr", "port": 7878,
                              "apiKey": "k", "useSsl": False, "activeProfileId": 1,
                              "activeProfileName": "Any", "activeDirectory": "/data/media/movies"}])
        else:
            self._json(200, [])

    def do_POST(self):
        lunghezza = int(self.headers.get("Content-Length") or 0)
        corpo = self.rfile.read(lunghezza).decode()
        _HandlerSeerr.richieste.append(("POST", self.path, corpo))
        if self.path.endswith("/test"):
            self._json(200, {"profiles": [{"id": 1, "name": "Any"}, {"id": 4, "name": "HD-1080p"}],
                             "rootFolders": [{"id": 1, "path": "/data/media/movies"}]})
        else:
            self._json(201, {})

    def do_PUT(self):
        lunghezza = int(self.headers.get("Content-Length") or 0)
        corpo = self.rfile.read(lunghezza).decode()
        _HandlerSeerr.richieste.append(("PUT", self.path, corpo))
        # come il validatore OpenAPI di Seerr: "id" è read-only nel body
        if "id" in json.loads(corpo):
            self._json(400, {"message": "request/body/id is read-only"})
            return
        self._json(200, json.loads(corpo))


class TestAggiornamentoProfiloSeerr(unittest.TestCase):
    """Un servizio già configurato con 'Any' deve passare a un profilo 1080p."""

    def setUp(self):
        _HandlerSeerr.richieste = []

    def test_aggiorna_any_a_1080p(self):
        with _ServerFinto(_HandlerSeerr) as url:
            api = bootstrap.Http(url, headers={"X-Api-Key": "chiave"})
            cfg = make_config(Path(tempfile.gettempdir()))
            bootstrap.configure_jellyseerr_service(cfg, api, "radarr",
                                                   "/api/v1/settings/radarr", "chiave")
        put = [c for m, p, c in _HandlerSeerr.richieste if m == "PUT"]
        self.assertTrue(put, "deve aggiornare il profilo del server esistente")
        aggiornato = json.loads(put[0])
        self.assertEqual(aggiornato["activeProfileName"], "HD-1080p")
        self.assertEqual(aggiornato["activeProfileId"], 4)
        self.assertNotIn("id", aggiornato,
                         "l'id è read-only nel body: Seerr risponde 400")

    def test_non_crea_un_secondo_server(self):
        with _ServerFinto(_HandlerSeerr) as url:
            api = bootstrap.Http(url, headers={"X-Api-Key": "chiave"})
            cfg = make_config(Path(tempfile.gettempdir()))
            bootstrap.configure_jellyseerr_service(cfg, api, "radarr",
                                                   "/api/v1/settings/radarr", "chiave")
        creazioni = [r for r in _HandlerSeerr.richieste
                     if r[0] == "POST" and r[1] == "/api/v1/settings/radarr"]
        self.assertFalse(creazioni, "il server esiste già: non va duplicato")


class TestPercorsiPersonalizzati(unittest.TestCase):
    """I media possono stare su un RAID: --media-root / --downloads-root."""

    SCRIPT = ROOT / "scripts" / "install.sh"

    @unittest.skipUnless(shutil.which("docker"), "docker non installato: preflight non superabile")
    def test_scrive_i_percorsi_nel_env_e_crea_le_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            target, media, downloads = base / "stack", base / "raid" / "media", base / "raid" / "downloads"
            target.mkdir()
            (target / ".env").write_text("PUID=1000\nPGID=1000\nMEDIA_ROOT=./media\nDOWNLOADS_ROOT=./downloads\n",
                                         encoding="utf-8")
            proc = subprocess.run(
                ["bash", str(self.SCRIPT), "--target", str(target),
                 "--media-root", str(media), "--downloads-root", str(downloads)],
                capture_output=True, text=True, timeout=180,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

            env = (target / ".env").read_text(encoding="utf-8")
            self.assertIn(f"MEDIA_ROOT={media}", env)
            self.assertIn(f"DOWNLOADS_ROOT={downloads}", env)
            # le stesse sottocartelle create dal layout di default
            for percorso in (media / "movies", media / "tv",
                             downloads / "complete", downloads / "incomplete", downloads / "torrents"):
                self.assertTrue(percorso.is_dir(), f"manca {percorso}")
            # il chown finale riguarda anche i percorsi esterni
            self.assertEqual((media / "movies").stat().st_uid, os.getuid())

    @unittest.skipUnless(shutil.which("docker"), "docker non installato: preflight non superabile")
    def test_avvisa_se_media_e_download_sono_su_filesystem_diversi(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            target = base / "stack"
            target.mkdir()
            (target / ".env").write_text("PUID=1000\nPGID=1000\n", encoding="utf-8")
            media = base / "media"
            media.mkdir()
            # /dev/shm è un filesystem diverso da quello di /tmp
            downloads = Path("/dev/shm") / f"hackflix-test-{os.getpid()}"
            downloads.mkdir(exist_ok=True)
            try:
                proc = subprocess.run(
                    ["bash", str(self.SCRIPT), "--target", str(target),
                     "--media-root", str(media), "--downloads-root", str(downloads)],
                    capture_output=True, text=True, timeout=180,
                )
                self.assertIn("filesystem DIVERSI", proc.stdout + proc.stderr)
                self.assertIn("hardlink", proc.stdout + proc.stderr)
            finally:
                shutil.rmtree(downloads, ignore_errors=True)


class TestLinguaPreferita(unittest.TestCase):
    """Custom format per l'audio italiano: regex e applicazione ai profili."""

    def test_regex_riconosce_le_release_italiane(self):
        import re
        regex = re.compile(r"\b(ITA|iTALiAN|Italian|Italiano|iTASA)\b", re.I)
        italiane = [
            "Avengers: Infinity War (2018) 1080p H265 BluRay Rip ita eng AC3 5.1",
            "Avengers.Infinity.War.2018.4K.HDR.2160p.BDRemux Ita Eng x265-NAHOM",
            "Film.2020.iTALiAN.1080p.WEB-DL.x264",
            "Film.2019.MULTI.1080p.BluRay",
        ]
        for titolo in italiane[:3]:
            self.assertTrue(regex.search(titolo), f"non riconosciuta: {titolo}")
        # MULTI non è gestito da questa regex (ha un custom format dedicato)
        self.assertIsNone(regex.search(italiane[3]))

    def test_regex_non_da_falsi_positivi(self):
        import re
        regex = re.compile(r"\b(ITA|iTALiAN|Italian|Italiano|iTASA)\b", re.I)
        for titolo in ("Limits.2020.1080p.WEB-DL",
                       "The.Vital.Signs.2019.1080p.BluRay",
                       "Capitalism.A.Love.Story.2009.1080p"):
            self.assertIsNone(regex.search(titolo), f"falso positivo: {titolo}")


class _HandlerArrLingua(http.server.BaseHTTPRequestHandler):
    custom_formats: list = []
    profilo: dict = {}
    richieste: list = []

    def log_message(self, *args):
        pass

    def _json(self, codice, dati):
        corpo = json.dumps(dati).encode()
        self.send_response(codice)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(corpo)))
        self.end_headers()
        self.wfile.write(corpo)

    def do_GET(self):
        _HandlerArrLingua.richieste.append(("GET", self.path, ""))
        if self.path.startswith("/api/v3/customformat/schema"):
            self._json(200, [{"implementation": "ReleaseTitleSpecification", "name": "Release Title",
                              "fields": [{"name": "value", "value": ""}]}])
        elif self.path.startswith("/api/v3/customformat"):
            self._json(200, _HandlerArrLingua.custom_formats)
        elif self.path.startswith("/api/v3/qualityprofile"):
            self._json(200, [_HandlerArrLingua.profilo])
        else:
            self._json(200, [])

    def do_POST(self):
        lunghezza = int(self.headers.get("Content-Length") or 0)
        corpo = json.loads(self.rfile.read(lunghezza).decode() or "{}")
        _HandlerArrLingua.richieste.append(("POST", self.path, json.dumps(corpo)))
        nuovo = {"id": len(_HandlerArrLingua.custom_formats) + 1, "name": corpo.get("name")}
        _HandlerArrLingua.custom_formats.append(nuovo)
        self._json(201, nuovo)

    def do_PUT(self):
        lunghezza = int(self.headers.get("Content-Length") or 0)
        corpo = json.loads(self.rfile.read(lunghezza).decode() or "{}")
        _HandlerArrLingua.richieste.append(("PUT", self.path, json.dumps(corpo)))
        _HandlerArrLingua.profilo = corpo
        self._json(200, corpo)


class TestCustomFormatLingua(unittest.TestCase):
    """ensure_language_custom_formats crea i format e assegna i punteggi."""

    def setUp(self):
        _HandlerArrLingua.custom_formats = []
        _HandlerArrLingua.richieste = []
        _HandlerArrLingua.profilo = {"id": 4, "name": "HD-1080p", "upgradeAllowed": False,
                                     "formatItems": []}

    def test_crea_i_format_e_aggiorna_il_profilo(self):
        with _ServerFinto(_HandlerArrLingua) as url:
            api = bootstrap.Http(url, headers={"X-Api-Key": "k"})
            bootstrap.ensure_language_custom_formats(api, "Radarr", "it")
        nomi = [c["name"] for c in _HandlerArrLingua.custom_formats]
        self.assertEqual(nomi, ["Italiano", "Multi audio"])
        profilo = _HandlerArrLingua.profilo
        punteggi = {f["name"]: f["score"] for f in profilo["formatItems"]}
        self.assertEqual(punteggi, {"Italiano": 1000, "Multi audio": 200})
        self.assertTrue(profilo["upgradeAllowed"])
        self.assertEqual(profilo["cutoffFormatScore"], 1000)

    def test_idempotente(self):
        with _ServerFinto(_HandlerArrLingua) as url:
            api = bootstrap.Http(url, headers={"X-Api-Key": "k"})
            bootstrap.ensure_language_custom_formats(api, "Radarr", "it")
            _HandlerArrLingua.richieste = []
            bootstrap.ensure_language_custom_formats(api, "Radarr", "it")
        creazioni = [r for r in _HandlerArrLingua.richieste if r[0] == "POST"]
        self.assertFalse(creazioni, "i custom format non vanno ricreati")

    def test_lingua_non_gestita_non_fa_nulla(self):
        with _ServerFinto(_HandlerArrLingua) as url:
            api = bootstrap.Http(url, headers={"X-Api-Key": "k"})
            esito = bootstrap.ensure_language_custom_formats(api, "Radarr", "xx")
        self.assertFalse(esito)
        self.assertFalse(_HandlerArrLingua.richieste)


class TestServizioSystemd(unittest.TestCase):
    """scripts/install-service.sh: unit corretta e dipendenza dal mount dei media."""

    SCRIPT = ROOT / "scripts" / "install-service.sh"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        # stack finto: compose + .env con media su un percorso esterno (il RAID)
        self.stack = self.base / "media-stack"
        self.stack.mkdir()
        (self.stack / "docker-compose.yml").write_text("services: {}\n", encoding="utf-8")
        (self.stack / ".env").write_text(
            "PUID=1000\nPGID=1000\nMEDIA_ROOT=/mnt/raid/media\nDOWNLOADS_ROOT=/mnt/raid/downloads\n",
            encoding="utf-8")
        self.unit_dir = self.base / "units"
        self.unit_dir.mkdir()
        # systemctl finto: registra le chiamate
        self.chiamate = self.base / "systemctl.log"
        finto = self.base / "bin"
        finto.mkdir()
        script = finto / "systemctl"
        script.write_text(f'#!/usr/bin/env bash\necho "$@" >> "{self.chiamate}"\nexit 0\n', encoding="utf-8")
        script.chmod(0o755)
        self.path = f"{finto}:{os.environ['PATH']}"

    def tearDown(self):
        self.tmp.cleanup()

    def _esegui(self, *args):
        env = dict(os.environ, PATH=self.path, NO_COLOR="1")
        return subprocess.run(["bash", str(self.SCRIPT), "--unit-dir", str(self.unit_dir), *args],
                              capture_output=True, text=True, timeout=120,
                              cwd=str(self.stack), env=env)

    def test_installazione_scrive_lunit_con_le_dipendenze_di_mount(self):
        proc = self._esegui()
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        unit = self.unit_dir / "mediastack.service"
        self.assertTrue(unit.is_file(), "l'unità deve essere creata")
        testo = unit.read_text(encoding="utf-8")
        self.assertIn(f"WorkingDirectory={self.stack}", testo)
        self.assertIn("compose up -d --remove-orphans", testo)
        self.assertIn("Requires=docker.service", testo)
        self.assertIn("WantedBy=multi-user.target", testo)
        # la protezione chiave: parte solo dopo il mount del RAID
        self.assertIn("RequiresMountsFor=/mnt/raid/media /mnt/raid/downloads", testo)

        chiamate = self.chiamate.read_text(encoding="utf-8")
        self.assertIn("daemon-reload", chiamate)
        self.assertIn("enable mediastack", chiamate)

    def test_media_dentro_lo_stack_non_crea_dipendenze(self):
        (self.stack / ".env").write_text("PUID=1000\nMEDIA_ROOT=./media\nDOWNLOADS_ROOT=./downloads\n",
                                         encoding="utf-8")
        self._esegui()
        testo = (self.unit_dir / "mediastack.service").read_text(encoding="utf-8")
        self.assertNotIn("RequiresMountsFor=", testo)

    def test_print_non_installa(self):
        proc = self._esegui("--print")
        self.assertIn("[Unit]", proc.stdout)
        self.assertIn("ExecStart", proc.stdout)
        self.assertFalse((self.unit_dir / "mediastack.service").exists())

    def test_idempotente(self):
        self._esegui()
        prima = (self.unit_dir / "mediastack.service").read_text(encoding="utf-8")
        proc = self._esegui()
        self.assertIn("già aggiornata", proc.stdout + proc.stderr)
        self.assertEqual(prima, (self.unit_dir / "mediastack.service").read_text(encoding="utf-8"))

    def test_disinstallazione(self):
        self._esegui()
        proc = self._esegui("--uninstall")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertFalse((self.unit_dir / "mediastack.service").exists())


class TestVpnFacoltativa(unittest.TestCase):
    """VPN_ENABLED=false: stack senza Gluetun, qBittorrent sulla rete normale."""

    NOLOGIN_BIN = ["bash", "dirname", "grep", "sed", "tr", "cut", "printf", "awk", "date", "cat",
                   "ip", "hostname", "stat", "mkdir", "chmod", "chown", "cp", "cmp",
                   "mktemp", "rm", "ln", "df", "uname"]

    def _python(self, script: str, env_vars: dict) -> subprocess.CompletedProcess:
        env = dict(os.environ)
        env.pop("VPN_ENABLED", None)
        env.update(env_vars)
        return subprocess.run([sys.executable, "-c", script], capture_output=True,
                              text=True, timeout=60, env=env)

    def test_default_e_vpn_attiva(self):
        out = self._python("import sys; sys.path.insert(0, %r); import bootstrap; "
                           "print(bootstrap.Config(__import__('pathlib').Path('/tmp'), "
                           "__import__('argparse').Namespace(wait=1)).internal['qbittorrent'])"
                           % str(ROOT / "scripts"), {})
        self.assertEqual(out.stdout.strip(), "http://gluetun:8080")

    def test_senza_vpn_qbittorrent_e_sulla_rete_normale(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = make_config(Path(tmp), VPN_ENABLED="false")
        self.assertFalse(cfg.vpn_enabled)
        self.assertEqual(cfg.internal["qbittorrent"], "http://qbittorrent:8080")

    def test_preflight_senza_vpn_non_chiede_chiavi(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = make_config(Path(tmp), VPN_ENABLED="no", WIREGUARD_PRIVATE_KEY="")
        env = {k: v for k, v in os.environ.items() if k.startswith("HACKFLIX_TEST_")}
        with mock.patch.dict(os.environ, env, clear=True), \
                contextlib.redirect_stdout(io.StringIO()) as out, \
                contextlib.redirect_stderr(io.StringIO()) as err:
            bootstrap.preflight_checks(cfg)
        testo = out.getvalue() + err.getvalue()
        self.assertIn("senza VPN", testo)
        self.assertNotIn("WIREGUARD_PRIVATE_KEY non impostata", testo)

    def _script_vpn(self, repo: Path, env_file: Path, valore: str) -> subprocess.CompletedProcess:
        # common.sh e' quello vero della repository: "repo" e' solo la directory
        # di deploy (puo' essere vuota, come in un test).
        script = (
            f'source {shlex.quote(str(ROOT / "scripts" / "lib" / "common.sh"))} >/dev/null 2>&1; '
            f'export VPN_ENABLED={shlex.quote(valore)}; '
            f'STACK_DIR={shlex.quote(str(env_file.parent))}; REPO_DIR={shlex.quote(str(repo))}; '
            'if vpn_enabled; then echo vpn-on; else echo vpn-off; fi; '
            'compose_file_args; printf "%s\\n" "${COMPOSE_ARGS[@]}"; '
            'compose_file_env'
        )
        return subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30)

    def test_scelta_vpn_negli_script(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            stack = Path(tmp) / "stack"
            repo.mkdir(); stack.mkdir()
            (stack / ".env").write_text("VPN_ENABLED=false\n", encoding="utf-8")
            proc = self._script_vpn(repo, stack / ".env", "")
            righe = proc.stdout.split()
            self.assertEqual(righe[0], "vpn-off")
            self.assertIn("docker-compose.novpn.yml", righe)
            self.assertEqual(righe[-1], "docker-compose.yml:docker-compose.novpn.yml")

            proc = self._script_vpn(repo, stack / ".env", "yes")
            righe = proc.stdout.split()
            self.assertEqual(righe[0], "vpn-on")
            self.assertNotIn("docker-compose.novpn.yml", righe)
            self.assertEqual(righe[-1], "docker-compose.yml")

    def test_install_sh_scrive_vpn_enabled_e_compose_file(self):
        if not shutil.which("docker"):
            self.skipTest("docker non installato: preflight non superabile")
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "stack"
            target.mkdir()
            (target / "docker-compose.yml").write_text("services: {}\n", encoding="utf-8")
            (target / ".env").write_text("PUID=1000\nPGID=1000\nTZ=Europe/Rome\n"
                                         "VPN_ENABLED=true\nCOMPOSE_FILE=docker-compose.yml\n",
                                         encoding="utf-8")
            env = dict(os.environ, SUDO_UID=str(os.getuid()), SUDO_GID=str(os.getgid()),
                       SUDO_USER="tester")
            proc = subprocess.run(
                ["bash", str(ROOT / "scripts" / "install.sh"), "--target", str(target), "--no-vpn"],
                capture_output=True, text=True, timeout=180, env=env,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            contenuto = (target / ".env").read_text(encoding="utf-8")
            self.assertIn("VPN_ENABLED=false", contenuto)
            self.assertIn("COMPOSE_FILE=docker-compose.yml:docker-compose.novpn.yml", contenuto)

    def test_compose_novpn_toglie_la_rete_di_gluetun(self):
        try:
            import yaml  # type: ignore
        except ImportError:
            self.skipTest("PyYAML non installato")

        # PyYAML non conosce i tag custom di Compose: li si registra per leggere
        # il file nel modo in cui lo legge Compose (valore azzerato).
        class _Loader(yaml.SafeLoader):
            pass

        _Loader.add_constructor("!reset", lambda loader, node: None)
        _Loader.add_constructor("!override", lambda loader, node: loader.construct_object(
            node, deep=True) if isinstance(node, yaml.MappingNode) else loader.construct_scalar(node))

        compose = yaml.load((ROOT / "docker-compose.novpn.yml").read_text(encoding="utf-8"),
                            Loader=_Loader)
        qbit = compose["services"]["qbittorrent"]
        # i tag !reset azzerano network_mode e depends_on...
        self.assertIsNone(qbit.get("network_mode"))
        self.assertIsNone(qbit.get("depends_on"))
        # ...le porte si pubblicano da qbittorrent stesso e la rete e' quella dello stack
        self.assertIn("ports", qbit)
        self.assertIn("mediastack", qbit.get("networks", {}))
        # e gluetun ha un profilo che non viene mai attivato
        self.assertEqual(compose["services"]["gluetun"]["profiles"], ["vpn"])


class TestGetScript(unittest.TestCase):
    """get.sh (installer one-liner): dry-run e scelta della VPN, senza Docker."""

    SCRIPT = ROOT / "get.sh"

    def _run(self, *args, path=None):
        env = dict(os.environ)
        if path is not None:
            env["PATH"] = path
        return subprocess.run(["bash", str(self.SCRIPT), *args],
                              capture_output=True, text=True, timeout=120, env=env)

    def test_esiste_ed_e_eseguibile(self):
        self.assertTrue(self.SCRIPT.is_file())
        self.assertTrue(os.access(self.SCRIPT, os.X_OK), "get.sh deve essere eseguibile")

    def test_dry_run_non_tocca_il_sistema(self):
        proc = self._run("--dry-run", "--no-vpn")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("[dry-run]", proc.stdout)

    def test_dry_run_senza_repo_completa_non_fallisce(self):
        """Da una directory vuota (come il one-liner) non c'e' scripts/install.sh:
        in dry-run il clone e' simulato e la cosa non deve essere un errore."""
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            shutil.copy(self.SCRIPT, work / "get.sh")
            (work / "get.sh").chmod(0o755)
            proc = subprocess.run(
                ["bash", str(work / "get.sh"), "--dry-run", "--no-vpn"],
                capture_output=True, text=True, timeout=120, cwd=str(work),
                env=dict(os.environ, NO_COLOR="1"),
            )
            out = proc.stdout + proc.stderr
            self.assertEqual(proc.returncode, 0, out)
            self.assertIn("dry-run: repository non scaricata davvero", out)
            self.assertIn("Installazione completata", out)

    def test_la_scelta_vpn_arriva_a_install_sh(self):
        proc = self._run("--dry-run", "--no-vpn")
        self.assertIn("--no-vpn", proc.stdout)
        proc = self._run("--dry-run", "--vpn")
        self.assertIn("--vpn", proc.stdout)

    def test_errore_chiaro_senza_docker(self):
        with tempfile.TemporaryDirectory() as tmp:
            # PATH finto con i soli comandi di base: manca docker
            bin_dir = Path(tmp) / "bin"
            bin_dir.mkdir()
            for nome in TestVpnFacoltativa.NOLOGIN_BIN:
                vero = shutil.which(nome)
                if vero:
                    (bin_dir / nome).symlink_to(vero)
            proc = self._run("--dry-run", "--no-vpn", path=str(bin_dir))
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("docker", proc.stderr)
            self.assertIn("apt install docker.io", proc.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
