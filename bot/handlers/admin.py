from __future__ import annotations

import html
import logging
from datetime import datetime

from aiogram import Bot, F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from bot.config import Config
from bot.storage import Storage
from bot.keyboards import (
    BTN_ADMIN,
    MAIN_MENU_BUTTONS,
    admin_clear_history_confirm_keyboard,
    admin_delete_confirm_keyboard,
    admin_delete_game_keyboard,
    admin_force_return_confirm_keyboard,
    admin_force_return_keyboard,
    admin_menu_keyboard,
    cancel_inline_keyboard,
    main_menu_keyboard,
    recall_borrower_keyboard,
)
from bot.states import AdminStates
from bot.utils import (
    format_date_full,
    format_iso_datetime_short,
    format_user_html,
)

logger = logging.getLogger(__name__)
router = Router(name="admin")


async def _ensure_admin_message(message: Message, config: Config) -> bool:
    if message.from_user is None or not config.is_admin(message.from_user.id):
        await message.answer("⛔ Доступ только для администратора.")
        return False
    return True


async def _ensure_admin_callback(callback: CallbackQuery, config: Config) -> bool:
    if not config.is_admin(callback.from_user.id):
        await callback.answer("⛔ Доступ только для администратора.", show_alert=True)
        return False
    return True


@router.message(F.text == BTN_ADMIN)
@router.message(Command("admin"))
async def open_admin_panel(
    message: Message,
    state: FSMContext,
    config: Config,
) -> None:
    if not await _ensure_admin_message(message, config):
        return
    await state.clear()
    await message.answer(
        "⚙️ <b>Панель администратора</b>\nВыберите действие:",
        parse_mode="HTML",
        reply_markup=admin_menu_keyboard(),
    )


@router.callback_query(F.data == "admin:menu")
async def cb_admin_menu(
    callback: CallbackQuery,
    state: FSMContext,
    config: Config,
) -> None:
    if not await _ensure_admin_callback(callback, config):
        return
    await state.clear()
    await callback.answer()
    if callback.message:
        await callback.message.edit_text(
            "⚙️ <b>Панель администратора</b>\nВыберите действие:",
            parse_mode="HTML",
            reply_markup=admin_menu_keyboard(),
        )


@router.callback_query(F.data == "admin:active")
async def cb_admin_active_loans(
    callback: CallbackQuery,
    db: Storage,
    config: Config,
) -> None:
    if not await _ensure_admin_callback(callback, config):
        return
    await callback.answer()

    loans = await db.get_all_active_loans()
    if not loans:
        text = "📊 <b>Активные выдачи</b>\n\nСейчас все игры на месте 🎉"
    else:
        today = datetime.now(config.timezone).date()
        lines = ["📊 <b>Активные выдачи:</b>\n"]
        for loan in loans:
            borrower = format_user_html(loan.user_name, loan.username)
            taken_str = format_iso_datetime_short(loan.taken_at)
            due_str = format_date_full(loan.due_date)
            overdue_days = (today - loan.due_date).days
            overdue_badge = f" ⚠️ <b>просрочено на {overdue_days} дн.</b>" if overdue_days > 0 else ""
            lines.append(
                f"• <b>{html.escape(loan.game_name)}</b>\n"
                f"  👤 {borrower}\n"
                f"  📅 Взято: {taken_str} | До: {due_str}{overdue_badge}"
            )
        text = "\n".join(lines)

    if callback.message:
        await callback.message.edit_text(
            text,
            parse_mode="HTML",
            reply_markup=admin_menu_keyboard(),
        )


@router.callback_query(F.data == "admin:clear_history")
async def cb_admin_clear_history_prompt(
    callback: CallbackQuery,
    config: Config,
) -> None:
    if not await _ensure_admin_callback(callback, config):
        return
    await callback.answer()
    if callback.message:
        await callback.message.edit_text(
            "🧹 <b>Очистить историю?</b>\n\n"
            "Будут удалены все завершённые (возвращённые) записи выдач.\n"
            "Активные выдачи (игры, которые сейчас на руках) затронуты не будут.",
            parse_mode="HTML",
            reply_markup=admin_clear_history_confirm_keyboard(),
        )


