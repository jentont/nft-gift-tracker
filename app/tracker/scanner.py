import asyncio
from time import monotonic, time

from loguru import logger
from sqlalchemy import select

from app.config import Settings
from app.db.models import Collection, Gap
from app.db.repository import register_collection, store_gift
from app.tracker.source import GiftSource


class Scanner:
    def __init__(self, sessions, source: GiftSource, config: Settings):
        self.sessions = sessions
        self.source = source
        self.config = config
        self.popular = {slug.lower() for slug in config.popular_collections}

    async def register(self, collections: dict[str, int]) -> None:
        async with self.sessions.begin() as session:
            for slug, seed in sorted(collections.items()):
                await register_collection(session, slug, seed)

    async def run(self) -> None:
        await self.register(self.config.collections)
        discovery_at = 0.0
        due: dict[str, float] = {}
        while True:
            if self.config.discover_collections and monotonic() >= discovery_at:
                try:
                    discovered = await self.source.discover()
                    await self.register(dict.fromkeys(discovered, 0))
                    logger.info("В каталоге найдено коллекций: {}", len(discovered))
                    discovery_at = monotonic() + self.config.discovery_interval
                except Exception as exc:
                    logger.warning("Ошибка обновления каталога ({})", type(exc).__name__)
                    discovery_at = monotonic() + min(self.config.discovery_interval, 60)

            async with self.sessions() as session:
                slugs = (await session.scalars(select(Collection.slug))).all()
            now = monotonic()
            ready = [slug for slug in slugs if due.get(slug, 0) <= now]
            if not ready:
                await asyncio.sleep(1)
                continue

            slug = min(ready, key=lambda value: (due.get(value, 0), value.lower() not in self.popular, value))
            interval = (self.config.popular_interval if slug.lower() in self.popular
                        else self.config.regular_interval)
            try:
                await self.scan(slug)
            except Exception as exc:
                logger.warning("Ошибка сканирования {} ({})", slug, type(exc).__name__)
            due[slug] = monotonic() + interval

    async def scan(self, slug: str) -> None:
        try:
            await self.retry_gap(slug)
        except Exception as exc:
            logger.warning("Ошибка проверки пропуска в {} ({})", slug, type(exc).__name__)

        misses = 0
        for _ in range(self.config.scan_batch):
            async with self.sessions() as session:
                collection = await session.get(Collection, slug)
                number = collection.next_number

            gift = await self.source.get(slug, number)
            async with self.sessions.begin() as session:
                collection = await session.get(Collection, slug)
                if gift is not None:
                    await store_gift(session, collection, gift, self.config.gap_retry_interval)
                    misses = 0
                else:
                    misses += 1
                    limit = collection.last_number + self.config.lookahead
                    collection.next_number = number + 1 if number < limit else collection.last_number + 1
            if misses >= self.config.empty_limit or collection.next_number <= number:
                break

    async def retry_gap(self, slug: str) -> None:
        async with self.sessions() as session:
            gap = await session.scalar(
                select(Gap).where(Gap.collection == slug, Gap.retry_at <= time())
                .order_by(Gap.retry_at, Gap.number).limit(1)
            )
        if gap is None:
            return

        # Rotate the queue even when a particular lookup fails.
        async with self.sessions.begin() as session:
            existing = await session.get(Gap, (slug, gap.number))
            existing.retry_at = time() + self.config.gap_retry_interval

        gift = await self.source.get(slug, gap.number)
        if gift is not None:
            async with self.sessions.begin() as session:
                collection = await session.get(Collection, slug)
                await store_gift(session, collection, gift, self.config.gap_retry_interval)
