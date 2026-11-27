UV ?= uv
DOCKER_UV ?= docker run --rm --network host -u "$(shell id -u):$(shell id -g)" -e HOME=/tmp -e UV_CACHE_DIR=/tmp/uv-cache -v "$(PWD)":/app -w /app ghcr.io/astral-sh/uv:python3.12-bookworm
COMPOSE ?= docker compose

.PHONY: sync lock lint typecheck test check migrate run docker-sync docker-lock docker-check docker-migrate docker-run docker-build

sync:
	$(UV) sync --extra dev

lock:
	$(UV) lock

lint:
	$(UV) run ruff check .

typecheck:
	$(UV) run mypy src/nexo

test:
	$(UV) run pytest -q

check: lint typecheck test

migrate:
	$(UV) run alembic upgrade head

run:
	$(UV) run uvicorn nexo.main:app --reload --port 8000

docker-sync:
	$(DOCKER_UV) uv sync --extra dev

docker-lock:
	$(DOCKER_UV) uv lock

docker-check:
	$(DOCKER_UV) sh -c "uv sync --extra dev && uv run ruff check . && uv run mypy src/nexo && uv run pytest -q"

docker-migrate:
	docker run --rm --network host --env-file .env -u "$(shell id -u):$(shell id -g)" -e HOME=/tmp -e UV_CACHE_DIR=/tmp/uv-cache -v "$(PWD)":/app -w /app \
		ghcr.io/astral-sh/uv:python3.12-bookworm \
		sh -c "uv sync --extra dev && uv run alembic upgrade head"

docker-run:
	docker run --rm -it --network host --env-file .env -v "$(PWD)":/app -w /app \
		ghcr.io/astral-sh/uv:python3.12-bookworm \
		sh -c "uv sync --extra dev && uv run uvicorn nexo.main:app --host 0.0.0.0 --port 8000"

docker-build:
	docker build -t nexo-backend:dev .

seed-dev:
	$(UV) run python scripts/seed_dev.py

migrate-test:
	$(UV) run python scripts/migrate_test.py

docker-seed-dev:
	$(DOCKER_UV) sh -c "uv sync --extra dev && uv run python scripts/seed_dev.py"

seed-acme:
	$(UV) run python scripts/seed_acme.py

seed: seed-acme

reset-acme:
	NEXO_RESET_CONFIRM=1 $(UV) run python scripts/reset_acme.py

bootstrap-platform-admin:
	NEXO_BOOTSTRAP_CONFIRM=CREATE $(UV) run python scripts/create_platform_admin.py

reset-tenant-totp:
	NEXO_RESET_CONFIRM=RESET $(UV) run python scripts/reset_tenant_totp.py --tenant "$${NEXO_TENANT_SLUG}" --email "$${NEXO_TENANT_EMAIL}" --reason "$${NEXO_RESET_REASON:-Break-glass: tenant admin lost TOTP access}"

reset-platform-totp:
	NEXO_RESET_CONFIRM=RESET $(UV) run python scripts/reset_platform_totp.py

reset: reset-acme seed

verify-acme:
	$(UV) run python scripts/verify_acme.py

demo:
	$(COMPOSE) up -d --build
	$(MAKE) seed
	$(MAKE) verify-acme

docker-seed-acme:
	$(DOCKER_UV) sh -c "uv sync --extra dev && uv run python scripts/seed_acme.py"

docker-verify-acme:
	$(DOCKER_UV) sh -c "uv sync --extra dev && uv run python scripts/verify_acme.py"

docker-migrate-test:
	$(DOCKER_UV) sh -c "uv sync --extra dev && uv run python scripts/migrate_test.py"
