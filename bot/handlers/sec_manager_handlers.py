import logging
from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from bot.core.database import (
    db_get_team_by_manager,
    get_sec_persona_settings,
    enable_sec_persona,
    disable_sec_persona,
    update_sec_persona_settings,
    get_sec_incidents_for_team,
    get_sec_incidents_summary_for_report
)
from bot.core.states import SecPersonaSettingsFSM
from bot.utils import send_or_edit_message, get_access_error_message
from bot.utils.keyboards import (
    sec_settings_keyboard,
    sec_risk_threshold_keyboard,
    sec_notify_mode_keyboard,
    sec_llm_mode_keyboard,
    sec_incidents_filter_keyboard,
    cancel_keyboard
)

# Создаем роутер для управления ИБ-персоной
sec_manager_router = Router()


@sec_manager_router.callback_query(F.data == "sec_open_settings")
async def sec_open_settings_callback(callback: CallbackQuery):
    """Открытие настроек ИБ-персоны для менеджера"""
    user_id = callback.from_user.id

    team = await db_get_team_by_manager(user_id)
    if not team:
        await callback.answer(get_access_error_message("настройки ИБ-персоны"))
        return

    team_id = team['id']
    team_name = team['name']

    settings = await get_sec_persona_settings(team_id)

    if not settings:
        default_settings = {
            'enabled': False,
            'risk_threshold': 'medium',
            'notify_security_role_only': True,
            'llm_enabled': True
        }

        success = await enable_sec_persona(
            team_id=team_id,
            risk_threshold='medium',
            notify_security_role_only=True,
            llm_enabled=True
        )

        if not success:
            await send_or_edit_message(
                callback,
                "❌ <b>Ошибка инициализации ИБ-персоны</b>\n\n"
                "Не удалось создать настройки по умолчанию.",
                reply_markup=cancel_keyboard()
            )
            await callback.answer()
            return

        settings = default_settings

    status_text = "✅ Включена" if settings.get('enabled') else "❌ Выключена"

    risk_texts = {
        'low': '🟢 Low (только критические)',
        'medium': '🟡 Medium (high и выше)',
        'high': '🔴 High (все уведомления)',
        'critical': '🛑 Critical (все уведомления)'
    }
    risk_text = risk_texts.get(settings.get('risk_threshold', 'medium'), '🟡 Medium')

    notify_text = "👤 Только ИБ-специалисты" if settings.get('notify_security_role_only') else "👥 PM + ИБ-специалисты"
    llm_text = "✅ Включён" if settings.get('llm_enabled') else "❌ Выключен"

    settings_text = (
        f"🔐 <b>Настройки ИБ-персоны для команды \"{team_name}\"</b>\n\n"
        f"📊 <b>Статус:</b> {status_text}\n"
        f"⚠️ <b>Порог уведомлений:</b> {risk_text}\n"
        f"👥 <b>Получатели уведомлений:</b> {notify_text}\n"
        f"🤖 <b>LLM-анализ:</b> {llm_text}\n\n"
        "Выберите настройку для изменения:"
    )

    await send_or_edit_message(
        callback,
        settings_text,
        reply_markup=sec_settings_keyboard()
    )
    await callback.answer()


@sec_manager_router.callback_query(F.data == "sec_setting_risk_threshold")
async def sec_setting_risk_threshold_callback(callback: CallbackQuery):
    """Настройка порога риска для уведомлений"""
    user_id = callback.from_user.id

    team = await db_get_team_by_manager(user_id)
    if not team:
        await callback.answer(get_access_error_message("настройки порога риска"))
        return

    explanation_text = (
        "⚠️ <b>Настройка порога уведомлений о рисках</b>\n\n"
        "Выберите минимальный уровень риска, при котором будут отправляться уведомления:\n\n"
        "🟢 <b>Low</b> - уведомления только для критических рисков\n"
        "🟡 <b>Medium</b> - уведомления для высоких и критических рисков\n"
        "🔴 <b>High</b> - уведомления для всех обнаруженных рисков\n"
        "🛑 <b>Critical</b> - уведомления для всех обнаруженных рисков\n\n"
        "<i>Текущее значение выделено</i>"
    )

    await send_or_edit_message(
        callback,
        explanation_text,
        reply_markup=sec_risk_threshold_keyboard()
    )
    await callback.answer()


