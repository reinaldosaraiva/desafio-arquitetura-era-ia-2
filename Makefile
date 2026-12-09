# Atalhos para os comandos documentados no README. Exige Docker Compose v2; `make` sem alvo mostra a lista.
SHELL := /bin/sh
.DEFAULT_GOAL := help
APP_ENV ?= production
export APP_ENV
COMPOSE := docker compose
# A suíte roda como o usuário que a chamou, para o relatório em evals/reports ficar com o dono do repositório.
EVALS := $(COMPOSE) run --rm --build -u $(shell id -u):$(shell id -g) evals

.PHONY: help up down suite gate
help: ## lista os comandos
	@grep -E '^[a-z-]+:.*##' $(MAKEFILE_LIST) | sed -E 's/:.*## */: /'

up: ## sobe o ambiente em production (APP_ENV=development make up sobe em development)
	$(COMPOSE) up -d --build --wait

down: ## derruba o ambiente e apaga o volume do banco (estado inicial)
	$(COMPOSE) down -v

suite: ## roda a suíte e grava um relatório em evals/reports/
	$(EVALS)

gate: ## roda a suíte, compara com evals/baselines/v1-baseline.json e sai com o código do gate
	$(EVALS) python -m evals.run --gate
