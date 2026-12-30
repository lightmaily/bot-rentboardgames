from __future__ import annotations

import html
import logging
from datetime import date, datetime

from aiogram import Bot
from aiogram.types import InlineKeyboardMarkup

from bot.config import Config
from bot.storage import Storage

logger = logging.getLogger(__name__)


def toggle_selection(selected_ids: list[int], item_id: int) -> list[int]:
    """Toggle an integer ID in a multi-select list while preserving order."""
    if item_id in selected_ids:
        return [x for x in selected_ids if x != item_id]
    return [*selected_ids, item_id]


def parse_due_date(text: str, today: date) -> date | None:
    """Parse DD.MM or DD.MM.YYYY date string.

    Returns None if format is invalid, date doesn't exist, or date is in the past.
    For DD.MM, if that month/day has already passed in `today.year`, uses next year.
    """
    cleaned = text.strip()
    parts = cleaned.split(".")
    if len(parts) == 2:
        try:
            day = int(parts[0])
            month = int(parts[1])
            candidate = date(today.year, month, day)
        except ValueError:
            return None
        if candidate < today:
            try:
                candidate = date(today.year + 1, month, day)
            except ValueError:
                return None
        return candidate

    if len(parts) == 3:
        try:
            day = int(parts[0])
            month = int(parts[1])
            year = int(parts[2])
            if year < 100:
                year += 2000
            candidate = date(year, month, day)
        except ValueError:
            return None
        if candidate < today:
            return None
        return candidate

    return None


def format_date_short(d: date) -> str:
    return d.strftime("%d.%m")


def format_date_full(d: date) -> str:
    return d.strftime("%d.%m.%Y")


def format_iso_datetime_short(iso_str: str) -> str:
    try:
        dt = datetime.fromisoformat(iso_str)
        return dt.strftime("%d.%m.%Y")
    except ValueError:
        return iso_str[:10]


def format_user_html(full_name: str, username: str | None) -> str:
    safe_name = html.escape(full_name or "Пользователь")
    if username:
        safe_user = html.escape(username.lstrip("@"))
        return f"{safe_name} (@{safe_user})"
    return safe_name


def format_user_plain(full_name: str, username: str | None) -> str:
    name = full_name or "Пользователь"
    if username:
        return f"{name} (@{username.lstrip('@')})"
    return name


async def send_photo_report(
    bot: Bot,
    config: Config,
    photo_file_id: str,
    caption: str,
) -> None:
    """Send photo report to ARCHIVE_CHAT_ID if configured, else to all admins in DM."""
    targets: list[int] = (
        [config.archive_chat_id]
        if config.archive_chat_id is not None
        else list(config.admin_ids)
    )
    for chat_id in targets:
        try:
            await bot.send_photo(
                chat_id=chat_id,
                photo=photo_file_id,
                caption=caption,
                parse_mode="HTML",
            )
        except Exception:
            logger.exception("Failed to send photo report to chat_id=%s", chat_id)


async def notify_admins(
    bot: Bot,
    config: Config,
    text: str,
    reply_markup: InlineKeyboardMarkup | None = None,
) -> None:
    """Send a text notification (with optional inline keyboard) to all configured admins."""
    for admin_id in config.admin_ids:
        try:
            await bot.send_message(
                chat_id=admin_id,
                text=text,
                parse_mode="HTML",
                reply_markup=reply_markup,
            )
        except Exception:
            logger.exception("Failed to notify admin_id=%s", admin_id)


async def notify_waitlist(
    bot: Bot,
    db: Storage,
    returned_games: list[tuple[int, str]],
    exclude_user_id: int | None = None,
) -> None:
    """Notify users waiting for returned games to become available."""
    for game_id, game_name in returned_games:
        subscribers = await db.pop_waitlist(game_id)
        for uid in subscribers:
            if exclude_user_id is not None and uid == exclude_user_id:
                continue
            try:
                await bot.send_message(
                    chat_id=uid,
                    text=(
                        f"🔔 <b>Игра освободилась!</b>\n\n"
                        f"🎲 <b>{html.escape(game_name)}</b> снова свободна — "
                        f"вы можете забрать её через «🎲 Взять игру»."
                    ),
                    parse_mode="HTML",
                )
            except Exception:
                logger.exception("Failed to notify waitlist user_id=%s for game_id=%s", uid, game_id)