@sec_manager_router.callback_query(F.data.startswith("sec_risk_"))
async def sec_set_risk_threshold_callback(callback: CallbackQuery):
    """Установка порога риска"""
    user_id = callback.from_user.id

    team = await db_get_team_by_manager(user_id)
    if not team:
        await callback.answer(get_access_error_message("установки порога риска"))
        return

    risk_level = callback.data.split("_")[-1]

    if risk_level not in ['low', 'medium', 'high', 'critical']:
        await callback.answer("❌ Некорректный уровень риска")
        return

    settings = await get_sec_persona_settings(team['id'])
    if not settings:
        await callback.answer("❌ Настройки ИБ-персоны не найдены")
        return

    success = await update_sec_persona_settings(
        team_id=team['id'],
        risk_threshold=risk_level
    )

    if success:
        risk_texts = {
            'low': '🟢 Low (только критические)',
            'medium': '🟡 Medium (high и выше)',
            'high': '🔴 High (все уведомления)',
            'critical': '🛑 Critical (все уведомления)'
        }
        risk_text = risk_texts.get(risk_level, '🟡 Medium')

        await send_or_edit_message(
            callback,
            f"✅ <b>Порог уведомлений изменён на:</b> {risk_text}\n\n"
            "Изменения вступят в силу немедленно.",
            reply_markup=sec_settings_keyboard()
        )
        logging.info(f"Менеджер {user_id} изменил порог риска на {risk_level} для команды {team['id']}")
    else:
        await send_or_edit_message(
            callback,
            "❌ <b>Не удалось изменить порог уведомлений</b>\n\n"
            "Пожалуйста, попробуйте позже.",
            reply_markup=sec_settings_keyboard()
        )

    await callback.answer()


@sec_manager_router.callback_query(F.data == "sec_setting_notify_mode")
async def sec_setting_notify_mode_callback(callback: CallbackQuery):
    """Настройка получателей уведомлений"""
    user_id = callback.from_user.id

    team = await db_get_team_by_manager(user_id)
    if not team:
        await callback.answer(get_access_error_message("настройки получателей уведомлений"))
        return

    explanation_text = (
        "👥 <b>Настройка получателей уведомлений</b>\n\n"
        "Выберите, кто будет получать детальные уведомления об ИБ-рисках:\n\n"
        "👤 <b>Только ИБ-специалисты</b> - сотрудники с ролью \"Специалист по безопасности\"\n"
        "👥 <b>PM + ИБ-специалисты</b> - менеджер команды и ИБ-специалисты\n\n"
        "<i>Текущее значение выделено</i>"
    )

    await send_or_edit_message(
        callback,
        explanation_text,
        reply_markup=sec_notify_mode_keyboard()
    )
    await callback.answer()


@sec_manager_router.callback_query(F.data.startswith("sec_notify_"))
async def sec_set_notify_mode_callback(callback: CallbackQuery):
    """Установка режима уведомлений"""
    user_id = callback.from_user.id

    team = await db_get_team_by_manager(user_id)
    if not team:
        await callback.answer(get_access_error_message("установки режима уведомлений"))
        return

    notify_mode = callback.data[len("sec_notify_"):]

    if notify_mode not in ['security_only', 'pm_and_security']:
        await callback.answer("❌ Некорректный режим уведомлений")
        return

    notify_security_role_only = (notify_mode == 'security_only')

    success = await update_sec_persona_settings(
        team_id=team['id'],
        notify_security_role_only=notify_security_role_only
    )

    if success:
        mode_text = "👤 Только ИБ-специалисты" if notify_security_role_only else "👥 PM + ИБ-специалисты"

        await send_or_edit_message(
            callback,
            f"✅ <b>Режим уведомлений изменён на:</b> {mode_text}\n\n"
            "Изменения вступят в силу немедленно.",
            reply_markup=sec_settings_keyboard()
        )
        logging.info(f"Менеджер {user_id} изменил режим уведомлений на {notify_mode} для команды {team['id']}")
    else:
        await send_or_edit_message(
            callback,
            "❌ <b>Не удалось изменить режим уведомлений</b>\n\n"
            "Пожалуйста, попробуйте позже.",
            reply_markup=sec_settings_keyboard()
        )

    await callback.answer()


