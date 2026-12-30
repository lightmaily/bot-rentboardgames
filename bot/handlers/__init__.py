from aiogram import Router

from bot.handlers import admin, return_game, start, take


def setup_routers() -> Router:
    root = Router(name="root")
    root.include_router(start.router)
    root.include_router(take.router)
    root.include_router(return_game.router)
    root.include_router(admin.router)
    return root
