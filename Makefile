.DEFAULT_GOAL := help

COMPOSE := docker compose -f docker-compose.yaml -f docker-compose.override.yaml

.PHONY: help up stop down build logs ps config test

help:
	@echo "up / stop / down / build / logs / ps / config / test"
	@echo "dictionary-fetch / dictionary-update / dictionary-status"

test:
	uv run $(if $(wildcard .env),--env-file .env) pytest

up:
	$(COMPOSE) up -d --build

stop:
	$(COMPOSE) stop

down:
	$(COMPOSE) down

build:
	$(COMPOSE) build

logs:
	$(COMPOSE) logs --follow --tail=100

ps:
	$(COMPOSE) ps -a

config:
	$(COMPOSE) config --quiet

.PHONY: dictionary-fetch dictionary-update dictionary-status
dictionary-fetch:
	uv run python -m src.importer fetch

dictionary-update: dictionary-fetch
	uv run python -m src.importer update

dictionary-status:
	uv run python -m src.importer status
