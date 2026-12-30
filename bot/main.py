from __future__ import annotations

import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.fsm.storage.redis import DefaultKeyBuilder, RedisStorage

from bot.config import load_config
from bot.handlers import setup_routers
from bot.health import start_health_server
from bot.middlewares import AccessControlMiddleware
from bot.scheduler import create_scheduler, run_reminder_check
from bot.storage import RedisGameStorage, create_storage

logger = logging.getLogger(__name__)


async def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )

    config = load_config()
    storage = create_storage(config)
    await storage.init()

    bot = Bot(
        token=config.bot_token,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )

    if isinstance(storage, RedisGameStorage):
        fsm_storage = RedisStorage(
            redis=storage.redis,
            key_builder=DefaultKeyBuilder(prefix=f"{config.redis_key_prefix}:fsm"),
        )
    else:
        fsm_storage = MemoryStorage()

    dp = Dispatcher(storage=fsm_storage)

    # Inject shared dependencies into all handlers and middlewares
    dp["db"] = storage
    dp["config"] = config

    access_middleware = AccessControlMiddleware()
    dp.message.outer_middleware(access_middleware)
    dp.callback_query.outer_middleware(access_middleware)

    dp.include_router(setup_routers())

    scheduler = create_scheduler(bot, storage, config)
    scheduler.start()

    # Run an immediate daytime check on startup/wake-up from Render sleep
    try:
        await run_reminder_check(bot, storage, config, enforce_daytime=True)
    except Exception:
        logger.exception("Startup reminder check failed")

    health_runner = await start_health_server(config.port, storage)

    logger.info(
        "Bot started (backend=%s, prefix=%s, timezone=%s, admins=%s, port=%s)",
        storage.backend_name,
        config.redis_key_prefix,
        config.timezone_name,
        config.admin_ids,
        config.port,
    )
    try:
        await dp.start_polling(bot)
    finally:
        scheduler.shutdown(wait=False)
        await health_runner.cleanup()
        await bot.session.close()
        await storage.close()


if __name__ == "__main__":
    asyncio.run(main())
