from __future__ import annotations

import html
from datetime import date, datetime, timedelta

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from bot.config import Config
from bot.storage import GameNotFoundError, GamesAlreadyTakenError, Storage
from bot.keyboards import (
    BTN_TAKE,
    MAIN_MENU_BUTTONS,
    cancel_inline_keyboard,
    due_date_keyboard,
    main_menu_keyboard,
    take_comment_keyboard,
    take_games_keyboard,
    waitlist_single_keyboard,
)
from bot.states import TakeGameStates
from bot.utils import (
    format_date_full,
    format_date_short,
    format_user_html,
    format_user_plain,
    parse_due_date,
    send_photo_report,
    toggle_selection,
)

router = Router(name="take")


@router.message(F.text == BTN_TAKE)
async def start_take_flow(
    message: Message,
    state: FSMContext,
    db: Storage,
) -> None:
    await state.clear()
    games = await db.list_active_games_with_status()
    if not games:
        await message.answer("В коллекции пока нет доступных игр.")
        return

    await state.set_state(TakeGameStates.selecting_games)
    await state.update_data(selected_game_ids=[])
    await message.answer(
        "🎲 <b>Какие игры вы берёте?</b>\n"
        "Нажмите на нужные игры (можно выбрать несколько), затем нажмите «Далее».\n"
        "🔒 — игра сейчас занята (нажмите, чтобы узнать у кого).",
        parse_mode="HTML",
        reply_markup=take_games_keyboard(games, set()),
    )


@router.callback_query(TakeGameStates.selecting_games, F.data.startswith("take:taken:"))
async def cb_game_taken_info(
    callback: CallbackQuery,
    db: Storage,
) -> None:
    game_id = int(callback.data.split(":")[2])
    game = await db.get_game_with_status(game_id)
    if game and game.is_taken and game.due_date is not None:
        borrower = format_user_plain(game.borrower_name or "", game.borrower_username)
        due = format_date_short(game.due_date)
        await callback.answer(
            f"🔒 «{game.name}» сейчас у {borrower} до {due}",
            show_alert=True,
        )
        if callback.message and game.borrower_id != callback.from_user.id:
            await callback.message.answer(
                f"🔒 <b>{html.escape(game.name)}</b> сейчас у {html.escape(borrower)} до {due}.\n"
                f"Хотите получить уведомление, когда игра освободится?",
                parse_mode="HTML",
                reply_markup=waitlist_single_keyboard(game.id, game.name),
            )
    else:
        await callback.answer("Эта игра уже освободилась! Обновите выбор.", show_alert=True)


@router.callback_query(TakeGameStates.selecting_games, F.data.startswith("take:toggle:"))
async def cb_toggle_take_game(
    callback: CallbackQuery,
    state: FSMContext,
    db: Storage,
) -> None:
    game_id = int(callback.data.split(":")[2])
    data = await state.get_data()
    selected: list[int] = list(data.get("selected_game_ids", []))

    games = await db.list_active_games_with_status()
    game_map = {g.id: g for g in games}
    target = game_map.get(game_id)

    if target is None:
        await callback.answer("Игра не найдена.", show_alert=True)
        return

    if target.is_taken and target.due_date is not None:
        selected = [gid for gid in selected if gid != game_id]
        await state.update_data(selected_game_ids=selected)
        borrower = format_user_plain(target.borrower_name or "", target.borrower_username)
        await callback.answer(
            f"🔒 «{target.name}» уже взял(а) {borrower} до {format_date_short(target.due_date)}",
            show_alert=True,
        )
    else:
        selected = toggle_selection(selected, game_id)
        await state.update_data(selected_game_ids=selected)
        await callback.answer()

    if callback.message:
        await callback.message.edit_reply_markup(
            reply_markup=take_games_keyboard(games, set(selected))
        )