@sec_manager_router.callback_query(F.data == "sec_setting_llm_mode")
async def sec_setting_llm_mode_callback(callback: CallbackQuery):
    """Настройка LLM-анализа"""
    user_id = callback.from_user.id

    team = await db_get_team_by_manager(user_id)
    if not team:
        await callback.answer(get_access_error_message("настройки LLM-анализа"))
        return

    explanation_text = (
        "🤖 <b>Настройка LLM-анализа ИБ-рисков</b>\n\n"
        "Искусственный интеллект анализирует ежедневные отчёты и обнаруживает "
        "потенциальные риски безопасности:\n\n"
        "✅ <b>LLM-анализ включён</b> - автоматический поиск рисков в отчётах\n"
        "❌ <b>LLM-анализ выключен</b> - только ручные отчёты от сотрудников\n\n"
        "<i>Текущее значение выделено</i>"
    )

    await send_or_edit_message(
        callback,
        explanation_text,
        reply_markup=sec_llm_mode_keyboard()
    )
    await callback.answer()


@sec_manager_router.callback_query(F.data.startswith("sec_llm_"))
async def sec_set_llm_mode_callback(callback: CallbackQuery):
    """Включение/выключение LLM-анализа"""
    user_id = callback.from_user.id

    team = await db_get_team_by_manager(user_id)
    if not team:
        await callback.answer(get_access_error_message("управления LLM-анализом"))
        return

    action = callback.data.split("_")[-1]

    if action not in ['enable', 'disable']:
        await callback.answer("❌ Некорректное действие")
        return

    llm_enabled = (action == 'enable')

    success = await update_sec_persona_settings(
        team_id=team['id'],
        llm_enabled=llm_enabled
    )

    if success:
        status_text = "✅ включён" if llm_enabled else "❌ выключен"

        await send_or_edit_message(
            callback,
            f"✅ <b>LLM-анализ ИБ-рисков {status_text}</b>\n\n"
            "Изменения вступят в силу немедленно.",
            reply_markup=sec_settings_keyboard()
        )
        logging.info(
            f"Менеджер {user_id} {'включил' if llm_enabled else 'выключил'} LLM-анализ для команды {team['id']}")
    else:
        await send_or_edit_message(
            callback,
            "❌ <b>Не удалось изменить режим LLM-анализа</b>\n\n"
            "Пожалуйста, попробуйте позже.",
            reply_markup=sec_settings_keyboard()
        )

    await callback.answer()


@sec_manager_router.callback_query(F.data == "sec_disable_persona")
async def sec_disable_persona_callback(callback: CallbackQuery):
    """Отключение ИБ-персоны"""
    user_id = callback.from_user.id

    team = await db_get_team_by_manager(user_id)
    if not team:
        await callback.answer(get_access_error_message("отключения ИБ-персоны"))
        return

    team_id = team['id']
    team_name = team['name']

    success = await disable_sec_persona(team_id)

    if success:
        await send_or_edit_message(
            callback,
            f"❌ <b>ИБ-персона отключена для команды \"{team_name}\"</b>\n\n"
            "Анализ безопасности временно не выполняется.\n"
            "Вы можете включить её снова в любой момент.",
            reply_markup=sec_settings_keyboard()
        )
        logging.info(f"Менеджер {user_id} отключил ИБ-персону для команды {team_id}")
    else:
        await send_or_edit_message(
            callback,
            "❌ <b>Не удалось отключить ИБ-персону</b>\n\n"
            "Пожалуйста, попробуйте позже.",
            reply_markup=sec_settings_keyboard()
        )

    await callback.answer()


@sec_manager_router.callback_query(F.data == "sec_enable_persona")
async def sec_enable_persona_callback(callback: CallbackQuery):
    """Включение ИБ-персоны"""
    user_id = callback.from_user.id

    team = await db_get_team_by_manager(user_id)
    if not team:
        await callback.answer(get_access_error_message("включения ИБ-персоны"))
        return

    team_id = team['id']
    team_name = team['name']

    success = await enable_sec_persona(
        team_id=team_id,
        risk_threshold='medium',
        notify_security_role_only=True,
        llm_enabled=True
    )

    if success:
        await send_or_edit_message(
            callback,
            f"✅ <b>ИБ-персона включена для команды \"{team_name}\"</b>\n\n"
            "Теперь отчёты будут анализироваться на ИБ-риски.\n"
            "Вы можете настроить параметры анализа.",
            reply_markup=sec_settings_keyboard()
        )
        logging.info(f"Менеджер {user_id} включил ИБ-персону для команды {team_id}")
    else:
        await send_or_edit_message(
            callback,
            "❌ <b>Не удалось включить ИБ-персону</b>\n\n"
            "Пожалуйста, попробуйте позже.",
            reply_markup=sec_settings_keyboard()
        )

    await callback.answer()


