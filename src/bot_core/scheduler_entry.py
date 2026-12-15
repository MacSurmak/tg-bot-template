"""Standalone APScheduler worker entrypoint for multi-replica webhook deployments.

Responsibility:
    Runs scheduled cron jobs and timers in a dedicated process when
    `scheduler.standalone_mode: true` is configured, preventing duplicate job
    execution across scaled bot replicas.

Invariants:
    - Shares the exact same `load_settings()`, `DatabaseManager`, `ScreenManager`,
      and `LexiconRegistry` contracts as `main.py`.

Dependencies:
    asyncio, pathlib, signal, sys, aiogram, loguru, bot_core.*.

Extension Point:
    Register business cron jobs (e.g. daily morning digest) on `scheduler_manager`
    inside `run_scheduler()`.
"""

from __future__ import annotations

import asyncio
import signal
import sys
from pathlib import Path

from aiogram import Bot
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from loguru import logger

from bot_core.config.settings import Settings, load_settings
from bot_core.domain.exceptions import StartupValidationError
from bot_core.infrastructure.db.engine import DatabaseManager
from bot_core.infrastructure.scheduler.runner import SchedulerManager
from bot_core.lexicon.loader import load_lexicon
from bot_core.logging_setup import configure_logging
from bot_core.presentation.messaging.screen_manager import ScreenManager


def _resolve_locales_dir() -> Path:
    """Resolves the locales directory cleanly regardless of current working directory."""
    cwd_locales = Path("locales")
    if cwd_locales.is_dir():
        return cwd_locales
    return Path(__file__).resolve().parents[2] / "locales"


async def run_scheduler(settings: Settings) -> None:
    """Bootstraps DB, Bot, ScreenManager, and APScheduler until SIGTERM."""
    configure_logging(settings.app.log_level, log_file=settings.app.log_file)
    logger.info("Starting standalone scheduler worker for {}", settings.app.name)

    lexicon = load_lexicon(
        _resolve_locales_dir(),
        languages=settings.telegram.supported_languages,
        default_language=settings.telegram.default_language,
    )
    db_manager = DatabaseManager(
        settings.secrets.db_dsn.get_secret_value(),
        settings.database,
    )
    await db_manager.verify_connectivity()

    bot = Bot(
        token=settings.secrets.bot_token.get_secret_value(),
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    screen_manager = ScreenManager(
        bot=bot,
        session_factory=db_manager.session_factory,
        lexicon=lexicon,
    )
    _ = screen_manager  # Extension point: pass screen_manager to registered cron jobs

    scheduler_manager = SchedulerManager(settings.tz)
    scheduler_manager.start()

    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except NotImplementedError:
            logger.debug("Signal handler unsupported for {}", sig)

    try:
        await stop_event.wait()
    finally:
        scheduler_manager.shutdown()
        await bot.session.close()
        await db_manager.dispose()
        logger.info("Standalone scheduler stopped cleanly")


def main() -> None:
    """CLI entrypoint for standalone scheduler worker."""
    try:
        settings = load_settings()
        asyncio.run(run_scheduler(settings))
    except StartupValidationError as exc:
        logger.critical("Scheduler startup validation failed: {}", exc)
        sys.exit(1)
    except KeyboardInterrupt:
        logger.info("Scheduler stopped via KeyboardInterrupt")


if __name__ == "__main__":
    main()
