from __future__ import annotations

import html

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from bot.config import Config
from bot.storage import Storage
from bot.keyboards import (
    BTN_RETURN,
    MAIN_MENU_BUTTONS,
    cancel_inline_keyboard,
    main_menu_keyboard,
    return_comment_keyboard,
    return_games_keyboard,
)
from bot.states import ReturnGameStates
from bot.utils import (
    format_date_full,
    format_user_html,
    notify_admins,
    send_photo_report,
    toggle_selection,
)

router = Router(name="return_game")


async def _start_return_selection(
    target_message: Message,
    user_id: int,
    state: FSMContext,
    db: Storage,
    config: Config,
) -> None:
    await state.clear()
    loans = await db.get_user_active_loans(user_id)
    if not loans:
        await target_message.answer(
            "📦 У вас сейчас нет взятых игр.",
            reply_markup=main_menu_keyboard(is_admin=config.is_admin(user_id)),
        )
        return

    await state.set_state(ReturnGameStates.selecting_games)
    await state.update_data(selected_loan_ids=[])
    await target_message.answer(
        "📦 <b>Какие игры вы возвращаете?</b>\n"
        "Отметьте игры (можно вернуть часть, если брали несколько) и нажмите «Далее»:",
        parse_mode="HTML",
        reply_markup=return_games_keyboard(loans, set()),
    )


@router.message(F.text == BTN_RETURN)
async def start_return_flow(
    message: Message,
    state: FSMContext,
    db: Storage,
    config: Config,
) -> None:
    if message.from_user is None:
        return
    await _start_return_selection(message, message.from_user.id, state, db, config)


@router.callback_query(F.data == "rem:return")
async def cb_reminder_return_now(
    callback: CallbackQuery,
    state: FSMContext,
    db: Storage,
    config: Config,
) -> None:
    await callback.answer()
    if callback.message:
        await _start_return_selection(
            callback.message,
            callback.from_user.id,
            state,
            db,
            config,
        )


@router.callback_query(F.data.startswith("rem:ext:"))
async def cb_reminder_extend_week(
    callback: CallbackQuery,
    db: Storage,
    config: Config,
    bot: Bot,
) -> None:
    payload = callback.data.split(":", 2)[2]
    user = callback.from_user

    if payload == "all":
        active = await db.get_user_active_loans(user.id)
        loan_ids = [loan.id for loan in active]
    else:
        try:
            loan_ids = [int(x) for x in payload.split(",") if x]
        except ValueError:
            await callback.answer("Некорректные данные кнопки.", show_alert=True)
            return

    extended = await db.extend_loans_due_date(loan_ids, user_id=user.id, days=7)
    if not extended:
        await callback.answer("Эти игры уже возвращены.", show_alert=True)
        if callback.message:
            await callback.message.edit_reply_markup(reply_markup=None)
        return

    games_list = "\n".join(
        f"• {html.escape(loan.game_name)} — до <b>{format_date_full(loan.due_date)}</b>"
        for loan in extended
    )
    await callback.answer("Срок продлён на 7 дней!")
    if callback.message:
        await callback.message.edit_text(
            f"⏳ <b>Срок возврата продлён на неделю!</b>\n\n{games_list}",
            parse_mode="HTML",
        )

    user_label = format_user_html(user.full_name, user.username)
    await notify_admins(
        bot,
        config,
        f"⏳ <b>Продление срока возврата</b>\n\n"
        f"👤 {user_label} продлил(а) срок на 7 дней:\n{games_list}",
    )


@router.callback_query(ReturnGameStates.selecting_games, F.data.startswith("return:toggle:"))
async def cb_toggle_return_game(
    callback: CallbackQuery,
    state: FSMContext,
    db: Storage,
) -> None:
    loan_id = int(callback.data.split(":")[2])
    data = await state.get_data()
    selected: list[int] = list(data.get("selected_loan_ids", []))

    loans = await db.get_user_active_loans(callback.from_user.id)
    valid_ids = {loan.id for loan in loans}
    selected = [lid for lid in selected if lid in valid_ids]

    if loan_id in valid_ids:
        selected = toggle_selection(selected, loan_id)
        await state.update_data(selected_loan_ids=selected)
        await callback.answer()
    else:
        await callback.answer("Эта игра уже возвращена.", show_alert=True)

    if callback.message:
        await callback.message.edit_reply_markup(
            reply_markup=return_games_keyboard(loans, set(selected))
        )