@router.callback_query(F.data == "admin:clear_history_confirm")
async def cb_admin_clear_history_confirm(
    callback: CallbackQuery,
    db: Storage,
    config: Config,
) -> None:
    if not await _ensure_admin_callback(callback, config):
        return
    deleted_count = await db.clear_history()
    if deleted_count > 0:
        await callback.answer(f"Удалено записей: {deleted_count}")
        msg = f"✅ История очищена (удалено завершённых записей: <b>{deleted_count}</b>)."
    else:
        await callback.answer("Завершённых записей нет")
        msg = "🧹 Завершённых записей в истории нет (активные выдачи сохранены)."

    if callback.message:
        await callback.message.edit_text(
            msg,
            parse_mode="HTML",
            reply_markup=admin_menu_keyboard(),
        )


@router.callback_query(F.data == "admin:force_return")
async def cb_admin_force_return_list(
    callback: CallbackQuery,
    db: Storage,
    config: Config,
) -> None:
    if not await _ensure_admin_callback(callback, config):
        return
    await callback.answer()

    loans = await db.get_all_active_loans()
    if not loans:
        if callback.message:
            await callback.message.edit_text(
                "🔄 <b>Принудительный возврат</b>\n\nНет игр на руках.",
                parse_mode="HTML",
                reply_markup=admin_menu_keyboard(),
            )
        return

    if callback.message:
        await callback.message.edit_text(
            "🔄 <b>Принудительный возврат</b>\nВыберите игру, которую нужно вернуть вручную:",
            parse_mode="HTML",
            reply_markup=admin_force_return_keyboard(loans),
        )


@router.callback_query(F.data.startswith("admin:force_pick:"))
async def cb_admin_force_pick(
    callback: CallbackQuery,
    db: Storage,
    config: Config,
) -> None:
    if not await _ensure_admin_callback(callback, config):
        return
    loan_id = int(callback.data.split(":")[2])
    loans = await db.get_all_active_loans()
    loan = next((x for x in loans if x.id == loan_id), None)
    if loan is None:
        await callback.answer("Эта выдача уже закрыта.", show_alert=True)
        return

    await callback.answer()
    borrower = format_user_html(loan.user_name, loan.username)
    if callback.message:
        await callback.message.edit_text(
            f"🔄 <b>Принудительный возврат: {html.escape(loan.game_name)}</b>\n"
            f"👤 У кого: {borrower}\n"
            f"📅 Текущий срок: {format_date_full(loan.due_date)}\n\n"
            f"Выберите действие:",
            parse_mode="HTML",
            reply_markup=admin_force_return_confirm_keyboard(loan_id),
        )


@router.callback_query(F.data.startswith("admin:recall_confirm:"))
async def cb_admin_recall_confirm(
    callback: CallbackQuery,
    db: Storage,
    config: Config,
    bot: Bot,
) -> None:
    if not await _ensure_admin_callback(callback, config):
        return
    loan_id = int(callback.data.split(":")[2])
    loans = await db.get_all_active_loans()
    loan = next((x for x in loans if x.id == loan_id), None)
    if loan is None:
        await callback.answer("Эта выдача уже закрыта.", show_alert=True)
        return

    borrower = format_user_html(loan.user_name, loan.username)
    try:
        await bot.send_message(
            chat_id=loan.user_id,
            text=(
                f"⚠️ <b>Владелец запросил принудительный (досрочный) возврат игры</b>\n\n"
                f"🎲 Игра: <b>{html.escape(loan.game_name)}</b>\n"
                f"📅 Текущий срок возврата: {format_date_full(loan.due_date)}\n\n"
                f"Нажмите «⚡ Верну как можно скорее», чтобы указать ближайшую дату возврата "
                f"и оставить комментарий, или верните игру прямо сейчас:"
            ),
            parse_mode="HTML",
            reply_markup=recall_borrower_keyboard(loan.id),
        )
    except Exception:
        logger.exception("Failed to send forced recall notice to user_id=%s", loan.user_id)
        await callback.answer("Не удалось отправить сообщение пользователю.", show_alert=True)
        return

    await callback.answer("Уведомление отправлено!")
    if callback.message:
        await callback.message.edit_text(
            f"📣 Уведомление о принудительном возврате игры "
            f"<b>{html.escape(loan.game_name)}</b> отправлено пользователю {borrower}.\n"
            f"Как только он(а) укажет ближайшую дату и комментарий, вам придёт уведомление.",
            parse_mode="HTML",
            reply_markup=admin_menu_keyboard(),
        )


