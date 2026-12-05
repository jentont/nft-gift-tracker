import asyncio
import re
from collections.abc import Awaitable, Callable
from typing import TypeVar

import httpx
from bs4 import BeautifulSoup
from loguru import logger
from telethon import TelegramClient, errors, utils
from telethon.tl import types
from telethon.tl.functions import payments

from app.config import Settings
from app.db.models import Gift

T = TypeVar("T")
COLLECTION_SLUG = re.compile(r"[A-Za-z0-9]{1,100}")
ATTRIBUTES = {
    "model": types.StarGiftAttributeModel,
    "backdrop": types.StarGiftAttributeBackdrop,
    "symbol": types.StarGiftAttributePattern,
}
COLOR_KEYS = ("center", "edge", "pattern", "text")


class RateLimit:
    def __init__(self, rps: float):
        self.delay = 1 / rps
        self.next_at = 0.0
        self.lock = asyncio.Lock()

    async def call(self, operation: Callable[[], Awaitable[T]]) -> T:
        async with self.lock:
            loop = asyncio.get_running_loop()
            await asyncio.sleep(max(0, self.next_at - loop.time()))
            self.next_at = loop.time() + self.delay
            try:
                return await operation()
            except errors.FloodWaitError as exc:
                self.next_at = max(self.next_at, loop.time() + exc.seconds + 1)
                raise
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code == 429:
                    retry_after = exc.response.headers.get("Retry-After", "")
                    delay = int(retry_after) if retry_after.isascii() and retry_after.isdecimal() else 60
                    self.next_at = max(self.next_at, loop.time() + delay)
                raise


def rarity(attribute) -> float | None:
    raw = getattr(attribute, "rarity_permille", None)
    if raw is None:
        raw = getattr(getattr(attribute, "rarity", None), "permille", None)
    return raw / 10 if raw is not None else None


def from_mtproto(result, collection: str, number: int) -> Gift:
    gift = result.gift
    slug = f"{collection}-{number}"
    if not isinstance(gift, types.StarGiftUnique) or gift.slug.casefold() != slug.casefold() or gift.num != number:
        raise ValueError("MTProto вернул подарок с другим slug или номером")

    fields = {}
    colors = {}
    for key, attribute_type in ATTRIBUTES.items():
        attr = next((item for item in gift.attributes if isinstance(item, attribute_type)), None)
        if attr is None:
            raise ValueError(f"В ответе MTProto отсутствует атрибут {key}")
        fields[key] = attr.name
        fields[f"{key}_rarity"] = rarity(attr)
        if key == "backdrop":
            colors = {color: getattr(attr, f"{color}_color") & 0xFFFFFF for color in COLOR_KEYS}

    owner = gift.owner_name or gift.owner_address
    if not owner and gift.owner_id:
        peer = utils.get_peer_id(gift.owner_id)
        entity = next((item for item in [*result.users, *result.chats] if utils.get_peer_id(item) == peer), None)
        if entity is not None:
            owner = utils.get_display_name(entity) or None

    return Gift(collection=collection, title=gift.title, number=number, colors=colors,
                owner=owner, url=f"https://t.me/nft/{gift.slug}", **fields)


def from_public_page(html: str, collection: str, number: int) -> Gift:
    soup = BeautifulSoup(html, "html.parser")
    page_number = soup.find(string=re.compile(rf"^\s*Collectible\s*#\s*{number}\s*$", re.I))
    if page_number is None:
        raise ValueError("Публичная страница не подтвердила номер подарка")
    fields = {}
    for row in soup.select("tr"):
        cells = row.find_all(["th", "td"], recursive=False)
        if len(cells) != 2:
            continue
        key = cells[0].get_text(" ", strip=True).lower()
        value = cells[1].get_text(" ", strip=True)
        if key == "owner":
            fields[key] = value or None
        if key in ATTRIBUTES:
            match = re.fullmatch(r"(.+?)\s*(\d+(?:[.,]\d+)?)\s*%", value)
            fields[key] = match[1].strip() if match else value
            fields[f"{key}_rarity"] = float(match[2].replace(",", ".")) if match else None

    if not all(fields.get(key) for key in ATTRIBUTES):
        raise ValueError("Публичная страница не содержит всех атрибутов")
    colors = {}
    for element in soup.select("[style]"):
        for key in COLOR_KEYS:
            match = re.search(rf"--[\w-]*?{key}(?:-color)?\s*:\s*#([0-9a-f]{{6}})\b", element["style"], re.I)
            if match:
                colors[key] = int(match[1], 16)

    heading = soup.select_one(".tgme_gift_title, .tgme_page_title")
    title = heading.get_text(" ", strip=True) if heading else collection
    fields.setdefault("owner", None)
    return Gift(collection=collection, title=title or collection, number=number, colors=colors,
                url=f"https://t.me/nft/{collection}-{number}", **fields)


