from __future__ import annotations

import html
from datetime import datetime

from aiogram import F, Router
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from bot.config import Config
from bot.keyboards import (
    BTN_LIST,
    BTN_MY_GAMES,
    games_list_actions_keyboard,
    main_menu_keyboard,
    my_games_keyboard,
    waitlist_pick_keyboard,
)
from bot.states import AuthStates
from bot.storage import Storage
from bot.utils import format_date_full, format_date_short, format_user_html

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
    has_taken = free_count < len(games)
    await message.answer(
        "\n".join(lines),
        parse_mode="HTML",
        reply_markup=games_list_actions_keyboard(has_taken_games=has_taken),
    )


@router.callback_query(F.data == "games:descriptions")
async def cb_games_descriptions(
    callback: CallbackQuery,
    db: Storage,
) -> None:
    await callback.answer()
    games = await db.list_active_games_with_status()
    if not games:
        return

    lines = ["📖 <b>Описания игр:</b>\n"]
    for game in games:
        desc = html.escape(game.description) if game.description else "<i>описание пока не добавлено</i>"
        lines.append(f"• <b>{html.escape(game.name)}</b> — {desc}")

    if callback.message:
        await callback.message.answer("\n".join(lines), parse_mode="HTML")


@router.callback_query(F.data == "wait:menu")
async def cb_waitlist_menu(
    callback: CallbackQuery,
    db: Storage,
) -> None:
    games = await db.list_active_games_with_status()
    taken = [g for g in games if g.is_taken]
    if not taken:
        await callback.answer("Сейчас все игры свободны!", show_alert=True)
        return

    await callback.answer()
    if callback.message:
        await callback.message.answer(
            "🔔 <b>Уведомление об освобождении</b>\n"
            "Выберите занятую игру — бот напишет вам, как только её вернут:",
            parse_mode="HTML",
            reply_markup=waitlist_pick_keyboard(taken),
        )


@router.callback_query(F.data.startswith("wait:sub:"))
async def cb_waitlist_subscribe(
    callback: CallbackQuery,
    db: Storage,
) -> None:
    game_id = int(callback.data.split(":")[2])
    game = await db.get_game_with_status(game_id)
    if game is None or not game.is_active:
        await callback.answer("Игра не найдена.", show_alert=True)
        return
    if not game.is_taken:
        await callback.answer(
            f"🟢 «{game.name}» уже свободна! Можно забрать через «🎲 Взять игру».",
            show_alert=True,
        )
        return
    if game.borrower_id == callback.from_user.id:
        await callback.answer("Эта игра сейчас у вас на руках 🙂", show_alert=True)
        return

    added = await db.subscribe_waitlist(game_id, callback.from_user.id)
    if added:
        await callback.answer(
            f"🔔 Готово! Сообщу, как только «{game.name}» освободится.",
            show_alert=True,
        )
    else:
        await callback.answer(
            f"🔔 Вы уже подписаны на освобождение «{game.name}».",
            show_alert=True,
        )


@router.message(F.text == BTN_MY_GAMES)
@router.message(Command("my"))
async def show_my_games(
    message: Message,
    state: FSMContext,
    db: Storage,
    config: Config,
) -> None:
    await state.clear()
    if message.from_user is None:
        return

    loans = await db.get_user_active_loans(message.from_user.id)
    if not loans:
        await message.answer(
            "🎒 У вас сейчас нет взятых игр.",
            reply_markup=main_menu_keyboard(is_admin=config.is_admin(message.from_user.id)),
        )
        return

    today = datetime.now(config.timezone).date()
    lines = ["🎒 <b>Ваши игры на руках:</b>\n"]
    for loan in loans:
        due_str = format_date_full(loan.due_date)
        overdue_days = (today - loan.due_date).days
        badge = f" ⚠️ <b>просрочено на {overdue_days} дн.</b>" if overdue_days > 0 else ""
        lines.append(f"• <b>{html.escape(loan.game_name)}</b> — до {due_str}{badge}")

    await message.answer(
        "\n".join(lines),
        parse_mode="HTML",
        reply_markup=my_games_keyboard([loan.id for loan in loans]),
    )
