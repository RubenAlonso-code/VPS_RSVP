SHELL := /bin/bash

# Base topology plus the local overlay. Set COMPOSE_EXTRA_FILES to add further overlays.
COMPOSE_FILES := -f compose.yaml -f infra/compose/local.yaml $(COMPOSE_EXTRA_FILES)
COMPOSE := docker compose $(COMPOSE_FILES)

# Production deploy (F9-03, ADR 0049): the host overlay stays beneath the production overlay, so
# ports, limits, and restart policy keep describing THIS host while prod.yaml carries hardening,
# the release migration job, and forced security environment.
PROD_COMPOSE_FILES := $(COMPOSE_FILES) -f infra/compose/prod.yaml
PROD_COMPOSE := docker compose $(PROD_COMPOSE_FILES)

# Tool images are pinned by version, not by `latest`, so a scan result is reproducible and a change in
# a scanner's behaviour is a deliberate upgrade.
GITLEAKS_IMAGE ?= zricethezav/gitleaks:v8.30.1
TRIVY_IMAGE ?= aquasec/trivy:0.75.0
TRIVY_CACHE_VOLUME ?= rsvp-trivy-cache

# Pinned Python tooling lives in a virtualenv that is ignored by git.
VENV := .venv
PY := $(VENV)/bin
PY_REQUIREMENTS := apps/api/requirements.txt apps/api/requirements-dev.txt

.DEFAULT_GOAL := help
.PHONY: help bootstrap build up up-prod down down-prod up-prod-no-build backup verify-backup check-consistency logs ps health shell-api clean-data \
        contracts contracts-check client client-check test-contract \
        tools lint format typecheck test secrets audit scan-images ci checks \
        migrate migration seed storage-cleanup test-schema test-storage test-jobs test-e2e test-smoke

help: ## Show the available targets
	@echo "RSVP — available targets:"
	@grep -hE '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | sort | awk 'BEGIN{FS=":.*?## "}{printf "  \033[36m%-15s\033[0m %s\n", $$1, $$2}'
	@echo
	@echo "Not implemented yet: test-e2e, test-smoke."
	@echo "Run 'make <target>' to see which package owns it."

# --- environment (F0-02) -----------------------------------------------------------------------

bootstrap: ## Create .env with locally generated secrets and check prerequisites
	@scripts/bootstrap.sh

build: ## Build the container images
	$(COMPOSE) build

up: ## Start the stack in the background
	$(COMPOSE) up -d --build

up-prod: ## Deploy with the production overlay (F9-03): hardening + release migration job
	$(PROD_COMPOSE) up -d --build

down: ## Stop the stack without deleting data
	$(COMPOSE) down

down-prod: ## Stop the production deployment (same files as up-prod, so it sees `migrate` too)
	$(PROD_COMPOSE) down

up-prod-no-build: ## Start the production stack from the already-built images (rollback path)
	$(PROD_COMPOSE) up -d --no-build

backup: ## Create an encrypted backup (db + objects + metadata) under backups/ (F9-04, ADR 0050)
	./infra/backup/backup.sh

verify-backup: ## Verify a backup's integrity: make verify-backup DIR=backups/<stamp> (default latest)
	./infra/backup/verify.sh $(DIR)

check-consistency: ## Report DB↔storage drift (missing/orphan/mismatch); exit 1 on defects (F9-04)
	$(COMPOSE) run --rm --no-deps -T api python -m app.check_consistency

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

# --- toolchain ---------------------------------------------------------------------------------
# File targets, so a changed requirements file or lockfile reinstalls automatically. `make` decides
# whether anything needs doing; no target has to remind the developer to install something first.

$(VENV)/.installed: $(PY_REQUIREMENTS)
	@echo "Setting up $(VENV) with the pinned tooling ..."
	@test -d $(VENV) || python3 -m venv $(VENV)
	@$(PY)/pip install -q --upgrade pip
	@$(PY)/pip install -q -r apps/api/requirements.txt -r apps/api/requirements-dev.txt
	@touch $@

apps/web/node_modules: apps/web/package.json apps/web/package-lock.json
	@echo "Installing web dependencies ..."
	@npm --prefix apps/web ci --no-audit --no-fund

packages/contracts/node_modules: packages/contracts/package.json packages/contracts/package-lock.json
	@echo "Installing contract dependencies ..."
	@npm --prefix packages/contracts ci --no-audit --no-fund

