# tg-bot-template

Production-ready, strictly typed **aiogram 3.x** Telegram bot template designed to host any business logic cleanly without rewriting infrastructure.

## Core Guarantees
- **Single-Active-Screen UI (`ScreenManager`)**: strictly one interactive message with buttons per chat, always at the bottom of the screen, surviving bot restarts (`users.active_screen_msg_id`), with per-chat locking and `>48h` `edit_reply_markup(None)` fallback.
- **Strict Configuration Split**: `.env` for secrets/DSN only, `config.yaml` for non-secret settings, validated via Pydantic v2 at startup.
- **Database Flexibility**: `SQLAlchemy 2.x async` + `Alembic` + `AwareDateTime` (UTC in DB, configured timezone in Python). Run with local Postgres via `docker compose --profile local-db up` or connect directly to external homelab PostgreSQL via `DB_DSN`.
- **Internal Redis**: private sidecar (AOF enabled, zero exposed ports), single `redis.asyncio.Redis` client with key namespaces (`fsm:`, `flood:`, `cb_lock:`, `ucache:`, `err_alert:`), and FSM TTLs.
- **Modular Validated Locales**: `locales/{ru,en}/{common,admin,errors}.yaml` validated at startup for 100% key and `{placeholder}` parity.
- **Resilience & Observability**: global `dp.errors` with debounced admin alerts, `my_chat_member` block tracking, HTML-safe 4096-char message splitter, `TelegramRetryAfter` handling, `/health/live` & `/health/ready`, `APScheduler`, and `ruff` + `mypy --strict` + `pytest-asyncio`.

## Quick Start
1. Copy `.env.example` -> `.env` and `config.example.yaml` -> `config.yaml`.
2. Fill in `BOT_TOKEN`, `DB_DSN`, and `telegram.admin_ids`.
3. Run locally with Docker Compose:
   - With bundled Postgres: `make up-local`
   - With external Postgres: `make up-ext`
4. Verify code quality: `make check`.

## Extending with Business Logic
1. Add domain models in `src/bot_core/domain/` and create an Alembic revision (`alembic revision --autogenerate -m "..."`).
2. Add repositories in `src/bot_core/infrastructure/db/repos/` and external API clients in `src/bot_core/infrastructure/`.
3. Add localized strings in `locales/{ru,en}/` and extend `LexiconSchema` in `src/bot_core/lexicon/schema.py`.
4. Register new routers in `src/bot_core/presentation/handlers/__init__.py` (always before `fallback_router`) and scheduled jobs in `src/bot_core/infrastructure/scheduler/runner.py`.
