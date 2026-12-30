from __future__ import annotations

from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
)
from aiogram.utils.keyboard import InlineKeyboardBuilder

from bot.storage import GameWithStatus, LoanRecord
from bot.utils import format_date_short

BTN_TAKE = "🎲 Взять игру"
BTN_RETURN = "📦 Вернуть игру"
BTN_LIST = "📋 Список игр"
BTN_MY_GAMES = "🎒 Мои игры"
BTN_ADMIN = "⚙️ Админка"

MAIN_MENU_BUTTONS = frozenset({BTN_TAKE, BTN_RETURN, BTN_LIST, BTN_MY_GAMES, BTN_ADMIN})


def main_menu_keyboard(is_admin: bool = False) -> ReplyKeyboardMarkup:
    second_row = [KeyboardButton(text=BTN_LIST), KeyboardButton(text=BTN_MY_GAMES)]
    if is_admin:
        second_row.append(KeyboardButton(text=BTN_ADMIN))
    rows = [
        [KeyboardButton(text=BTN_TAKE), KeyboardButton(text=BTN_RETURN)],
        second_row,
    ]
    return ReplyKeyboardMarkup(
        keyboard=rows,
        resize_keyboard=True,
        is_persistent=True,
    )


def cancel_inline_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="❌ Отмена", callback_data="flow:cancel")]
        ]
    )


def take_games_keyboard(
    games: list[GameWithStatus],
    selected_ids: set[int],
) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for game in games:
        if game.is_taken:
            text = f"🔒 {game.name}"
            cb = f"take:taken:{game.id}"
        elif game.id in selected_ids:
            text = f"✅ {game.name}"
            cb = f"take:toggle:{game.id}"
        else:
            text = f"⬜ {game.name}"
            cb = f"take:toggle:{game.id}"
        builder.button(text=text, callback_data=cb)

    builder.adjust(2)
    builder.row(
        InlineKeyboardButton(
            text=f"➡️ Далее (выбрано: {len(selected_ids)})",
            callback_data="take:next",
        ),
        InlineKeyboardButton(text="❌ Отмена", callback_data="flow:cancel"),
    )
    return builder.as_markup()


def due_date_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="Через 3 дня", callback_data="take:due:3"),
                InlineKeyboardButton(text="Через неделю", callback_data="take:due:7"),
            ],
            [
                InlineKeyboardButton(text="Через 2 недели", callback_data="take:due:14"),
                InlineKeyboardButton(text="Через месяц", callback_data="take:due:30"),
            ],
            [InlineKeyboardButton(text="❌ Отмена", callback_data="flow:cancel")],
        ]
    )


def take_comment_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="⏭ Пропустить", callback_data="take:skip_comment")],
            [InlineKeyboardButton(text="❌ Отмена", callback_data="flow:cancel")],
        ]
    )


def return_games_keyboard(
    loans: list[LoanRecord],
    selected_loan_ids: set[int],
) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for loan in loans:
        prefix = "✅" if loan.id in selected_loan_ids else "⬜"
        builder.button(
            text=f"{prefix} {loan.game_name}",
            callback_data=f"return:toggle:{loan.id}",
        )
    builder.adjust(2)
    builder.row(
        InlineKeyboardButton(
            text=f"➡️ Далее (выбрано: {len(selected_loan_ids)})",
            callback_data="return:next",
        ),
        InlineKeyboardButton(text="❌ Отмена", callback_data="flow:cancel"),
    )
    return builder.as_markup()


def return_comment_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="👍 Всё ок, без комментария",
                    callback_data="return:skip_comment",
                )
            ],
            [InlineKeyboardButton(text="❌ Отмена", callback_data="flow:cancel")],
        ]
    )


def reminder_keyboard(loan_ids: list[int]) -> InlineKeyboardMarkup:
    ids_payload = ",".join(str(lid) for lid in loan_ids)
    ext_cb = f"rem:ext:{ids_payload}"
    if len(ext_cb.encode("utf-8")) > 64:
        ext_cb = "rem:ext:all"
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="📦 Вернуть сейчас", callback_data="rem:return")],
            [InlineKeyboardButton(text="⏳ Продлить на неделю", callback_data=ext_cb)],
        ]
    )


def recall_borrower_keyboard(loan_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="⚡ Верну как можно скорее",
                    callback_data=f"recall:soon:{loan_id}",
                )
            ],
            [InlineKeyboardButton(text="📦 Вернуть сейчас", callback_data="rem:return")],
        ]
    )


def recall_comment_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="⏭ Пропустить", callback_data="recall:skip_comment")],
            [InlineKeyboardButton(text="❌ Отмена", callback_data="flow:cancel")],
        ]
    )


def games_list_actions_keyboard(has_taken_games: bool) -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton(text="📖 Описания игр", callback_data="games:descriptions")]]
    if has_taken_games:
        rows.append(
            [
                InlineKeyboardButton(
                    text="🔔 Уведомить, когда освободится",
                    callback_data="wait:menu",
                )
            ]
        )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def waitlist_pick_keyboard(taken_games: list[GameWithStatus]) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for game in taken_games:
        builder.button(text=f"🔔 {game.name}", callback_data=f"wait:sub:{game.id}")
    builder.adjust(2)
    return builder.as_markup()


