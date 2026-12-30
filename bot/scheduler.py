from __future__ import annotations

import html
import logging
from collections import defaultdict
from datetime import date, datetime

from aiogram import Bot
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger

from bot.config import Config
from bot.keyboards import reminder_keyboard
from bot.storage import LoanRecord, Storage
from bot.utils import format_date_full, format_user_html, notify_admins

logger = logging.getLogger(__name__)


def _group_by_user(loans: list[LoanRecord]) -> dict[int, list[LoanRecord]]:
    grouped: dict[int, list[LoanRecord]] = defaultdict(list)
    for loan in loans:
        grouped[loan.user_id].append(loan)
    return dict(grouped)


async def run_reminder_check(
    bot: Bot,
    storage: Storage,
    config: Config,
    today: date | None = None,
    enforce_daytime: bool = False,
) -> tuple[int, int]:
    """Check active loans and send upcoming/overdue reminders.

    When `enforce_daytime=True`, skips sending before `config.reminder_hour` (e.g. 11:00)
    in `config.timezone`. Returns (upcoming_borrowers_notified, overdue_borrowers_notified).
    """
    now = datetime.now(config.timezone)
    if enforce_daytime and now.hour < config.reminder_hour:
        return 0, 0

    current_date = today if today is not None else now.date()
    upcoming, overdue = await storage.get_loans_needing_reminders(current_date)

    upcoming_notified = 0
    for user_id, user_loans in _group_by_user(upcoming).items():
        lines = ["⏰ <b>Напоминание о возврате игр</b>\n", "Скоро пора возвращать:"]
        for loan in user_loans:
            days_left = (loan.due_date - current_date).days
            when = "сегодня" if days_left == 0 else "завтра"
            lines.append(
                f"• <b>{html.escape(loan.game_name)}</b> — до {format_date_full(loan.due_date)} ({when})"
            )
        lines.append("\nВы можете вернуть игры сейчас или продлить срок на неделю:")

        loan_ids = [loan.id for loan in user_loans]
        try:
            await bot.send_message(
                chat_id=user_id,
                text="\n".join(lines),
                parse_mode="HTML",
                reply_markup=reminder_keyboard(loan_ids),
            )
            await storage.mark_loans_reminded(loan_ids, current_date, "upcoming")
            upcoming_notified += 1
        except Exception:
            logger.exception("Failed to send upcoming reminder to user_id=%s", user_id)

    overdue_notified = 0
    admin_overdue_lines: list[str] = []

    for user_id, user_loans in _group_by_user(overdue).items():
        lines = [
            "⚠️ <b>Напоминание о просроченном возврате</b>\n",
            "Срок возврата следующих игр уже прошёл:",
        ]
        sample = user_loans[0]
        borrower_label = format_user_html(sample.user_name, sample.username)

        for loan in user_loans:
            overdue_days = (current_date - loan.due_date).days
            lines.append(
                f"• <b>{html.escape(loan.game_name)}</b> — срок был до "
                f"{format_date_full(loan.due_date)} (просрочено: {overdue_days} дн.)"
            )
            admin_overdue_lines.append(
                f"• <b>{html.escape(loan.game_name)}</b> — {borrower_label}, "
                f"до {format_date_full(loan.due_date)} (просрочено: {overdue_days} дн.)"
            )
        lines.append("\nПожалуйста, верните игры или продлите срок:")

        loan_ids = [loan.id for loan in user_loans]
        try:
            await bot.send_message(
                chat_id=user_id,
                text="\n".join(lines),
                parse_mode="HTML",
                reply_markup=reminder_keyboard(loan_ids),
            )
            await storage.mark_loans_reminded(loan_ids, current_date, "overdue")
            overdue_notified += 1
        except Exception:
            logger.exception("Failed to send overdue reminder to user_id=%s", user_id)

    if admin_overdue_lines:
        admin_text = (
            "🚨 <b>Просроченные возвраты игр:</b>\n\n"
            + "\n".join(admin_overdue_lines)
        )
        await notify_admins(bot, config, admin_text)

    return upcoming_notified, overdue_notified


def create_scheduler(bot: Bot, storage: Storage, config: Config) -> AsyncIOScheduler:
    """Create hourly reminder scheduler (sends only during daytime after reminder_hour)."""
    scheduler = AsyncIOScheduler(timezone=config.timezone)
    scheduler.add_job(
        run_reminder_check,
        trigger=IntervalTrigger(hours=1, timezone=config.timezone),
        kwargs={
            "bot": bot,
            "storage": storage,
            "config": config,
            "enforce_daytime": True,
        },
        id="hourly_reminders",
        replace_existing=True,
        misfire_grace_time=1800,
    )
    return scheduler
