.PHONY: install lint format typecheck test test-cov migrate auth reader mcp compose-up compose-down logs backup db-check

install:
	uv sync --frozen --extra dev
lint:
	uv run ruff check src tests migrations && uv run ruff format --check src tests migrations
format:
	uv run ruff check --fix src tests migrations && uv run ruff format src tests migrations
typecheck:
	uv run mypy src
test:
	uv run pytest
test-cov:
	uv run pytest --cov --cov-report=term-missing
migrate:
	uv run alembic upgrade head
auth:
	uv run tgjob auth login
reader:
	uv run tgjob-reader
mcp:
	uv run tgjob-mcp
compose-up:
	docker compose up -d --build
compose-down:
	docker compose down
logs:
	docker compose logs -f
backup:
	uv run tgjob db backup backups
db-check:
	uv run tgjob db check

