import asyncio
import sys

from aiogram import Bot, Dispatcher
from aiogram.fsm.storage.memory import SimpleEventIsolation
from aiogram.types import BotCommand
import httpx
from loguru import logger
from telethon import TelegramClient
from telethon.sessions import StringSession

from app.bot.delivery import deliver
from app.bot.handlers import build_router
from app.config import settings
from app.db.session import database
from app.tracker.scanner import Scanner
from app.tracker.source import GiftSource


async def main():
    config = settings()
    logger.remove()
    logger.add(sys.stderr, level=config.log_level, diagnose=False)
    if not (config.bot_token.get_secret_value() and config.api_id > 0
            and config.api_hash.get_secret_value() and config.telegram_session.get_secret_value()):
        raise SystemExit("Заполните BOT_TOKEN, API_ID, API_HASH и TELEGRAM_SESSION в .env")

    engine, sessions = database(config.database_url)
    client = TelegramClient(
        StringSession(config.telegram_session.get_secret_value()),
        config.api_id, config.api_hash.get_secret_value(),
        flood_sleep_threshold=0, request_retries=0, receive_updates=False,
    )
    try:
        await client.connect()
        account = await client.get_me()
        if account is None or account.bot:
            raise SystemExit("TELEGRAM_SESSION должна принадлежать авторизованному пользователю Telegram")
        async with Bot(config.bot_token.get_secret_value()) as bot, httpx.AsyncClient(timeout=10) as http:
            dispatcher = Dispatcher(events_isolation=SimpleEventIsolation())
            dispatcher.include_router(build_router(sessions))
            await bot.set_my_commands([
                BotCommand(command="start", description="Открыть меню"),
                BotCommand(command="cancel", description="Выйти из редактора"),
            ])
            scanner = Scanner(sessions, GiftSource(client, http, config), config)
            async with asyncio.TaskGroup() as group:
                workers = (
                    group.create_task(scanner.run()),
                    group.create_task(deliver(sessions, bot, config.card_font)),
                )
                try:
                    await dispatcher.start_polling(bot, close_bot_session=False, handle_as_tasks=False)
                finally:
                    for worker in workers:
                        worker.cancel()
    finally:
        await client.disconnect()
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
