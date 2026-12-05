from typing import Protocol

from pydantic import BaseModel, Field, model_validator


class GiftAttributes(Protocol):
    collection: str
    title: str
    backdrop: str
    model: str
    model_rarity: float | None
    symbol: str
    number: int


class Conditions(BaseModel):
    collection: str | None = None
    backdrops: list[str] = Field(default_factory=list)
    model: str | None = None
    max_model_rarity: float | None = Field(default=None, ge=0, le=100)
    symbol: str | None = None
    min_number: int | None = Field(default=None, ge=1)
    max_number: int | None = Field(default=None, ge=0)
    pretty_only: bool = False

    @model_validator(mode="after")
    def validate_range(self):
        if self.min_number is not None and self.max_number is not None:
            if self.min_number > self.max_number:
                raise ValueError("Начало диапазона больше конца")
        return self


def pretty(number: int) -> bool:
    digits = str(number)
    return number in {777, 1000, 1234} or (
        len(digits) >= 2 and (digits == digits[::-1] or len(set(digits)) == 1)
    )


def matches(rule: Conditions, gift: GiftAttributes) -> bool:
    collection = rule.collection.strip().casefold() if rule.collection else None
    return all((
        collection is None or collection in {gift.collection.casefold(), gift.title.casefold()},
        not rule.backdrops or gift.backdrop.casefold() in {name.casefold() for name in rule.backdrops},
        not rule.model or rule.model.casefold() == gift.model.casefold(),
        rule.max_model_rarity is None
        or (gift.model_rarity is not None and gift.model_rarity <= rule.max_model_rarity),
        not rule.symbol or rule.symbol.casefold() == gift.symbol.casefold(),
        rule.min_number is None or gift.number >= rule.min_number,
        rule.max_number is None or gift.number <= rule.max_number,
        not rule.pretty_only or pretty(gift.number),
    ))