@router.callback_query(F.data.startswith("admin:force_confirm:"))
async def cb_admin_force_confirm(
    callback: CallbackQuery,
    db: Storage,
    config: Config,
) -> None:
    if not await _ensure_admin_callback(callback, config):
        return
    loan_id = int(callback.data.split(":")[2])
    returned = await db.force_return_loan(loan_id)
    if returned is None:
        await callback.answer("Выдача уже была закрыта.", show_alert=True)
    else:
        await callback.answer("Игра возвращена!")

    if callback.message:
        if returned is not None:
            msg = (
                f"✅ Игра <b>{html.escape(returned.game_name)}</b> "
                f"принудительно возвращена в статус «Свободна»."
            )
        else:
            msg = "Выдача уже была закрыта."
        await callback.message.edit_text(
            msg,
            parse_mode="HTML",
            reply_markup=admin_menu_keyboard(),
        )


@router.callback_query(F.data == "admin:add_game")
async def cb_admin_add_game(
    callback: CallbackQuery,
    state: FSMContext,
    config: Config,
) -> None:
    if not await _ensure_admin_callback(callback, config):
        return
    await state.set_state(AdminStates.waiting_new_game_name)
    await callback.answer()
    if callback.message:
        await callback.message.edit_text(
            "➕ <b>Добавление новой игры</b>\n\nВведите название игры:",
            parse_mode="HTML",
            reply_markup=cancel_inline_keyboard(),
        )


@router.message(AdminStates.waiting_new_game_name, F.text, ~F.text.in_(MAIN_MENU_BUTTONS))
async def process_admin_add_game(
    message: Message,
    state: FSMContext,
    db: Storage,
    config: Config,
) -> None:
    if not await _ensure_admin_message(message, config):
        await state.clear()
        return

    name = (message.text or "").strip()
    try:
        _, reactivated = await db.add_game(name)
    except ValueError as exc:
        await message.answer(
            f"❌ {html.escape(str(exc))}\nВведите другое название или отмените:",
            parse_mode="HTML",
            reply_markup=cancel_inline_keyboard(),
        )
        return

    await state.clear()
    action = "восстановлена из архива" if reactivated else "добавлена в коллекцию"
    await message.answer(
        f"✅ Игра <b>{html.escape(name)}</b> {action}!",
        parse_mode="HTML",
        reply_markup=main_menu_keyboard(is_admin=True),
    )


@router.callback_query(F.data == "admin:delete_game")
async def cb_admin_delete_list(
    callback: CallbackQuery,
    db: Storage,
    config: Config,
) -> None:
    if not await _ensure_admin_callback(callback, config):
        return
    await callback.answer()

    games = await db.list_active_games_with_status()
    if not games:
        if callback.message:
            await callback.message.edit_text(
                "🗑 Нет активных игр для удаления.",
                reply_markup=admin_menu_keyboard(),
            )
        return

    if callback.message:
        await callback.message.edit_text(
            "🗑 <b>Удаление (архивация) игры</b>\n"
            "Игра будет скрыта из списка, но история выдач сохранится.\n"
            "Выберите игру:",
            parse_mode="HTML",
            reply_markup=admin_delete_game_keyboard(games),
        )


