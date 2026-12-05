from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from time import time
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock

from aiogram.exceptions import TelegramNetworkError
from aiogram.methods import SendPhoto
from PIL import Image
from sqlalchemy import select, update
from telethon.tl import types

from app.bot.delivery import deliver_one
from app.bot.handlers import parse_range
from app.cards.render import render
from app.config import Settings
from app.db.models import Base, Collection, Delivery, Gap, Gift, Rule
from app.db.session import database
from app.filters.engine import Conditions, matches
from app.tracker.scanner import Scanner
from app.tracker.source import from_mtproto, from_public_page


def gift(number):
    return Gift(
        collection="TestGift", title="Тестовый подарок", number=number, model="Pumpkin",
        model_rarity=1.5, backdrop="Onyx Black", backdrop_rarity=2,
        colors={"center": 0x1C2833}, symbol="Star", symbol_rarity=0.5,
        owner=None, url=f"https://t.me/nft/TestGift-{number}",
    )


class ParsingTests(unittest.TestCase):
    def test_public_page(self):
        html = """
        <div class="tgme_gift_title">Test Gift</div><div>Collectible #777</div>
        <div style="--center-color: #123abc"></div>
        <table>
          <tr><th>Owner</th><td>Alice</td></tr>
          <tr><th>Model</th><td>Pumpkin <span>1.5%</span></td></tr>
          <tr><th>Backdrop</th><td>Onyx Black <span>2%</span></td></tr>
          <tr><th>Symbol</th><td>Star <span>0.5%</span></td></tr>
        </table>
        """
        parsed = from_public_page(html, "TestGift", 777)
        self.assertEqual((parsed.number, parsed.model, parsed.model_rarity, parsed.owner),
                         (777, "Pumpkin", 1.5, "Alice"))
        self.assertEqual(parsed.colors, {"center": 0x123ABC})
        with self.assertRaises(ValueError):
            from_public_page(html, "TestGift", 778)

    def test_mtproto_attributes(self):
        document = types.DocumentEmpty(id=1)
        raw_gift = types.StarGiftUnique(
            id=5, gift_id=10, title="Test Gift", slug="TestGift-777", num=777,
            attributes=[
                types.StarGiftAttributeModel("Pumpkin", document, types.StarGiftAttributeRarity(15)),
                types.StarGiftAttributeBackdrop("Onyx Black", 1, 0x322212, 0, 0, 0,
                                                types.StarGiftAttributeRarity(20)),
                types.StarGiftAttributePattern("Star", document, types.StarGiftAttributeRarity(5)),
            ],
            availability_issued=777, availability_total=1000, owner_name="Alice",
        )
        parsed = from_mtproto(SimpleNamespace(gift=raw_gift, users=[], chats=[]), "testgift", 777)
        self.assertEqual((parsed.model_rarity, parsed.colors["center"], parsed.owner), (1.5, 0x322212, "Alice"))

    def test_filters_and_card(self):
        low, high = parse_range("<1000")
        rule = Conditions(collection="testgift", backdrops=["onyx black", "Gold"],
                          model="pumpkin", symbol="star", max_model_rarity=1.5,
                          min_number=low, max_number=high, pretty_only=True)
        self.assertTrue(matches(rule, gift(777)))
        self.assertFalse(matches(rule, gift(1234)))
        self.assertFalse(matches(rule, gift(123)))
        unknown = gift(777)
        unknown.model_rarity = None
        self.assertFalse(matches(rule, unknown))
        with Image.open(BytesIO(render(gift(777)))) as picture:
            self.assertEqual((picture.format, picture.size), ("PNG", (900, 600)))


class ScannerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = TemporaryDirectory()
        path = Path(self.temp.name).as_posix() + "/test.db"
        self.engine, self.sessions = database(f"sqlite+aiosqlite:///{path}")
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    async def asyncTearDown(self):
        await self.engine.dispose()
        self.temp.cleanup()

    async def test_gaps_restart_and_unique_delivery(self):
        found = {3}
        source = SimpleNamespace(get=AsyncMock(side_effect=lambda slug, n: gift(n) if n in found else None))
        config = Settings(empty_limit=2, lookahead=4, scan_batch=4)
        scanner = Scanner(self.sessions, source, config)
        await scanner.register({"TestGift": 0})
        async with self.sessions.begin() as session:
            session.add_all([
                Rule(user_id=101, conditions={}),
                Rule(user_id=101, conditions={"backdrops": ["Onyx Black"]}),
                Rule(user_id=102, conditions={}, enabled=False),
            ])

        await scanner.scan("TestGift")
        async with self.sessions() as session:
            collection = await session.get(Collection, "TestGift")
            self.assertEqual((collection.last_number, collection.next_number), (0, 3))

        scanner = Scanner(self.sessions, source, config)
        await scanner.scan("TestGift")
        async with self.sessions.begin() as session:
            collection = await session.get(Collection, "TestGift")
            self.assertEqual(collection.last_number, 3)
            self.assertEqual(list(await session.scalars(select(Gap.number).order_by(Gap.number))), [1, 2])
            await session.execute(update(Gap).where(Gap.number == 1).values(retry_at=time() - 1))

        found.add(1)
        await scanner.scan("TestGift")
        async with self.sessions() as session:
            self.assertEqual(list(await session.scalars(select(Gift.number).order_by(Gift.number))), [1, 3])
            self.assertEqual(list(await session.scalars(select(Delivery.user_id))), [101, 101])
            self.assertEqual((await session.get(Collection, "TestGift")).last_number, 3)
        bot = SimpleNamespace(send_photo=AsyncMock())
        bot.send_photo.side_effect = [None, TelegramNetworkError(SendPhoto(chat_id=101, photo="file"), "timeout")]
        self.assertTrue(await deliver_one(self.sessions, bot, None))
        self.assertTrue(await deliver_one(self.sessions, bot, None))
        self.assertFalse(await deliver_one(self.sessions, bot, None))
        async with self.sessions() as session:
            self.assertEqual(set(await session.scalars(select(Delivery.status))), {"sent", "uncertain"})

    async def test_lookup_error_does_not_move_cursor(self):
        source = SimpleNamespace(get=AsyncMock(side_effect=TimeoutError))
        scanner = Scanner(self.sessions, source, Settings())
        await scanner.register({"TestGift": 50})
        with self.assertRaises(TimeoutError):
            await scanner.scan("TestGift")
        async with self.sessions() as session:
            self.assertEqual((await session.get(Collection, "TestGift")).next_number, 51)