tools: $(VENV)/.installed apps/web/node_modules packages/contracts/node_modules ## Install the pinned tooling
	@echo "Tooling ready."

# --- quality gates (F0-04) ---------------------------------------------------------------------
# Every gate is a `make` target, and CI calls these same targets. A CI job with its own command line
# would be a second source of truth, and the two would drift.

checks: $(VENV)/.installed ## Run the repository checks: tree, dependency boundaries, documentation links
	@echo "-- repository tree"
	@$(PY)/python scripts/check_repository_tree.py
	@echo "-- dependency boundaries"
	@$(PY)/python scripts/check_dependency_boundaries.py
	@echo "-- documentation links"
	@$(PY)/python scripts/check_doc_links.py

lint: $(VENV)/.installed apps/web/node_modules ## Check formatting and lint Python and TypeScript
	@echo "-- ruff check"
	@$(PY)/ruff check .
	@echo "-- ruff format --check (formatting is verified here, never applied)"
	@$(PY)/ruff format --check .
	@echo "-- eslint"
	@npm --prefix apps/web run lint

format: $(VENV)/.installed ## Apply Python formatting. MUTATES FILES: run before creating a review candidate
	@$(PY)/ruff check --fix .
	@$(PY)/ruff format .

typecheck: $(VENV)/.installed apps/web/node_modules ## Check Python and TypeScript types
	@echo "-- mypy"
	@$(PY)/mypy
	@echo "-- tsc"
	@npm --prefix apps/web run typecheck

test: $(VENV)/.installed ## Run every test suite
	@echo "-- contract compatibility tests"
	@python3 packages/contracts/tests/test_compatibility.py
	@echo "-- fixture tests"
	@python3 packages/test-fixtures/tests/test_fixtures.py
	@echo "-- RSVP engine tests"
	@(cd packages/rsvp-engine && npx vitest run)
	@echo "-- API tests"
	@PYTHONPATH=apps/api $(PY)/python -m pytest apps/api/tests -q

test-contract: test ## Run the contract tests (today the whole suite; unit tests arrive later)

secrets: ## Scan git history for committed secrets
	@echo "-- gitleaks (committed content only)"
	@docker run --rm -v "$(CURDIR):/repo:ro" $(GITLEAKS_IMAGE) git /repo --config /repo/.gitleaks.toml --no-banner

audit: $(VENV)/.installed ## Check dependencies for advisories (gate: high and critical, production only)
	@echo "-- pip-audit: API runtime requirements"
	@$(PY)/pip-audit --requirement apps/api/requirements.txt
	@echo "-- pip-audit: development tooling"
	@$(PY)/pip-audit --requirement apps/api/requirements-dev.txt
	@echo "-- npm audit: production dependencies (web)"
	@npm --prefix apps/web audit --omit=dev --audit-level=high
	@echo "-- npm audit: production dependencies (contracts)"
	@npm --prefix packages/contracts audit --audit-level=high
	@echo "-- npm audit: full tree, REPORT ONLY (dev-only advisories with no upstream fix)"
	@npm --prefix apps/web audit --audit-level=high || \
		echo "   informational only: dev-only advisories are reported, not gated. See ADR 0008."

scan-images: ## Scan the built images for critical vulnerabilities that have a fix
	@for image in rsvp-api:latest rsvp-web:latest; do \
		echo "-- $$image"; \
		docker run --rm \
			-v /var/run/docker.sock:/var/run/docker.sock \
			-v $(TRIVY_CACHE_VOLUME):/root/.cache \
			$(TRIVY_IMAGE) image --severity CRITICAL --ignore-unfixed --exit-code 1 \
				--no-progress --scanners vuln $$image || exit 1; \
	done

ci: checks lint typecheck test contracts-check secrets audit ## Run every gate that runs locally, exactly as CI does
	@echo
	@echo "All quality gates passed."

# --- database (F1-02) ---------------------------------------------------------------------------
# Migrations and seeding run inside the API container, like the contract export: one image, one
# source of truth, no host-side Python dependency (ADR 0011). The image carries only app/, so
# alembic.ini and migrations/ are volume-mounted read-only, exactly like the schema tests mount
# apps/api.

# The revision message for `make migration`, overridable per invocation.
MSG ?= describe the change

