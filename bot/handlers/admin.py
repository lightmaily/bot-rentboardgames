from __future__ import annotations

import html
import logging
from datetime import datetime

from aiogram import Bot, F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from bot.config import Config
from bot.keyboards import (
    BTN_ADMIN,
    MAIN_MENU_BUTTONS,
    admin_clear_history_confirm_keyboard,
    admin_delete_confirm_keyboard,
    admin_delete_game_keyboard,
    admin_edit_info_field_keyboard,
    admin_edit_info_games_keyboard,
    admin_force_return_confirm_keyboard,
    admin_force_return_keyboard,
    admin_menu_keyboard,
    cancel_inline_keyboard,
    main_menu_keyboard,
    recall_borrower_keyboard,
)
from bot.states import AdminStates
from bot.storage import Storage
from bot.utils import (
    format_date_full,
    format_iso_datetime_short,
    format_user_html,
    notify_waitlist,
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
            "🔄 <b>Принудительный возврат</b>\nВыберите игру:",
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
    bot: Bot,
) -> None:
    if not await _ensure_admin_callback(callback, config):
        return
    loan_id = int(callback.data.split(":")[2])
    returned = await db.force_return_loan(loan_id)
    if returned is None:
        await callback.answer("Выдача уже была закрыта.", show_alert=True)
    else:
        await callback.answer("Игра возвращена!")
        try:
            await bot.send_message(
                chat_id=returned.user_id,
                text=(
                    f"✅ Владелец отметил возврат игры "
                    f"<b>{html.escape(returned.game_name)}</b> — спасибо!"
                ),
                parse_mode="HTML",
            )
        except Exception:
            logger.exception("Failed to notify borrower user_id=%s about manual return", returned.user_id)

        await notify_waitlist(
            bot,
            db,
            [(returned.game_id, returned.game_name)],
            exclude_user_id=returned.user_id,
        )

    if callback.message:
        if returned is not None:
            msg = (
                f"✅ Игра <b>{html.escape(returned.game_name)}</b> "
                f"возвращена в статус «Свободна», заёмщик уведомлён."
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


# --- Extension request approval / rejection ---


@router.callback_query(F.data.startswith("admin:ext_approve:"))
async def cb_admin_ext_approve(
    callback: CallbackQuery,
    db: Storage,
    config: Config,
    bot: Bot,
) -> None:
    if not await _ensure_admin_callback(callback, config):
        return
    req_id = int(callback.data.split(":")[2])
    req, extended = await db.resolve_extension_request(req_id, approve=True)
    if req is None:
        await callback.answer("Запрос уже обработан.", show_alert=True)
        if callback.message:
            await callback.message.edit_reply_markup(reply_markup=None)
        return

    await callback.answer("Продление одобрено!")
    borrower = format_user_html(req.user_name, req.username)
    if extended:
        games_list = "\n".join(
            f"• <b>{html.escape(l.game_name)}</b> — до <b>{format_date_full(l.due_date)}</b>"
            for l in extended
        )
        admin_msg = (
            f"✅ <b>Продление одобрено (+{req.days} дн.)</b>\n\n"
            f"👤 {borrower}\n{games_list}"
        )
        user_msg = (
            f"✅ <b>Владелец одобрил продление на {req.days} дней!</b>\n\n"
            f"Новые сроки возврата:\n{games_list}"
        )
    else:
        admin_msg = f"ℹ️ Запрос от {borrower} одобрен, но все игры из него уже возвращены."
        user_msg = "ℹ️ Запрос на продление одобрен, но указанные игры уже возвращены."

    if callback.message:
        await callback.message.edit_text(admin_msg, parse_mode="HTML")

    try:
        await bot.send_message(chat_id=req.user_id, text=user_msg, parse_mode="HTML")
    except Exception:
        logger.exception("Failed to notify user_id=%s about approved extension", req.user_id)


@router.callback_query(F.data.startswith("admin:ext_reject:"))
async def cb_admin_ext_reject(
    callback: CallbackQuery,
    db: Storage,
    config: Config,
    bot: Bot,
) -> None:
    if not await _ensure_admin_callback(callback, config):
        return
    req_id = int(callback.data.split(":")[2])
    req, _ = await db.resolve_extension_request(req_id, approve=False)
    if req is None:
        await callback.answer("Запрос уже обработан.", show_alert=True)
        if callback.message:
            await callback.message.edit_reply_markup(reply_markup=None)
        return

    await callback.answer("Запрос отклонён")
    borrower = format_user_html(req.user_name, req.username)
    games_bullets = "\n".join(f"• {html.escape(name)}" for name in req.game_names)

    if callback.message:
        await callback.message.edit_text(
            f"❌ <b>Запрос на продление отклонён</b>\n\n"
            f"👤 {borrower}\n🎲 Игры:\n{games_bullets}",
            parse_mode="HTML",
        )

    try:
        await bot.send_message(
            chat_id=req.user_id,
            text=(
                f"❌ <b>Владелец отклонил запрос на продление</b>\n\n"
                f"🎲 Игры:\n{games_bullets}\n\n"
                f"Пожалуйста, постарайтесь вернуть их в прежний срок."
            ),
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(
                inline_keyboard=[
                    [InlineKeyboardButton(text="📦 Вернуть сейчас", callback_data="rem:return")]
                ]
            ),
        )
    except Exception:
        logger.exception("Failed to notify user_id=%s about rejected extension", req.user_id)


# --- Edit game description & return checklist ---


@router.callback_query(F.data == "admin:edit_info")
async def cb_admin_edit_info_list(
    callback: CallbackQuery,
    state: FSMContext,
    db: Storage,
    config: Config,
) -> None:
    if not await _ensure_admin_callback(callback, config):
        return
    await state.clear()
    await callback.answer()
    games = await db.list_active_games_with_status()
    if not games:
        if callback.message:
            await callback.message.edit_text(
                "📝 Нет активных игр.",
                reply_markup=admin_menu_keyboard(),
            )
        return

    if callback.message:
        await callback.message.edit_text(
            "📝 <b>Описание и памятка комплектности</b>\nВыберите игру:",
            parse_mode="HTML",
            reply_markup=admin_edit_info_games_keyboard(games),
        )


@router.callback_query(F.data.startswith("admin:info_pick:"))
async def cb_admin_info_pick(
    callback: CallbackQuery,
    db: Storage,
    config: Config,
) -> None:
    if not await _ensure_admin_callback(callback, config):
        return
    game_id = int(callback.data.split(":")[2])
    game = await db.get_game_with_status(game_id)
    if game is None or not game.is_active:
        await callback.answer("Игра не найдена.", show_alert=True)
        return

    await callback.answer()
    desc = html.escape(game.description) if game.description else "<i>не задано</i>"
    check = html.escape(game.return_checklist) if game.return_checklist else "<i>не задана</i>"
    if callback.message:
        await callback.message.edit_text(
            f"📝 <b>{html.escape(game.name)}</b>\n\n"
            f"📖 Описание: {desc}\n"
            f"🧩 Памятка при возврате: {check}",
            parse_mode="HTML",
            reply_markup=admin_edit_info_field_keyboard(game_id),
        )


@router.callback_query(F.data.startswith("admin:info_desc:"))
async def cb_admin_info_desc(
    callback: CallbackQuery,
    state: FSMContext,
    config: Config,
) -> None:
    if not await _ensure_admin_callback(callback, config):
        return
    game_id = int(callback.data.split(":")[2])
    await state.set_state(AdminStates.waiting_game_description)
    await state.update_data(edit_game_id=game_id)
    await callback.answer()
    if callback.message:
        await callback.message.edit_text(
            "📖 Введите новое описание игры (например: <code>2–6 игроков · 30 мин · стратегия</code>).\n"
            "Отправьте <code>-</code>, чтобы очистить описание:",
            parse_mode="HTML",
            reply_markup=cancel_inline_keyboard(),
        )


@router.message(AdminStates.waiting_game_description, F.text, ~F.text.in_(MAIN_MENU_BUTTONS))
async def process_admin_game_description(
    message: Message,
    state: FSMContext,
    db: Storage,
    config: Config,
) -> None:
    if not await _ensure_admin_message(message, config):
        await state.clear()
        return
    data = await state.get_data()
    game_id = int(data["edit_game_id"])
    raw = (message.text or "").strip()
    new_desc = None if raw == "-" else raw

    updated = await db.update_game_info(
        game_id,
        description=new_desc,
        update_description=True,
    )
    await state.clear()
    if updated is None:
        await message.answer("Игра не найдена.", reply_markup=main_menu_keyboard(is_admin=True))
        return

    await message.answer(
        f"✅ Описание игры <b>{html.escape(updated.name)}</b> обновлено!",
        parse_mode="HTML",
        reply_markup=main_menu_keyboard(is_admin=True),
    )


@router.callback_query(F.data.startswith("admin:info_check:"))
async def cb_admin_info_checklist(
    callback: CallbackQuery,
    state: FSMContext,
    config: Config,
) -> None:
    if not await _ensure_admin_callback(callback, config):
        return
    game_id = int(callback.data.split(":")[2])
    await state.set_state(AdminStates.waiting_game_checklist)
    await state.update_data(edit_game_id=game_id)
    await callback.answer()
    if callback.message:
        await callback.message.edit_text(
            "🧩 Введите памятку по комплектности при возврате "
            "(например: <code>Проверь 54 карты, 4 фишки и правила</code>).\n"
            "Отправьте <code>-</code>, чтобы убрать памятку:",
            parse_mode="HTML",
            reply_markup=cancel_inline_keyboard(),
        )


@router.message(AdminStates.waiting_game_checklist, F.text, ~F.text.in_(MAIN_MENU_BUTTONS))
async def process_admin_game_checklist(
    message: Message,
    state: FSMContext,
    db: Storage,
    config: Config,
) -> None:
    if not await _ensure_admin_message(message, config):
        await state.clear()
        return
    data = await state.get_data()
    game_id = int(data["edit_game_id"])
    raw = (message.text or "").strip()
    new_check = None if raw == "-" else raw

    updated = await db.update_game_info(
        game_id,
        return_checklist=new_check,
        update_checklist=True,
    )
    await state.clear()
    if updated is None:
        await message.answer("Игра не найдена.", reply_markup=main_menu_keyboard(is_admin=True))
        return

    await message.answer(
        f"✅ Памятка комплектности для <b>{html.escape(updated.name)}</b> обновлена!",
        parse_mode="HTML",
        reply_markup=main_menu_keyboard(is_admin=True),
    )


# --- Collection statistics ---


@router.callback_query(F.data == "admin:stats")
async def cb_admin_stats(
    callback: CallbackQuery,
    db: Storage,
    config: Config,
) -> None:
    if not await _ensure_admin_callback(callback, config):
        return
    await callback.answer()
    stats = await db.get_stats()

    lines = [
        "📈 <b>Статистика коллекции</b>\n",
        f"🎲 Всего активных игр: <b>{stats.total_games}</b> "
        f"(🟢 свободно: {stats.free_games}, 🔴 на руках: {stats.taken_games})",
        f"📦 Выдач в базе: <b>{stats.total_loans}</b> "
        f"(активных: {stats.active_loans}, завершённых: {stats.completed_loans})",
    ]
    if stats.avg_days_held is not None:
        lines.append(f"⏱ Средний срок на руках: <b>{stats.avg_days_held} дн.</b>")

    if stats.top_games:
        lines.append("\n🏆 <b>Топ игр:</b>")
        for idx, (name, cnt) in enumerate(stats.top_games, start=1):
            lines.append(f"  {idx}. {html.escape(name)} — {cnt}")

    if stats.top_borrowers:
        lines.append("\n👥 <b>Чаще всего берут:</b>")
        for idx, (borrower, cnt) in enumerate(stats.top_borrowers, start=1):
            lines.append(f"  {idx}. {html.escape(borrower)} — {cnt}")

    if callback.message:
        await callback.message.edit_text(
            "\n".join(lines),
            parse_mode="HTML",
            reply_markup=admin_menu_keyboard(),
        )
