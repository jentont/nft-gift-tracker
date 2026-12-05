import asyncio

from telethon import TelegramClient
from telethon.sessions import StringSession

from app.config import settings


async def main():
    config = settings()
    if config.api_id <= 0 or not config.api_hash.get_secret_value():
        raise SystemExit("Заполните API_ID и API_HASH в .env.")
    client = TelegramClient(StringSession(), config.api_id, config.api_hash.get_secret_value())
    try:
        await client.start()
        print("TELEGRAM_SESSION=" + client.session.save())
    finally:
        await client.disconnect()


if __name__ == "__main__":
    asyncio.run(main())