@router.callback_query(ReturnGameStates.selecting_games, F.data == "return:next")
async def cb_return_next(
    callback: CallbackQuery,
    state: FSMContext,
    db: Storage,
) -> None:
    data = await state.get_data()
    selected: list[int] = list(data.get("selected_loan_ids", []))
    if not selected:
        await callback.answer("Выберите хотя бы одну игру для возврата!", show_alert=True)
        return

    loans = await db.get_user_active_loans(callback.from_user.id)
    loan_map = {loan.id: loan for loan in loans}
    still_active = [lid for lid in selected if lid in loan_map]
    if not still_active:
        await state.clear()
        await callback.answer("Выбранные игры уже возвращены.", show_alert=True)
        if callback.message:
            await callback.message.edit_text("Все выбранные игры уже отмечены как возвращённые.")
        return

    await state.update_data(selected_loan_ids=still_active)
    chosen_names = ", ".join(html.escape(loan_map[lid].game_name) for lid in still_active)
    await state.set_state(ReturnGameStates.waiting_photo)
    await callback.answer()
    if callback.message:
        await callback.message.edit_text(
            f"📸 <b>Шаг 2 из 3: Фотоотчёт возврата</b>\n\n"
            f"Возвращаемые игры: <b>{chosen_names}</b>\n\n"
            f"Пришлите, пожалуйста, <b>фотографию</b> возвращённых игр "
            f"(подтверждение, что коробки на месте и в порядке — шаг обязательный).",
            parse_mode="HTML",
            reply_markup=cancel_inline_keyboard(),
        )


@router.message(ReturnGameStates.waiting_photo, F.photo)
async def process_return_photo(
    message: Message,
    state: FSMContext,
) -> None:
    photo_file_id = message.photo[-1].file_id
    await state.update_data(return_photo_file_id=photo_file_id)
    await state.set_state(ReturnGameStates.waiting_comment)
    await message.answer(
        "💬 <b>Шаг 3 из 3: Комментарий о состоянии</b>\n\n"
        "Напишите комментарий (например, «все карты на месте») "
        "или нажмите «Всё ок, без комментария»:",
        parse_mode="HTML",
        reply_markup=return_comment_keyboard(),
    )


@router.message(ReturnGameStates.waiting_photo, ~F.text.in_(MAIN_MENU_BUTTONS))
async def process_return_photo_invalid(message: Message) -> None:
    await message.answer(
        "📸 Без фотоотчёта вернуть игру нельзя.\n"
        "Пожалуйста, пришлите именно <b>фотографию</b> возвращённых коробок 👇",
        parse_mode="HTML",
        reply_markup=cancel_inline_keyboard(),
    )


async def _finalize_return(
    bot: Bot,
    user_id: int,
    full_name: str,
    username: str | None,
    state: FSMContext,
    db: Storage,
    config: Config,
    comment: str | None,
    reply_target: Message,
) -> None:
    data = await state.get_data()
    loan_ids: list[int] = list(data.get("selected_loan_ids", []))
    photo_file_id: str = data["return_photo_file_id"]

    returned = await db.return_loans(
        loan_ids=loan_ids,
        user_id=user_id,
        return_photo_file_id=photo_file_id,
        return_comment=comment,
    )
    await state.clear()

    if not returned:
        await reply_target.answer(
            "Эти игры уже были отмечены как возвращённые.",
            reply_markup=main_menu_keyboard(is_admin=config.is_admin(user_id)),
        )
        return

    games_bullet_list = "\n".join(f"• {html.escape(loan.game_name)}" for loan in returned)
    user_label = format_user_html(full_name, username)
    comment_line = f"\n💬 Комментарий: {html.escape(comment)}" if comment else ""

    report_caption = (
        f"📦 <b>Возврат игр</b>\n\n"
        f"👤 Кто вернул: {user_label}\n"
        f"🎲 Игры:\n{games_bullet_list}"
        f"{comment_line}"
    )
    await send_photo_report(bot, config, photo_file_id, report_caption)

    await reply_target.answer(
        f"✅ <b>Спасибо! Возврат оформлен.</b>\n\n"
        f"🎲 Возвращённые игры:\n{games_bullet_list}"
        f"{comment_line}",
        parse_mode="HTML",
        reply_markup=main_menu_keyboard(is_admin=config.is_admin(user_id)),
    )


@router.callback_query(ReturnGameStates.waiting_comment, F.data == "return:skip_comment")
async def cb_return_skip_comment(
    callback: CallbackQuery,
    state: FSMContext,
    db: Storage,
    config: Config,
    bot: Bot,
) -> None:
    await callback.answer()
    if callback.message:
        await callback.message.edit_reply_markup(reply_markup=None)
        await _finalize_return(
            bot=bot,
            user_id=callback.from_user.id,
            full_name=callback.from_user.full_name,
            username=callback.from_user.username,
            state=state,
            db=db,
            config=config,
            comment=None,
            reply_target=callback.message,
        )


@router.message(ReturnGameStates.waiting_comment, F.text, ~F.text.in_(MAIN_MENU_BUTTONS))
async def process_return_comment(
    message: Message,
    state: FSMContext,
    db: Storage,
    config: Config,
    bot: Bot,
) -> None:
    user = message.from_user
    if user is None:
        return
    comment = (message.text or "").strip() or None
    await _finalize_return(
        bot=bot,
        user_id=user.id,
        full_name=user.full_name,
        username=user.username,
        state=state,
        db=db,
        config=config,
        comment=comment,
        reply_target=message,
    )


@router.message(ReturnGameStates.waiting_comment, ~F.text.in_(MAIN_MENU_BUTTONS))
async def process_return_comment_invalid(message: Message) -> None:
    await message.answer(
        "Напишите текстовый комментарий или нажмите «Всё ок, без комментария»:",
        reply_markup=return_comment_keyboard(),
    )
