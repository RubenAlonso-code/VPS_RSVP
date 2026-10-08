SHELL := /bin/bash

# Base topology plus the local overlay. Set COMPOSE_EXTRA_FILES to add further overlays.
COMPOSE_FILES := -f compose.yaml -f infra/compose/local.yaml $(COMPOSE_EXTRA_FILES)
COMPOSE := docker compose $(COMPOSE_FILES)

.DEFAULT_GOAL := help
.PHONY: help bootstrap build up down logs ps health shell-api clean-data \
        contracts contracts-check client client-check test-contract \
        migrate migration seed lint typecheck test test-e2e test-smoke

help: ## Show the available targets
	@echo "RSVP — available targets:"
	@grep -hE '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | sort | awk 'BEGIN{FS=":.*?## "}{printf "  \033[36m%-14s\033[0m %s\n", $$1, $$2}'
	@echo
	@echo "Not implemented yet: migrate, migration, seed, lint, typecheck, test, test-e2e, test-smoke."
	@echo "Run 'make <target>' to see which package owns it."

bootstrap: ## Create .env with locally generated secrets and check prerequisites
	@scripts/bootstrap.sh

build: ## Build the container images
	$(COMPOSE) build

up: ## Start the stack in the background
	$(COMPOSE) up -d --build

down: ## Stop the stack without deleting data
	$(COMPOSE) down

logs: ## Follow application logs
	$(COMPOSE) logs -f --tail=100

ps: ## List services and their state
	$(COMPOSE) ps -a

health: ## Report per-service health and verify the entrypoint end to end
	@scripts/healthcheck.sh

shell-api: ## Open a shell inside the API container
	$(COMPOSE) exec api /bin/sh

clean-data: ## DESTRUCTIVE: remove local volumes after confirmation
	@read -r -p "This deletes all local RSVP data (database, Redis, object storage). Type 'yes' to continue: " reply; \
	if [ "$$reply" = "yes" ]; then \
		$(COMPOSE) down -v; \
		echo "Local volumes removed."; \
	else \
		echo "Aborted. Nothing was removed."; \
	fi

# --- contract workflow (F0-03) -----------------------------------------------------------------

contracts: ## Regenerate the golden OpenAPI contract from the application
	$(COMPOSE) build api
	$(COMPOSE) run --rm --no-deps -T api python -m app.contract > packages/contracts/openapi.json
	@echo "regenerated packages/contracts/openapi.json — review the diff"

contracts-check: ## Verify the contract has not drifted, then classify compatibility
	@scripts/check-contracts.sh

client: ## Generate the TypeScript types from the contract
	npm --prefix packages/contracts run generate

client-check: client ## Type-check the web application against the generated contract
	npm --prefix apps/web run typecheck

test-contract: ## Run contract tests: compatibility fixtures and the API error envelope
	@echo "-- comparator tests (standard library)"
	@python3 packages/contracts/tests/test_compatibility.py
	@echo "-- error-envelope tests (API)"
	@test -d .venv || python3 -m venv .venv
	@.venv/bin/pip install -q -r apps/api/requirements.txt -r apps/api/requirements-dev.txt
	@PYTHONPATH=apps/api .venv/bin/python -m pytest apps/api/tests -q

# Targets whose dependencies arrive in a later package. They fail loudly instead of doing nothing,
# so that a documented command never silently succeeds without effect.
migrate migration:
	@echo "ERROR: 'make $@' is not implemented yet."; \
	echo "       Database migrations (Alembic) arrive with Phase 1A — see docs/architecture/PLAN_RSVP.md."; \
	exit 1

seed:
	@echo "ERROR: 'make seed' is not implemented yet."; \
	echo "       Development fixtures arrive with F0-05 (fixtures) and Phase 1A (seeding)."; \
	exit 1

lint typecheck test test-e2e:
	@echo "ERROR: 'make $@' is not implemented yet."; \
	echo "       Tooling and CI arrive with F0-04 — see docs/architecture/PLAN_RSVP.md."; \
	exit 1

test-smoke:
	@echo "ERROR: 'make test-smoke' is not implemented yet."; \
	echo "       Use 'make health' for now; end-to-end smoke tests arrive with F0-04."; \
	exit 1
