from __future__ import annotations

from typing import Any, Awaitable, Callable

from aiogram import BaseMiddleware
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message, TelegramObject

from bot.config import Config
from bot.storage import Storage
from bot.states import AuthStates


class AccessControlMiddleware(BaseMiddleware):
    """Enforces optional ACCESS_PASSWORD before users can interact with the bot."""

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        config: Config = data["config"]
        if not config.access_password:
            return await handler(event, data)

        user = data.get("event_from_user")
        if user is None or config.is_admin(user.id):
            return await handler(event, data)

        db: Storage = data["db"]
        if await db.is_user_authorized(user.id):
            return await handler(event, data)

        state: FSMContext | None = data.get("state")
        current_state = await state.get_state() if state else None
        if current_state == AuthStates.waiting_password.state:
            return await handler(event, data)

        if isinstance(event, Message) and event.text and event.text.startswith("/start"):
            return await handler(event, data)

        if state is not None:
            await state.set_state(AuthStates.waiting_password)

        prompt = "🔒 Для доступа к боту введите пароль:"
        if isinstance(event, CallbackQuery):
            await event.answer("Требуется авторизация", show_alert=True)
            if event.message:
                await event.message.answer(prompt)
        elif isinstance(event, Message):
            await event.answer(prompt)
        return None