migrate: ## Apply database migrations up to head inside the API container
	$(COMPOSE) run --rm --no-deps -T \
		-v "$(PWD)/apps/api/alembic.ini:/app/alembic.ini:ro" \
		-v "$(PWD)/apps/api/migrations:/app/migrations:ro" \
		api alembic upgrade head

migration: ## Generate a new Alembic revision (set the message with: make migration MSG="what it changes")
	@echo "Writing an empty revision to apps/api/migrations/versions/. Open the generated file and:"
	@echo "  - fill in upgrade() and downgrade() (downgrade drops what upgrade created, see ADR 0011);"
	@echo "  - keep the module docstring's schema rationale current."
	$(COMPOSE) run --rm --no-deps -T \
		-v "$(PWD)/apps/api/alembic.ini:/app/alembic.ini:ro" \
		-v "$(PWD)/apps/api/migrations:/app/migrations:ro" \
		api alembic revision -m "$(MSG)"

seed: ## Seed the database with synthetic tenants and users (idempotent, no private data)
	$(COMPOSE) run --rm --no-deps -T api python -m app.seed

storage-cleanup: ## Expire overdue uploads and remove their stored parts (the entrypoint F1-04 will schedule)
	$(COMPOSE) run --rm --no-deps -T api python -m app.cleanup

test-schema: ## Run the schema tests against the compose PostgreSQL (they build their own throwaway database)
	$(COMPOSE) build api
	$(COMPOSE) run --rm --no-deps -T -v "$(PWD)/apps/api:/src:ro" api sh -c "cd /src && python tests/test_schema.py"

test-storage: ## Run the S3 adapter contract tests against the compose Garage (random per-run prefix)
	$(COMPOSE) build api
	$(COMPOSE) run --rm --no-deps -T -v "$(PWD)/apps/api:/src:ro" api sh -c "cd /src && python tests/test_s3_contract.py"

test-jobs: ## Run the job lifecycle integration tests against real Redis and a throwaway database
	$(COMPOSE) build api
	$(COMPOSE) run --rm --no-deps -T -v "$(PWD)/apps/api:/src:ro" api sh -c "cd /src && python tests/test_jobs_broker.py"

test-content: ## Run the content range-read container tests against the compose PostgreSQL
	$(COMPOSE) build api
	$(COMPOSE) run --rm --no-deps -T -v "$(PWD)/apps/api:/src:ro" api sh -c "cd /src && python tests/test_content_container.py"

test-ingestion: ## Run the ingestion container tests against the compose PostgreSQL (throwaway database)
	$(COMPOSE) build api
	$(COMPOSE) run --rm --no-deps -T -v "$(PWD)/apps/api:/src:ro" api sh -c "cd /src && python tests/test_ingestion_container.py"

test-deletion: ## Run the deletion/dedup container tests against the compose PostgreSQL (throwaway database)
	$(COMPOSE) build api
	$(COMPOSE) run --rm --no-deps -T -v "$(PWD)/apps/api:/src:ro" api sh -c "cd /src && python tests/test_deletion_container.py"

test-reading: ## Run the reading-store container tests against the compose PostgreSQL (throwaway database)
	$(COMPOSE) build api
	$(COMPOSE) run --rm --no-deps -T -v "$(PWD)/apps/api:/src:ro" api sh -c "cd /src && python tests/test_reading_container.py"

# The VS1 browser acceptance journey (package F3-06): it drives the real compose stack, so it
# requires the stack to be up (`make up`) and rebuilds nothing itself.
BASE_URL ?= http://127.0.0.1:8080

test-e2e: ## Run the Playwright VS1 acceptance journey against the running compose stack
	npx playwright install --with-deps chromium > /dev/null 2>&1 || true
	E2E_BASE_URL=$(BASE_URL) npx playwright test e2e/vs1.spec.ts

test-smoke: ## Check that the composed stack is alive (proxy health)
	@echo "Checking $(BASE_URL)/api/healthz ..."
	@code=$$(curl -s -o /dev/null -w "%{http_code}" $(BASE_URL)/api/healthz); \
	if [ "$$code" != "200" ]; then \
		echo "FAIL: /api/healthz answered $$code (is the stack up? 'make up')"; exit 1; \
	fi; \
	echo "OK: stack healthy"
