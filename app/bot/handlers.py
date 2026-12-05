from dataclasses import dataclass
import re
from uuid import uuid4

from aiogram import F, Router
from aiogram.enums import ChatType
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder
from pydantic import ValidationError
from sqlalchemy import select

from app.db.models import Rule
from app.filters.engine import Conditions


class Editor(StatesGroup):
    input = State()


@dataclass(frozen=True)
class Step:
    key: str
    prompt: str
    label: str


STEPS = (
    Step("collection", "Введите название коллекции или её slug, например PlushPepe.", "Коллекция"),
    Step("backdrops", "Введите названия фонов через запятую, например Onyx Black, Gold.", "Фоны"),
    Step("model", "Введите точное название модели.", "Модель"),
    Step("max_model_rarity", "Введите максимальную редкость модели в процентах, например 1,5.", "Редкость модели, %"),
    Step("symbol", "Введите точное название символа.", "Символ"),
    Step("range", "Введите диапазон, например 10–999, <1000, >=10 или 777.", "Номера"),
    Step("pretty_only", "Показывать только красивые номера?", "Красивые номера"),
)
PAGE_SIZE = 8


def parse_range(text: str) -> tuple[int | None, int | None]:
    span = re.fullmatch(r"([0-9]{1,10})\s*[-–—]\s*([0-9]{1,10})", text)
    if span:
        low, high = map(int, span.groups())
        if 1 <= low <= high <= 2_147_483_647:
            return low, high
    single = re.fullmatch(r"(<=|>=|<|>|≤|≥)?\s*([0-9]{1,10})", text)
    if single:
        op, raw = single.groups()
        number = int(raw)
        if 1 <= number <= 2_147_483_647:
            return {
                None: (number, number), "<": (None, number - 1),
                "<=": (None, number), "≤": (None, number),
                ">": (number + 1, None), ">=": (number, None), "≥": (number, None),
            }[op]
    raise ValueError("Введите корректный диапазон, например 10–999 или <1000.")


def button_menu():
    builder = InlineKeyboardBuilder()
    builder.button(text="Добавить фильтр", callback_data="add")
    builder.button(text="Мои фильтры", callback_data="rules:0")
    return builder.adjust(1).as_markup()


def value_for(key, conditions: dict) -> str:
    if key == "range":
        low, high = conditions.get("min_number"), conditions.get("max_number")
        if low is not None and high is not None:
            return f"{low}–{high}"
        if low is not None:
            return f"≥ {low}"
        if high is not None:
            return f"≤ {high}"
        return "Любые"
    value = conditions.get(key)
    if isinstance(value, list):
        return ", ".join(value) or "Любые"
    if isinstance(value, bool):
        return "Да" if value else "Нет"
    return str(value) if value is not None else "Любые"


