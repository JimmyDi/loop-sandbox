.PHONY: setup install check check-sensitive check-docker-context specs package build up smoke mcp rotation integration lifecycle agent down desktop desktop-base echo webkit

LOOP_BRAND_DIR ?= $(wildcard .loop-sandbox/desktop-brand)
export LOOP_BRAND_DIR

COMPOSE = docker compose --env-file .env -f deploy/compose.yaml
setup:
	python3 scripts/setup.py
install:
	uv sync --frozen
check:
	uv run ruff check .
	uv run ruff format --check .
	uv run pytest -q tests/unit
	uv run python scripts/check_architecture.py
	uv run python scripts/export_specs.py --check
	uv run python scripts/check_content.py
	uv run python scripts/check_sensitive.py --tracked-paths
check-sensitive:
	python3 scripts/check_sensitive.py --range "$(BASE_SHA)" "$(HEAD_SHA)"
check-docker-context:
	docker build --no-cache -f - . < docker/context-check.Dockerfile
specs:
	uv run python scripts/export_specs.py
package:
	uv build
	uv run python scripts/verify_package.py
build:
	docker build -f docker/worker.Dockerfile -t loop-sandbox-worker:local .
	$(COMPOSE) build
desktop-base:
	docker build -f docker/worker.Dockerfile -t loop-sandbox-worker:local .
	docker build -f docker/desktop.Dockerfile -t loop-sandbox-desktop:base .
desktop: desktop-base
	@if [ -n "$$LOOP_BRAND_DIR" ]; then \
		docker build -f docker/desktop-brand.Dockerfile \
			--build-arg DESKTOP_BASE=loop-sandbox-desktop:base \
			-t loop-sandbox-desktop:local "$$LOOP_BRAND_DIR"; \
	else \
		docker tag loop-sandbox-desktop:base loop-sandbox-desktop:local; \
	fi
webkit:
	sh scripts/check_webkit.sh
up:
	$(COMPOSE) up -d --wait
smoke:
	python3 tests/integration/smoke.py
echo:
	uv run python tests/integration/echo.py
mcp:
	uv run python tests/integration/mcp_sessions.py
rotation:
	uv run python tests/integration/token_rotation.py
# Enforce sequencing even with make -j.
integration:
	$(MAKE) smoke
	$(MAKE) mcp
	$(MAKE) rotation
	$(MAKE) lifecycle
lifecycle:
	python3 tests/integration/lifecycle.py
agent:
	python3 tests/integration/smoke.py --agent
down:
	$(COMPOSE) down
