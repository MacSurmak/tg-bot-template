.PHONY: lint typecheck test cov check gen-secrets migrate up-local up-local-api up-ext

lint:
	ruff check src tests migrations

typecheck:
	mypy src

test:
	pytest

cov:
	pytest --cov=bot_core --cov-report=term-missing

check: lint typecheck cov

# Generates URL-safe DB password, webhook secret token, and valid Fernet key for .env
gen-secrets:
	@python3 -c 'import secrets; from cryptography.fernet import Fernet; \
	print("# Paste these into your .env:"); \
	print(f"DB_PASSWORD={secrets.token_urlsafe(24)}"); \
	print(f"WEBHOOK_SECRET={secrets.token_urlsafe(32)}"); \
	print(f"ENCRYPTION_KEY={Fernet.generate_key().decode()}")'

migrate:
	alembic upgrade head

up-local:
	docker compose --profile local-db up -d --build

up-local-api:
	docker compose --profile local-db --profile local-api up -d --build

up-ext:
	docker compose up -d --build