@router.callback_query(F.data.startswith("admin:del_pick:"))
async def cb_admin_delete_pick(
    callback: CallbackQuery,
    db: Storage,
    config: Config,
) -> None:
    if not await _ensure_admin_callback(callback, config):
        return
    game_id = int(callback.data.split(":")[2])
    game = await db.get_game_with_status(game_id)
    if game is None or not game.is_active:
        await callback.answer("Игра уже удалена.", show_alert=True)
        return

    await callback.answer()
    warning = (
        "\n⚠️ <i>Внимание: эта игра сейчас на руках!</i>"
        if game.is_taken
        else ""
    )
    if callback.message:
        await callback.message.edit_text(
            f"🗑 Скрыть игру <b>{html.escape(game.name)}</b> из коллекции?{warning}",
            parse_mode="HTML",
            reply_markup=admin_delete_confirm_keyboard(game_id),
        )


@router.callback_query(F.data.startswith("admin:del_confirm:"))
async def cb_admin_delete_confirm(
    callback: CallbackQuery,
    db: Storage,
    config: Config,
) -> None:
    if not await _ensure_admin_callback(callback, config):
        return
    game_id = int(callback.data.split(":")[2])
    game = await db.get_game_with_status(game_id)
    archived = await db.archive_game(game_id)

    if archived and game is not None:
        await callback.answer("Игра скрыта!")
        msg = f"✅ Игра <b>{html.escape(game.name)}</b> скрыта из коллекции."
    else:
        await callback.answer("Игра уже была скрыта.", show_alert=True)
        msg = "Игра уже была скрыта."

    if callback.message:
        await callback.message.edit_text(
            msg,
            parse_mode="HTML",
            reply_markup=admin_menu_keyboard(),
        )


@router.callback_query(F.data == "admin:history")
async def cb_admin_history(
    callback: CallbackQuery,
    db: Storage,
    config: Config,
) -> None:
    if not await _ensure_admin_callback(callback, config):
        return
    await callback.answer()

    records = await db.get_history(limit=10)
    if not records:
        text = "📜 <b>История выдач</b>\n\nПока не было ни одной выдачи."
    else:
        lines = ["📜 <b>Последние 10 записей:</b>\n"]
        for rec in records:
            borrower = format_user_html(rec.user_name, rec.username)
            taken_str = format_iso_datetime_short(rec.taken_at)
            due_str = format_date_full(rec.due_date)
            if rec.returned_at:
                ret_str = format_iso_datetime_short(rec.returned_at)
                badge = "🔄 админ" if rec.returned_by_admin else "✅ возвращена"
                status = f"{badge} ({ret_str})"
            else:
                status = f"🔴 на руках (до {due_str})"
            lines.append(
                f"• <b>{html.escape(rec.game_name)}</b> — {borrower}\n"
                f"  Взято: {taken_str} | {status}"
            )
        text = "\n".join(lines)

    if callback.message:
        await callback.message.edit_text(
            text,
            parse_mode="HTML",
            reply_markup=admin_menu_keyboard(),
        )


@router.callback_query(F.data == "admin:clear_history")
async def cb_admin_clear_history_prompt(
    callback: CallbackQuery,
    config: Config,
) -> None:
    if not await _ensure_admin_callback(callback, config):
        return
    await callback.answer()
    if callback.message:
        await callback.message.edit_text(
            "🧹 <b>Очистить историю?</b>\n\n"
            "Будут удалены все завершённые (возвращённые) записи выдач.\n"
            "Активные выдачи (игры, которые сейчас на руках) затронуты не будут.",
            parse_mode="HTML",
            reply_markup=admin_clear_history_confirm_keyboard(),
        )


@router.callback_query(F.data == "admin:clear_history_confirm")
async def cb_admin_clear_history_confirm(
    callback: CallbackQuery,
    db: Storage,
    config: Config,
) -> None:
    if not await _ensure_admin_callback(callback, config):
        return
    deleted_count = await db.clear_history()
    if deleted_count > 0:
        await callback.answer(f"Удалено записей: {deleted_count}")
        msg = f"✅ История очищена (удалено завершённых записей: <b>{deleted_count}</b>)."
    else:
        await callback.answer("Завершённых записей нет")
        msg = "🧹 Завершённых записей в истории нет (активные выдачи сохранены)."

    if callback.message:
        await callback.message.edit_text(
            msg,
            parse_mode="HTML",
            reply_markup=admin_menu_keyboard(),
        )
