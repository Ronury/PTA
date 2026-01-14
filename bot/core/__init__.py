# --- Основные компоненты бота ---

from bot.core.bot_instance import bot, dp, router, group_router
from bot.core.database import init_db
from bot.core.states import *
from bot.utils.keyboards import qa_main_keyboard