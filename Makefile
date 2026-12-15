.PHONY: lint typecheck test check migrate up-local up-ext

lint:
	ruff check src tests

typecheck:
	mypy src

test:
	pytest

check: lint typecheck test

migrate:
	alembic upgrade head

up-local:
	docker compose --profile local-db up -d --build

up-ext:
	docker compose up -d --build