@router.callback_query(TakeGameStates.selecting_games, F.data == "take:next")
async def cb_take_next(
    callback: CallbackQuery,
    state: FSMContext,
    db: Storage,
) -> None:
    data = await state.get_data()
    selected: list[int] = list(data.get("selected_game_ids", []))
    if not selected:
        await callback.answer("Выберите хотя бы одну игру!", show_alert=True)
        return

    games = await db.list_active_games_with_status()
    game_map = {g.id: g for g in games}
    still_free = [gid for gid in selected if gid in game_map and not game_map[gid].is_taken]
    if len(still_free) != len(selected):
        await state.update_data(selected_game_ids=still_free)
        await callback.answer(
            "Некоторые выбранные игры уже успели взять. Проверьте список.",
            show_alert=True,
        )
        if callback.message:
            await callback.message.edit_reply_markup(
                reply_markup=take_games_keyboard(games, set(still_free))
            )
        return

    chosen_names = ", ".join(html.escape(game_map[gid].name) for gid in still_free)
    await state.set_state(TakeGameStates.waiting_photo)
    await callback.answer()
    if callback.message:
        await callback.message.edit_text(
            f"📸 <b>Шаг 2 из 4: Фотоотчёт</b>\n\n"
            f"Выбранные игры: <b>{chosen_names}</b>\n\n"
            f"Пришлите, пожалуйста, <b>фотографию</b> взятых коробок "
            f"(это обязательный шаг).",
            parse_mode="HTML",
            reply_markup=cancel_inline_keyboard(),
        )


@router.message(TakeGameStates.waiting_photo, F.photo)
async def process_take_photo(
    message: Message,
    state: FSMContext,
) -> None:
    photo_file_id = message.photo[-1].file_id
    await state.update_data(take_photo_file_id=photo_file_id)
    await state.set_state(TakeGameStates.waiting_due_date)
    await message.answer(
        "📅 <b>Шаг 3 из 4: Дата возврата</b>\n\n"
        "Выберите срок возврата кнопкой ниже или введите свою дату текстом "
        "в формате <code>ДД.ММ</code> или <code>ДД.ММ.ГГГГ</code>:",
        parse_mode="HTML",
        reply_markup=due_date_keyboard(),
    )


@router.message(TakeGameStates.waiting_photo, ~F.text.in_(MAIN_MENU_BUTTONS))
async def process_take_photo_invalid(message: Message) -> None:
    await message.answer(
        "📸 Для продолжения нужно отправить именно <b>фотографию</b> взятых игр "
        "(не текст, не стикер и не файл).\n"
        "Сделайте фото коробок и пришлите его сюда 👇",
        parse_mode="HTML",
        reply_markup=cancel_inline_keyboard(),
    )


@router.callback_query(TakeGameStates.waiting_due_date, F.data.startswith("take:due:"))
async def cb_take_due_preset(
    callback: CallbackQuery,
    state: FSMContext,
    config: Config,
) -> None:
    days = int(callback.data.split(":")[2])
    today = datetime.now(config.timezone).date()
    due_date = today + timedelta(days=days)
    await state.update_data(due_date=due_date.isoformat())
    await state.set_state(TakeGameStates.waiting_comment)
    await callback.answer()
    if callback.message:
        await callback.message.edit_text(
            f"💬 <b>Шаг 4 из 4: Комментарий</b>\n\n"
            f"Дата возврата: <b>{format_date_full(due_date)}</b>\n\n"
            f"Напишите комментарий (например, «верну на выходных») или нажмите «Пропустить»:",
            parse_mode="HTML",
            reply_markup=take_comment_keyboard(),
        )


@router.message(TakeGameStates.waiting_due_date, F.text, ~F.text.in_(MAIN_MENU_BUTTONS))
async def process_take_due_text(
    message: Message,
    state: FSMContext,
    config: Config,
) -> None:
    today = datetime.now(config.timezone).date()
    parsed = parse_due_date(message.text or "", today)
    if parsed is None:
        await message.answer(
            "❌ Не удалось распознать дату или она уже в прошлом.\n"
            "Введите дату в формате <code>ДД.ММ</code> (например, <code>25.05</code>) "
            "или <code>ДД.ММ.ГГГГ</code>, либо выберите кнопку выше:",
            parse_mode="HTML",
            reply_markup=due_date_keyboard(),
        )
        return

    await state.update_data(due_date=parsed.isoformat())
    await state.set_state(TakeGameStates.waiting_comment)
    await message.answer(
        f"💬 <b>Шаг 4 из 4: Комментарий</b>\n\n"
        f"Дата возврата: <b>{format_date_full(parsed)}</b>\n\n"
        f"Напишите комментарий (например, «верну на выходных») или нажмите «Пропустить»:",
        parse_mode="HTML",
        reply_markup=take_comment_keyboard(),
    )


