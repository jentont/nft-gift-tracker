import asyncio
from time import time

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from aiogram.types import BufferedInputFile, InlineKeyboardButton, InlineKeyboardMarkup
from loguru import logger
from sqlalchemy import select, update

from app.cards.render import render
from app.db.models import Delivery, Gift


async def deliver(sessions, bot: Bot, font: str | None) -> None:
    while True:
        try:
            if await deliver_one(sessions, bot, font):
                continue
        except Exception as exc:
            logger.warning("Ошибка очереди уведомлений ({})", type(exc).__name__)
        await asyncio.sleep(1)


async def deliver_one(sessions, bot: Bot, font: str | None) -> bool:
    async with sessions() as session:
        row = (await session.execute(
            select(Delivery, Gift).join(Gift, Gift.id == Delivery.gift_id)
            .where(Delivery.status == "pending", Delivery.available_at <= time())
            .order_by(Delivery.available_at, Delivery.gift_id, Delivery.user_id).limit(1)
        )).first()
    if row is None:
        return False

    delivery, gift = row
    key = (Delivery.user_id == delivery.user_id, Delivery.gift_id == gift.id)
    try:
        png = await asyncio.to_thread(render, gift, font)
    except Exception as exc:
        async with sessions.begin() as session:
            await session.execute(update(Delivery).where(*key, Delivery.status == "pending")
                                  .values(available_at=time() + 60))
        logger.warning("Ошибка рендера подарка {} ({})", gift.id, type(exc).__name__)
        return True

    async with sessions.begin() as session:
        claimed = await session.scalar(
            update(Delivery).where(*key, Delivery.status == "pending", Delivery.available_at <= time())
            .values(status="sending").returning(Delivery.gift_id)
        )
    if claimed is None:
        return True

    available_at = 0.0
    status = "sent"
    try:
        await bot.send_photo(
            delivery.user_id, BufferedInputFile(png, filename=f"{gift.collection}-{gift.number}.png"),
            caption=f"{gift.title[:200]} · #{gift.number}",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="Открыть подарок", url=gift.url)]
            ]),
        )
    except TelegramRetryAfter as exc:
        status = "pending"
        available_at = time() + exc.retry_after + 1
        async with sessions.begin() as session:
            await session.execute(update(Delivery).where(Delivery.status == "pending",
                                  Delivery.available_at < available_at)
                                  .values(available_at=available_at))
    except (TelegramForbiddenError, TelegramBadRequest) as exc:
        status = "failed"
        logger.warning("Telegram отклонил отправку подарка {} ({})", gift.id, type(exc).__name__)
    except Exception as exc:
        status = "uncertain"
        logger.warning("Результат отправки подарка {} неизвестен ({})", gift.id, type(exc).__name__)

    async with sessions.begin() as session:
        await session.execute(update(Delivery).where(*key).values(status=status, available_at=available_at))
    return True
