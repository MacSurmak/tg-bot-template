# AI Agent & Developer Contract (`tg-bot-template`)

Read this file BEFORE creating or modifying any module in a project forked from `tg-bot-template`.

## 1. Non-Negotiable Architectural Invariants
1. **Strict Acyclic Dependency Graph:**
   `domain -> config -> lexicon -> infrastructure -> application -> presentation -> main`
   - Never import `presentation` or `infrastructure` inside `domain`.
   - Never introduce circular imports or lazy function-body imports (`ruff` enforces `PLC0415`).
2. **Single DB Session & Single User Load per Update:**
   - `DbSessionMiddleware` opens **one** `AsyncSession` per update (`data["session"]`).
   - `UserContextMiddleware` loads/provisions **one** `User` (`data["user"]`), injects `data["lang"]` and `data["responder"]`, and debounces `last_seen_at` in Redis.
   - **FORBIDDEN:** opening a second `AsyncSession` inside middlewares/filters, executing raw SQL string interpolation, or writing a monolithic `storage.py` with global mutable state.
3. **Database & Migrations:**
   - Store all timestamps strictly in **UTC** (`DateTime(timezone=True)`). Format for display via `format_user_dt(dt, user_timezone=user.timezone)`.
   - All schema changes go through Alembic (`migrations/versions/`) with models imported in `migrations/env.py`. Never use `Base.metadata.create_all()` in runtime code.
   - Connection settings use the uniform 5-field `.env` contract (`DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`). Never duplicate passwords or put secrets in `config.yaml`.
4. **Redis Sidecar Only:**
   - Internal `redis` container (AOF enabled, no `ports:` exposed on host).
   - Namespace every new key in `RedisKeys` (`src/bot_core/infrastructure/redis/client.py`).
5. **Single-Active-Bottom-Screen UI Invariant (`ScreenManager`):**
   - Never call `message.answer()`, `bot.send_message()`, or `delete_message()` directly in feature handlers for interactive screens.
   - Always render interactive screens (text, photo, or document) via `await responder.show_screen(...)` or `await screen_manager.push_screen(...)` (for background/cron pushes).
   - Use `responder.send_to(...)` / `screen_manager.send_notice(...)` ONLY for non-interactive notifications without buttons.
6. **Lexicon SSOT:**
   - **Zero** hardcoded user-facing strings in handlers, keyboards, or services.
   - Declare keys in `src/bot_core/lexicon/schema.py` and populate every language under `locales/{lang}/*.yaml` (`loader.py` enforces 100% key and `{placeholder}` parity at startup).
7. **Async Purity & Fail-Fast:**
   - Zero blocking I/O inside `async def` (`ruff` enforces `ASYNC`). Use the shared `httpx.AsyncClient` or `aiofiles`.
   - Load config explicitly via `load_settings()` in `main.py` — zero side effects on import, zero auto-writing `.env`.

## 2. Where to Add New Business Logic (Extension Map)
Do **not** rewrite core middleware, `ScreenManager`, or `main.py` plumbing. Plug new features into the existing layers:

| Feature Component | Exact Location | How to Wire |
| :--- | :--- | :--- |
| New DB tables / columns | `src/bot_core/domain/<feature>.py` | Import model in `migrations/env.py`, generate Alembic revision |
| DB queries / CRUD | `src/bot_core/infrastructure/db/repos/<feature>_repo.py` | Accept `AsyncSession` in `__init__`; use SQLAlchemy 2.x `select()`/`update()` |
| External HTTP / LLM / API adapters | `src/bot_core/infrastructure/clients/<service>.py` | Inject the managed `httpx.AsyncClient` created in `main.py` |
| Business use cases / orchestration | `src/bot_core/application/<feature>.py` | Pure async services combining repos + external clients |
| UI strings & translations | `src/bot_core/lexicon/schema.py` + `locales/{ru,en}/<feature>.yaml` | Attach new frozen Pydantic section to `LexiconSchema` |
| Callbacks & FSM states | `src/bot_core/presentation/callbacks.py` & `states.py` | Short unique `CallbackData` prefixes (<64 bytes total) |
| Keyboards & handlers | `src/bot_core/presentation/keyboards/` & `handlers/<feature>.py` | Register router in `handlers/__init__.py` BEFORE `fallback.router` |
| Scheduled / cron jobs | `src/bot_core/infrastructure/scheduler/runner.py` | Register via `scheduler_manager.add_cron_job(...)` in `main.py` / `scheduler_entry.py` |

## 3. Verification Gate
Before committing or shipping any change, all three checks must pass with **0 errors**:
- `make test-docker` (runs `ruff check`, `mypy --strict src`, and `pytest --cov` inside `python:3.14-slim`)
- `devtool check src/ migrations/ tests/` (when `devtool` is used with project packages)