def waitlist_single_keyboard(game_id: int, game_name: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=f"🔔 Сообщить, когда «{game_name}» освободится",
                    callback_data=f"wait:sub:{game_id}",
                )
            ]
        ]
    )


def my_games_keyboard(loan_ids: list[int]) -> InlineKeyboardMarkup:
    ids_payload = ",".join(str(lid) for lid in loan_ids)
    ext_cb = f"rem:ext:{ids_payload}"
    if len(ext_cb.encode("utf-8")) > 64:
        ext_cb = "rem:ext:all"
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="📦 Вернуть сейчас", callback_data="rem:return")],
            [InlineKeyboardButton(text="⏳ Продлить на неделю", callback_data=ext_cb)],
        ]
    )


def admin_ext_decision_keyboard(request_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="✅ Одобрить (+7 дней)",
                    callback_data=f"admin:ext_approve:{request_id}",
                )
            ],
            [
                InlineKeyboardButton(
                    text="❌ Отклонить",
                    callback_data=f"admin:ext_reject:{request_id}",
                )
            ],
        ]
    )


def admin_menu_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="📊 Активные выдачи", callback_data="admin:active")],
            [
                InlineKeyboardButton(
                    text="🔄 Принудительный возврат",
                    callback_data="admin:force_return",
                )
            ],
            [
                InlineKeyboardButton(text="➕ Добавить игру", callback_data="admin:add_game"),
                InlineKeyboardButton(text="🗑 Удалить игру", callback_data="admin:delete_game"),
            ],
            [
                InlineKeyboardButton(
                    text="📝 Описание / комплект",
                    callback_data="admin:edit_info",
                ),
                InlineKeyboardButton(text="📈 Статистика", callback_data="admin:stats"),
            ],
            [
                InlineKeyboardButton(text="📜 История", callback_data="admin:history"),
                InlineKeyboardButton(text="🧹 Очистить историю", callback_data="admin:clear_history"),
            ],
        ]
    )


def admin_edit_info_games_keyboard(games: list[GameWithStatus]) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for game in games:
        builder.button(text=f"📝 {game.name}", callback_data=f"admin:info_pick:{game.id}")
    builder.adjust(2)
    builder.row(InlineKeyboardButton(text="⬅️ Назад в админку", callback_data="admin:menu"))
    return builder.as_markup()


def admin_edit_info_field_keyboard(game_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="📖 Изменить описание",
                    callback_data=f"admin:info_desc:{game_id}",
                )
            ],
            [
                InlineKeyboardButton(
                    text="🧩 Изменить памятку комплектности",
                    callback_data=f"admin:info_check:{game_id}",
                )
            ],
            [InlineKeyboardButton(text="⬅️ Назад к играм", callback_data="admin:edit_info")],
        ]
    )


def admin_clear_history_confirm_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="✅ Да, очистить историю",
                    callback_data="admin:clear_history_confirm",
                )
            ],
            [InlineKeyboardButton(text="⬅️ Отмена", callback_data="admin:menu")],
        ]
    )


def admin_force_return_keyboard(loans: list[LoanRecord]) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for loan in loans:
        due = format_date_short(loan.due_date)
        builder.row(
            InlineKeyboardButton(
                text=f"🔄 {loan.game_name} — {loan.user_name} (до {due})",
                callback_data=f"admin:force_pick:{loan.id}",
            )
        )
    builder.row(InlineKeyboardButton(text="⬅️ Назад в админку", callback_data="admin:menu"))
    return builder.as_markup()


def admin_force_return_confirm_keyboard(loan_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="📣 Запросить досрочный возврат",
                    callback_data=f"admin:recall_confirm:{loan_id}",
                )
            ],
            [
                InlineKeyboardButton(
                    text="✅ Уже у меня (закрыть выдачу)",
                    callback_data=f"admin:force_confirm:{loan_id}",
                )
            ],
            [InlineKeyboardButton(text="⬅️ Отмена", callback_data="admin:force_return")],
        ]
    )


def admin_delete_game_keyboard(games: list[GameWithStatus]) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for game in games:
        status = "🔒 " if game.is_taken else ""
        builder.button(
            text=f"🗑 {status}{game.name}",
            callback_data=f"admin:del_pick:{game.id}",
        )
    builder.adjust(2)
    builder.row(InlineKeyboardButton(text="⬅️ Назад в админку", callback_data="admin:menu"))
    return builder.as_markup()


def admin_delete_confirm_keyboard(game_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="🗑 Да, скрыть игру",
                    callback_data=f"admin:del_confirm:{game_id}",
                )
            ],
            [InlineKeyboardButton(text="⬅️ Отмена", callback_data="admin:delete_game")],
        ]
    )
