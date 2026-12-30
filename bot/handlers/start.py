from __future__ import annotations

import html

from aiogram import F, Router
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from bot.config import Config
from bot.storage import Storage
from bot.keyboards import BTN_LIST, main_menu_keyboard
from bot.states import AuthStates
from bot.utils import format_date_short, format_user_html

router = Router(name="start")


def _welcome_text() -> str:
    return (
        "🎲 <b>Бот учёта коллекции настольных игр</b>\n\n"
        "Здесь можно:\n"
        "• отметить взятые игры (с фотоотчётом и сроком возврата);\n"
        "• вернуть игры (с фотоотчётом состояния);\n"
        "• посмотреть, какие игры сейчас свободны.\n\n"
        "Выберите действие в меню ниже 👇"
    )


@router.message(CommandStart())
async def cmd_start(
    message: Message,
    state: FSMContext,
    db: Storage,
    config: Config,
) -> None:
    await state.clear()
    user = message.from_user
    if user is None:
        return

    if config.access_password and not config.is_admin(user.id):
        if not await db.is_user_authorized(user.id):
            await state.set_state(AuthStates.waiting_password)
            await message.answer(
                "👋 Привет! Этот бот закрыт паролем.\n"
                "Введите пароль для доступа:"
            )
            return

    await message.answer(
        _welcome_text(),
        parse_mode="HTML",
        reply_markup=main_menu_keyboard(is_admin=config.is_admin(user.id)),
    )


@router.message(AuthStates.waiting_password)
async def process_password(
    message: Message,
    state: FSMContext,
    db: Storage,
    config: Config,
) -> None:
    user = message.from_user
    if user is None:
        return

    entered = (message.text or "").strip()
    if entered != config.access_password:
        await message.answer("❌ Неверный пароль. Попробуйте ещё раз:")
        return

    await db.authorize_user(
        user_id=user.id,
        full_name=user.full_name,
        username=user.username,
    )
    await state.clear()
    await message.answer(
        "✅ Доступ открыт!\n\n" + _welcome_text(),
        parse_mode="HTML",
        reply_markup=main_menu_keyboard(is_admin=config.is_admin(user.id)),
    )


@router.message(Command("cancel"))
async def cmd_cancel(
    message: Message,
    state: FSMContext,
    config: Config,
) -> None:
    await state.clear()
    user_id = message.from_user.id if message.from_user else 0
    await message.answer(
        "Действие отменено.",
        reply_markup=main_menu_keyboard(is_admin=config.is_admin(user_id)),
    )


@router.callback_query(F.data == "flow:cancel")
async def cb_cancel(
    callback: CallbackQuery,
    state: FSMContext,
    config: Config,
) -> None:
    await state.clear()
    await callback.answer("Отменено")
    if callback.message:
        await callback.message.edit_text("❌ Действие отменено.")
        await callback.message.answer(
            "Выберите действие в меню ниже 👇",
            reply_markup=main_menu_keyboard(is_admin=config.is_admin(callback.from_user.id)),
        )


@router.message(F.text == BTN_LIST)
@router.message(Command("list"))
async def show_games_list(
    message: Message,
    state: FSMContext,
    db: Storage,
) -> None:
    await state.clear()
    games = await db.list_active_games_with_status()
    if not games:
        await message.answer("📋 Коллекция пока пуста.")
        return

    lines = ["📋 <b>Коллекция настольных игр:</b>\n"]
    free_count = 0
    for game in games:
        safe_name = html.escape(game.name)
        if game.is_taken and game.due_date is not None:
            borrower = format_user_html(game.borrower_name or "", game.borrower_username)
            due_str = format_date_short(game.due_date)
            lines.append(f"🔴 {safe_name} — у {borrower}, до {due_str}")
        else:
            free_count += 1
            lines.append(f"🟢 {safe_name} — свободна")

    lines.append(f"\nСвободно: <b>{free_count}</b> из <b>{len(games)}</b>")
    await message.answer("\n".join(lines), parse_mode="HTML")
