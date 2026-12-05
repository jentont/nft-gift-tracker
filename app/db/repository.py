from time import time

from sqlalchemy import delete, select
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Collection, Delivery, Gap, Gift, Rule
from app.filters.engine import Conditions, matches


async def register_collection(session: AsyncSession, slug: str, seed: int) -> None:
    await session.execute(
        insert(Collection).values(slug=slug, last_number=seed, next_number=seed + 1)
        .on_conflict_do_nothing()
    )


async def store_gift(
    session: AsyncSession, collection: Collection, gift: Gift, retry_interval: float
) -> None:
    number = gift.number
    if number > collection.last_number:
        gaps = [
            {"collection": collection.slug, "number": skipped, "retry_at": time() + retry_interval}
            for skipped in range(collection.last_number + 1, number)
        ]
        if gaps:
            await session.execute(insert(Gap), gaps)
        collection.last_number = number
        collection.next_number = number + 1
    else:
        await session.execute(delete(Gap).where(
            Gap.collection == collection.slug, Gap.number == number
        ))

    gift_id = await session.scalar(
        insert(Gift).values(**{
            column.key: getattr(gift, column.key)
            for column in Gift.__table__.columns
            if column.key not in {"id", "detected_at"}
        }).on_conflict_do_nothing().returning(Gift.id)
    )
    if gift_id is None:
        return

    rules = await session.scalars(select(Rule).where(Rule.enabled.is_(True)))
    recipients = {
        rule.user_id for rule in rules if matches(Conditions.model_validate(rule.conditions), gift)
    }
    if recipients:
        await session.execute(insert(Delivery), [
            {"user_id": user_id, "gift_id": gift_id} for user_id in recipients
        ])
