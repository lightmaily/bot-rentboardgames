from aiogram.fsm.state import State, StatesGroup


class AuthStates(StatesGroup):
    waiting_password = State()


class TakeGameStates(StatesGroup):
    selecting_games = State()
    waiting_photo = State()
    waiting_due_date = State()
    waiting_comment = State()


class ReturnGameStates(StatesGroup):
    selecting_games = State()
    waiting_photo = State()
    waiting_comment = State()


class RecallResponseStates(StatesGroup):
    waiting_date = State()
    waiting_comment = State()


class ExtensionRequestStates(StatesGroup):
    waiting_comment = State()


class AdminStates(StatesGroup):
    waiting_new_game_name = State()
    waiting_game_description = State()
    waiting_game_checklist = State()
