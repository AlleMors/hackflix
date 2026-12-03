# =============================================================================
#  Hackflix - comandi rapidi
#  Esegui "make" oppure "make help" per l'elenco dei comandi.
# =============================================================================
SHELL := /bin/bash
.DEFAULT_GOAL := help
COMPOSE ?= docker compose
DC := $(COMPOSE)

.PHONY: help install env dirs up down restart ps logs pull update bootstrap health vpn-check backup validate test urls mullvad diagnose status service shell-qbit shell-jellyfin prune

help: ## Mostra questo elenco
	@echo ""
	@echo "  Hackflix - comandi disponibili"
	@echo ""
	@grep -hE '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) \
		| awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-16s\033[0m %s\n", $$1, $$2}'
	@echo ""

install: ## Prepara l'host (directory, .env, permessi)
	sudo ./scripts/install.sh

env: ## Crea .env da .env.example se manca
	@test -f .env || { cp .env.example .env; chmod 600 .env; echo "creato .env"; }

dirs: ## Crea le directory dati/media/downloads se mancano (senza sudo)
	@mkdir -p data/{jellyfin,jellyseerr,radarr,sonarr,prowlarr,qbittorrent,gluetun,flaresolverr}
	@mkdir -p media/movies media/tv
	@mkdir -p downloads/complete downloads/incomplete downloads/torrents
	@mkdir -p backup
	@echo "struttura di directory pronta"

up: env dirs ## Avvia lo stack
	$(DC) up -d
	@$(MAKE) --no-print-directory urls

down: ## Ferma e rimuove i container (i dati restano)
	$(DC) down

restart: ## Riavvia lo stack
	$(DC) restart

ps: ## Stato dei container
	$(DC) ps

logs: ## Log in streaming di tutti i servizi (Ctrl+C per uscire)
	$(DC) logs -f --tail=50

pull: ## Scarica le immagini aggiornate
	$(DC) pull

update: ## Aggiorna lo stack (con backup consigliato)
	./scripts/update.sh

bootstrap: ## Configura automaticamente i servizi via API
	python3 scripts/bootstrap.py

status: ## Dove sono arrivato: checklist completa dello stato
	python3 scripts/status.py

health: ## Controllo di salute completo
	./scripts/healthcheck.sh

vpn-check: ## Verifica che il traffico torrent passi dalla VPN
	./scripts/verify-vpn.sh

diagnose: ## Diagnostica la VPN (Gluetun): stato, healthcheck, log, test di rete
	./scripts/diagnose-gluetun.sh

service: ## Installa il servizio systemd per l'avvio automatico al boot
	sudo ./scripts/install-service.sh

mullvad: ## Importa la configurazione WireGuard di Mullvad nel .env (file come argomento)
	@test -n "$(FILE)" || { echo "Uso: make mullvad FILE=~/Scaricati/mullvad-wireguard-config.zip"; exit 1; }
	./scripts/mullvad-setup.sh "$(FILE)" $(ARGS)

backup: ## Backup di configurazioni e database
	./scripts/backup.sh

validate: ## Valida compose, script bash e script python
	@echo "== docker compose config =="
	@if command -v docker >/dev/null 2>&1; then $(DC) config -q && echo "  compose: OK"; \
	 else echo "  compose: saltato (docker non installato)"; fi
	@echo "== script bash =="
	@for f in scripts/*.sh scripts/lib/*.sh; do bash -n "$$f" && echo "  $$f: OK"; done
	@bash -n get.sh && echo "  get.sh: OK"
	@echo "== script python =="
	@python3 -m py_compile scripts/bootstrap.py scripts/status.py && echo "  scripts python: OK"

test: ## Esegue i test unitari degli script
	@python3 -m unittest discover -s tests -v

urls: ## Mostra gli URL delle interfacce web
	@bash -c 'source scripts/lib/common.sh; load_env_file .env; \
		ip=$${HOST_IP:-$$(detect_host_ip)}; \
		echo ""; echo "  Interfacce web (host $$ip):"; \
		echo "    Jellyseerr   http://$$ip:$${JELLYSEERR_PORT:-5055}"; \
		echo "    Jellyfin     http://$$ip:$${JELLYFIN_PORT:-8096}"; \
		echo "    Radarr       http://$$ip:$${RADARR_PORT:-7878}"; \
		echo "    Sonarr       http://$$ip:$${SONARR_PORT:-8989}"; \
		echo "    Prowlarr     http://$$ip:$${PROWLARR_PORT:-9696}"; \
		echo "    qBittorrent  http://$$ip:$${QBIT_WEBUI_PORT:-8080}"; \
		echo ""'

shell-qbit: ## Shell dentro il container qBittorrent
	$(DC) exec qbittorrent /bin/bash

shell-jellyfin: ## Shell dentro il container Jellyfin
	$(DC) exec jellyfin /bin/bash

prune: ## Rimuove immagini e volumi Docker non utilizzati (attenzione)
	docker image prune -f
	docker builder prune -f
