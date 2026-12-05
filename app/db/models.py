from time import time

from sqlalchemy import BigInteger, ForeignKey, Index, JSON, String, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class Collection(Base):
    __tablename__ = "collections"

    slug: Mapped[str] = mapped_column(String(100, collation="NOCASE"), primary_key=True)
    last_number: Mapped[int] = mapped_column(default=0)
    next_number: Mapped[int] = mapped_column(default=1)


class Gap(Base):
    __tablename__ = "gaps"
    __table_args__ = (Index("ix_gaps_due", "collection", "retry_at"),)

    collection: Mapped[str] = mapped_column(ForeignKey("collections.slug"), primary_key=True)
    number: Mapped[int] = mapped_column(primary_key=True)
    retry_at: Mapped[float]


class Gift(Base):
    __tablename__ = "gifts"
    __table_args__ = (UniqueConstraint("collection", "number", name="uq_gift_number"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    collection: Mapped[str] = mapped_column(ForeignKey("collections.slug"))
    title: Mapped[str]
    number: Mapped[int]
    model: Mapped[str]
    model_rarity: Mapped[float | None]
    backdrop: Mapped[str]
    backdrop_rarity: Mapped[float | None]
    colors: Mapped[dict[str, int]] = mapped_column(JSON)
    symbol: Mapped[str]
    symbol_rarity: Mapped[float | None]
    owner: Mapped[str | None]
    url: Mapped[str]
    detected_at: Mapped[float] = mapped_column(default=time)


class Rule(Base):
    __tablename__ = "rules"
    __table_args__ = {"sqlite_autoincrement": True}

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, index=True)
    enabled: Mapped[bool] = mapped_column(default=True, index=True)
    conditions: Mapped[dict] = mapped_column(JSON)


class Delivery(Base):
    __tablename__ = "deliveries"
    __table_args__ = (Index("ix_deliveries_due", "status", "available_at", "gift_id"),)

    user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    gift_id: Mapped[int] = mapped_column(ForeignKey("gifts.id"), primary_key=True)
    status: Mapped[str] = mapped_column(default="pending")
    available_at: Mapped[float] = mapped_column(default=0)