@router.message(TakeGameStates.waiting_due_date, ~F.text.in_(MAIN_MENU_BUTTONS))
async def process_take_due_invalid(message: Message) -> None:
    await message.answer(
        "Выберите срок кнопкой или введите дату текстом в формате <code>ДД.ММ</code>:",
        parse_mode="HTML",
        reply_markup=due_date_keyboard(),
    )


async def _finalize_take(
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
    game_ids: list[int] = list(data.get("selected_game_ids", []))
    photo_file_id: str = data["take_photo_file_id"]
    due_date = date.fromisoformat(data["due_date"])

    try:
        loans = await db.create_loans(
            game_ids=game_ids,
            user_id=user_id,
            user_name=full_name,
            username=username,
            due_date=due_date,
            take_photo_file_id=photo_file_id,
            take_comment=comment,
        )
    except GamesAlreadyTakenError as exc:
        taken_names = ", ".join(html.escape(g.name) for g in exc.taken_games)
        games = await db.list_active_games_with_status()
        taken_ids = {g.id for g in exc.taken_games}
        remaining = [gid for gid in game_ids if gid not in taken_ids]
        await state.set_state(TakeGameStates.selecting_games)
        await state.update_data(selected_game_ids=remaining)
        await reply_target.answer(
            f"⚠️ Пока вы оформляли выдачу, следующие игры уже успели забрать: "
            f"<b>{taken_names}</b>.\n\n"
            f"Пожалуйста, скорректируйте выбор:",
            parse_mode="HTML",
            reply_markup=take_games_keyboard(games, set(remaining)),
        )
        return
    except GameNotFoundError:
        await state.clear()
        await reply_target.answer(
            "⚠️ Одна из выбранных игр была удалена из коллекции. Попробуйте начать заново.",
            reply_markup=main_menu_keyboard(is_admin=config.is_admin(user_id)),
        )
        return

    await state.clear()

    games_bullet_list = "\n".join(f"• {html.escape(loan.game_name)}" for loan in loans)
    user_label = format_user_html(full_name, username)
    due_str = format_date_full(due_date)
    comment_line = f"\n💬 Комментарий: {html.escape(comment)}" if comment else ""

    report_caption = (
        f"🎲 <b>Выдача игр</b>\n\n"
        f"👤 Кто взял: {user_label}\n"
        f"📦 Игры:\n{games_bullet_list}\n"
        f"📅 Вернуть до: <b>{due_str}</b>"
        f"{comment_line}"
    )
    await send_photo_report(bot, config, photo_file_id, report_caption)

    await reply_target.answer(
        f"✅ <b>Готово! Выдача оформлена.</b>\n\n"
        f"📦 Игры:\n{games_bullet_list}\n"
        f"📅 Срок возврата: <b>{due_str}</b>"
        f"{comment_line}\n\n"
        f"Приятной игры! 🎉",
        parse_mode="HTML",
        reply_markup=main_menu_keyboard(is_admin=config.is_admin(user_id)),
    )


@router.callback_query(TakeGameStates.waiting_comment, F.data == "take:skip_comment")
async def cb_take_skip_comment(
    callback: CallbackQuery,
    state: FSMContext,
    db: Storage,
    config: Config,
    bot: Bot,
) -> None:
    await callback.answer()
    if callback.message:
        await callback.message.edit_reply_markup(reply_markup=None)
        await _finalize_take(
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


@router.message(TakeGameStates.waiting_comment, F.text, ~F.text.in_(MAIN_MENU_BUTTONS))
async def process_take_comment(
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
    await _finalize_take(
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


@router.message(TakeGameStates.waiting_comment, ~F.text.in_(MAIN_MENU_BUTTONS))
async def process_take_comment_invalid(message: Message) -> None:
    await message.answer(
        "Напишите текстовый комментарий или нажмите «Пропустить»:",
        reply_markup=take_comment_keyboard(),
    )