def build_router(sessions) -> Router:
    router = Router()
    router.message.filter(F.chat.type == ChatType.PRIVATE)
    router.callback_query.filter(F.message.chat.type == ChatType.PRIVATE)

    @router.message(CommandStart())
    async def start(message: Message, state: FSMContext):
        await state.clear()
        await message.answer(
            "Я отслеживаю коллекционные подарки Telegram. Добавьте фильтр, чтобы получать карточки.",
            reply_markup=button_menu(),
        )

    @router.message(Command("cancel"))
    async def cancel(message: Message, state: FSMContext):
        await state.clear()
        await message.answer("Диалог закрыт.", reply_markup=button_menu())

    async def list_rules(message: Message, user_id: int, page: int):
        async with sessions() as session:
            query = select(Rule).where(Rule.user_id == user_id).order_by(Rule.id)
            rules = (await session.scalars(query.offset(page * PAGE_SIZE).limit(PAGE_SIZE + 1))).all()
            if not rules and page:
                page = 0
                rules = (await session.scalars(query.limit(PAGE_SIZE + 1))).all()
        builder = InlineKeyboardBuilder()
        for rule in rules[:PAGE_SIZE]:
            name = rule.conditions.get("collection") or "Все коллекции"
            icon = "🟢" if rule.enabled else "⚪"
            builder.button(text=f"{icon} №{rule.id} · {name[:32]}", callback_data=f"rule:{rule.id}")
        if page:
            builder.button(text="Назад", callback_data=f"rules:{page - 1}")
        if len(rules) > PAGE_SIZE:
            builder.button(text="Далее", callback_data=f"rules:{page + 1}")
        builder.button(text="Добавить фильтр", callback_data="add")
        await message.answer("Мои фильтры" if rules else "У вас пока нет фильтров.",
                             reply_markup=builder.adjust(1).as_markup())

    @router.callback_query(F.data.regexp(r"^rules:[0-9]{1,8}$"))
    async def rules_menu(callback: CallbackQuery, state: FSMContext):
        await callback.answer()
        await state.clear()
        await list_rules(callback.message, callback.from_user.id, int(callback.data.split(":")[1]))

    async def prompt(message: Message, state: FSMContext):
        data = await state.get_data()
        index = data["index"]
        step = STEPS[index]
        token = uuid4().hex[:12]
        await state.update_data(token=token)
        builder = InlineKeyboardBuilder()
        if step.key == "pretty_only":
            builder.button(text="Да", callback_data=f"wiz:{token}:yes")
            builder.button(text="Нет", callback_data=f"wiz:{token}:skip")
        else:
            builder.button(text="Без ограничения", callback_data=f"wiz:{token}:skip")
        if data.get("rule_id") is not None:
            builder.button(text="Оставить текущее", callback_data=f"wiz:{token}:keep")
        builder.button(text="Отмена", callback_data=f"wiz:{token}:cancel")
        current = ""
        if data.get("rule_id") is not None:
            current = f"\nСейчас — {value_for(step.key, data['conditions'])}"
        await message.answer(f"{index + 1}/{len(STEPS)} · {step.prompt}{current}",
                             reply_markup=builder.adjust(1).as_markup())

    async def begin(message: Message, state: FSMContext, rule: Rule | None = None):
        await state.set_state(Editor.input)
        await state.set_data({
            "index": 0, "rule_id": rule.id if rule else None,
            "conditions": dict(rule.conditions) if rule else {},
        })
        await prompt(message, state)

    @router.callback_query(F.data == "add")
    async def add(callback: CallbackQuery, state: FSMContext):
        await callback.answer()
        await begin(callback.message, state)

    async def advance(message: Message, user_id: int, state: FSMContext, changes: dict):
        data = await state.get_data()
        conditions = Conditions.model_validate(data["conditions"] | changes).model_dump()
        index = data["index"] + 1
        if index < len(STEPS):
            await state.update_data(index=index, conditions=conditions)
            await prompt(message, state)
            return
        async with sessions.begin() as session:
            rule_id = data["rule_id"]
            if rule_id is None:
                session.add(Rule(user_id=user_id, conditions=conditions))
            else:
                rule = await session.scalar(select(Rule).where(Rule.id == rule_id, Rule.user_id == user_id))
                if rule is None:
                    await state.clear()
                    await message.answer("Фильтр уже удалён.", reply_markup=button_menu())
                    return
                rule.conditions = conditions
        await state.clear()
        await message.answer("Фильтр сохранён.", reply_markup=button_menu())

    @router.callback_query(Editor.input, F.data.regexp(r"^wiz:[a-f0-9]{12}:(yes|skip|keep|cancel)$"))
    async def wizard_button(callback: CallbackQuery, state: FSMContext):
        _, token, action = callback.data.split(":")
        data = await state.get_data()
        if token != data.get("token"):
            await callback.answer("Эта кнопка устарела.")
            return
        key = STEPS[data["index"]].key
        await callback.answer()
        if action == "cancel":
            await cancel(callback.message, state)
            return
        changes = {}
        if action == "skip":
            if key == "range":
                changes = {"min_number": None, "max_number": None}
            else:
                changes = {key: {"pretty_only": False, "backdrops": []}.get(key)}
        if action == "yes" and key == "pretty_only":
            changes = {key: True}
        await advance(callback.message, callback.from_user.id, state, changes)

    @router.message(Editor.input)
    async def wizard_input(message: Message, state: FSMContext):
        data = await state.get_data()
        key = STEPS[data["index"]].key
        text = (message.text or "").strip()
        if key == "pretty_only":
            await message.answer("Выберите «Да» или «Нет» кнопкой.")
            return
        if not text or len(text) > 160:
            await message.answer("Введите текст длиной от 1 до 160 символов.")
            return
        try:
            if key == "range":
                low, high = parse_range(text)
                changes = {"min_number": low, "max_number": high}
            elif key == "backdrops":
                names = [name.strip() for name in text.split(",") if name.strip()]
                if not names:
                    raise ValueError
                changes = {key: names}
            elif key == "max_model_rarity":
                changes = {key: float(text.rstrip("%").strip().replace(",", "."))}
            else:
                changes = {key: text}
            Conditions.model_validate(data["conditions"] | changes)
        except (ValueError, ValidationError):
            await message.answer("Проверьте значение. Редкость задаётся числом от 0 до 100, номера — от 1.")
            return
        await advance(message, message.from_user.id, state, changes)

    @router.callback_query(F.data.regexp(r"^(rule|edit|toggle|delete|confirm):[0-9]{1,18}$"))
    async def manage(callback: CallbackQuery, state: FSMContext):
        action, raw_id = callback.data.split(":")
        user_id, rule_id = callback.from_user.id, int(raw_id)
        async with sessions.begin() as session:
            rule = await session.scalar(select(Rule).where(Rule.id == rule_id, Rule.user_id == user_id))
            if rule is None:
                await callback.answer("Фильтр не найден.")
                return
            if action == "toggle":
                rule.enabled = not rule.enabled
            if action == "confirm":
                await session.delete(rule)
        await callback.answer()
        await state.clear()
        if action == "edit":
            await begin(callback.message, state, rule)
            return
        if action == "confirm":
            await list_rules(callback.message, user_id, 0)
            return
        builder = InlineKeyboardBuilder()
        if action == "delete":
            builder.button(text="Удалить", callback_data=f"confirm:{rule_id}")
            builder.button(text="Отмена", callback_data=f"rule:{rule_id}")
            await callback.message.answer(f"Удалить фильтр №{rule_id}?", reply_markup=builder.adjust(2).as_markup())
            return
        builder.button(text="Выключить" if rule.enabled else "Включить", callback_data=f"toggle:{rule_id}")
        builder.button(text="Редактировать", callback_data=f"edit:{rule_id}")
        builder.button(text="Удалить", callback_data=f"delete:{rule_id}")
        builder.button(text="Мои фильтры", callback_data="rules:0")
        status = "включён" if rule.enabled else "выключен"
        details = "\n".join(f"{step.label} — {value_for(step.key, rule.conditions)}" for step in STEPS)
        await callback.message.answer(f"Фильтр №{rule_id} · {status}\n\n{details}",
                                      reply_markup=builder.adjust(2).as_markup())

    @router.callback_query(F.data.startswith("wiz:"))
    async def old_wizard(callback: CallbackQuery):
        await callback.answer("Этот диалог уже закрыт.")

    return router