class GiftSource:
    def __init__(self, client: TelegramClient, http: httpx.AsyncClient, config: Settings):
        self.client = client
        self.http = http
        self.config = config
        self.mt_limit = RateLimit(config.mtproto_rps)
        self.web_limit = RateLimit(config.web_rps)

    async def rpc(self, request):
        failures = 0
        while True:
            try:
                return await self.mt_limit.call(lambda: asyncio.wait_for(self.client(request), 30))
            except errors.FloodWaitError as exc:
                logger.warning("Telegram MTProto FloodWait, пауза {} сек.", exc.seconds)
            except (errors.ServerError, OSError, TimeoutError):
                failures += 1
                if failures >= self.config.request_attempts:
                    raise
                await asyncio.sleep(2 ** (failures - 1))

    async def discover(self) -> set[str]:
        catalog = await self.rpc(payments.GetStarGiftsRequest(hash=0))
        slugs = set()
        for gift in catalog.gifts:
            if isinstance(gift, types.StarGiftUnique):
                slug = gift.slug.rsplit("-", 1)[0]
            elif isinstance(gift, types.StarGift) and (
                gift.upgrade_stars is not None or gift.availability_resale
                or getattr(gift, "upgrade_variants", None)
            ):
                slug = re.sub(r"[^A-Za-z0-9]", "", gift.title or "")
                if not slug and gift.availability_resale:
                    try:
                        resale = await self.rpc(payments.GetResaleStarGiftsRequest(
                            gift_id=gift.id, offset="", limit=1
                        ))
                        unique = next((item for item in resale.gifts if isinstance(item, types.StarGiftUnique)), None)
                        if unique is not None:
                            slug = unique.slug.rsplit("-", 1)[0]
                    except (errors.RPCError, OSError, TimeoutError) as exc:
                        logger.warning("Ошибка каталога для типа {} ({})", gift.id, type(exc).__name__)
            else:
                continue

            if COLLECTION_SLUG.fullmatch(slug):
                slugs.add(slug)
        return slugs

    async def get(self, collection: str, number: int) -> Gift | None:
        try:
            result = await self.rpc(payments.GetUniqueStarGiftRequest(slug=f"{collection}-{number}"))
            return from_mtproto(result, collection, number)
        except errors.RPCError as exc:
            if getattr(exc, "message", "") == "STARGIFT_SLUG_INVALID":
                return None
            if not self.config.web_fallback:
                raise
        except (OSError, TimeoutError, ValueError):
            if not self.config.web_fallback:
                raise
        logger.debug("Использую публичную страницу для {}-{}", collection, number)
        return await self.get_public(collection, number)

    async def get_public(self, collection: str, number: int) -> Gift | None:
        async def fetch():
            response = await self.http.get(f"https://t.me/nft/{collection}-{number}",
                                           headers={"Accept-Language": "en"})
            if response.status_code in {404, 410}:
                return None
            response.raise_for_status()
            return from_public_page(response.text, collection, number)

        for attempt in range(self.config.request_attempts):
            try:
                return await self.web_limit.call(fetch)
            except httpx.HTTPError as exc:
                if isinstance(exc, httpx.HTTPStatusError):
                    if exc.response.status_code != 429 and exc.response.status_code < 500:
                        raise
                if attempt + 1 == self.config.request_attempts:
                    raise
                await asyncio.sleep(2 ** attempt)
