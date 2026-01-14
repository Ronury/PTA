import logging

from aiogram.filters import Command
from aiogram.types import Message

from bot.config import ADMINS_TG_IDS
from bot.core import router
from bot.core.database import db_add_curator
from bot.utils.utils import send_or_edit_message


@router.message(Command("add_curator"))
async def add_curator_command(message: Message):
    """
    Команда /add_curator <tg_id>: доступна только администраторам.
    """
    user_id = message.from_user.id
    if user_id not in ADMINS_TG_IDS:
        return

    # Извлекаем аргумент tg_id
    parts = (message.text or "").strip().split()
    if len(parts) < 2:
        await send_or_edit_message(message, "ℹ️ Использование: /add_curator tg_id")
        return
    try:
        target_tg_id = int(parts[1])
    except ValueError:
        await send_or_edit_message(message, "❌ tg_id должен быть числом. Пример: /add_curator 123456789")
        return

    try:
        await db_add_curator(target_tg_id)
        await send_or_edit_message(message, f"✅ Пользователь {target_tg_id} добавлен в кураторы (или уже был).")
    except Exception as e:
        logging.error(f"Ошибка добавления куратора {target_tg_id}: {e}")
        await send_or_edit_message(message, "❌ Ошибка при добавлении куратора. Попробуйте позже.")