@sec_manager_router.callback_query(F.data == "sec_view_security_reports")
async def sec_view_security_reports_callback(callback: CallbackQuery):
    """Просмотр ИБ-отчётов для PM"""
    user_id = callback.from_user.id

    team = await db_get_team_by_manager(user_id)
    if not team:
        await callback.answer(get_access_error_message("просмотра ИБ-отчётов"))
        return

    team_id = team['id']
    team_name = team['name']

    await send_or_edit_message(
        callback,
        f"📋 <b>ИБ-отчёты команды \"{team_name}\"</b>\n\n"
        "Выберите фильтр для просмотра отчётов:",
        reply_markup=sec_incidents_filter_keyboard()
    )
    await callback.answer()


@sec_manager_router.callback_query(F.data == "sec_generate_security_report")
async def sec_generate_security_report_callback(callback: CallbackQuery):
    """Генерация сводного ИБ-отчёта"""
    user_id = callback.from_user.id

    team = await db_get_team_by_manager(user_id)
    if not team:
        await callback.answer(get_access_error_message("генерации ИБ-отчёта"))
        return

    team_id = team['id']
    team_name = team['name']

    from datetime import datetime
    from bot.utils.utils import get_current_time

    # Получаем текущую дату для отчёта
    report_date = get_current_time().strftime('%Y-%m-%d')

    # Получаем сводную статистику
    summary = await get_sec_incidents_summary_for_report(team_id, report_date)

    if not summary:
        await send_or_edit_message(
            callback,
            f"❌ <b>Невозможно сформировать ИБ-отчёт</b>\n\n"
            f"Нет данных для команды \"{team_name}\".",
            reply_markup=sec_settings_keyboard()
        )
        await callback.answer()
        return

    # Формируем текст отчёта
    report_text = (
        f"🔐 <b>ИБ-отчёт команды \"{team_name}\"</b>\n"
        f"📅 Дата: {report_date}\n\n"
        f"📊 <b>Статистика инцидентов:</b>\n"
        f"🟢 Low: {summary['total_by_risk']['low']}\n"
        f"🟡 Medium: {summary['total_by_risk']['medium']}\n"
        f"🔴 High: {summary['total_by_risk']['high']}\n"
        f"🛑 Critical: {summary['total_by_risk']['critical']}\n\n"
        f"📈 <b>Статусы:</b>\n"
        f"🟡 Открыто: {sum(summary['open'].values())}\n"
        f"🔄 В работе: {sum(summary['in_progress'].values())}\n"
        f"✅ Решено: {sum(summary['resolved'].values())}\n"
        f"🚫 Ложные: {sum(summary['false_positive'].values())}\n\n"
    )

    # Добавляем информацию о разрешении инцидентов
    if summary['resolution_stats']['resolved_count'] > 0:
        avg_days = round(summary['resolution_stats']['avg_resolution_days'], 1)
        report_text += (
            f"⏱ <b>Среднее время разрешения:</b> {avg_days} дней\n\n"
        )

    # Добавляем последние открытые инциденты
    if summary['recent_open_incidents']:
        report_text += "📋 <b>Последние открытые инциденты:</b>\n"
        for incident in summary['recent_open_incidents'][:3]:
            risk_icons = {'low': '🟢', 'medium': '🟡', 'high': '🔴', 'critical': '🛑'}
            risk_icon = risk_icons.get(incident.get('risk_level', 'medium'), '⚪')

            report_text += (
                f"• {risk_icon} <b>{incident['title']}</b>\n"
                f"  👤 {incident['employee_name']}\n"
                f"  📅 {incident['created_date']}\n\n"
            )

    await send_or_edit_message(
        callback,
        report_text,
        reply_markup=sec_settings_keyboard()
    )
    await callback.answer()


@sec_manager_router.callback_query(F.data == "sec_back_to_incidents_menu")
async def sec_back_to_incidents_menu_callback(callback: CallbackQuery):
    """Возврат в главное меню ИБ-персоны"""
    from bot.handlers.sec_persona_handlers import open_sec_persona_menu_callback
    await open_sec_persona_menu_callback(callback)