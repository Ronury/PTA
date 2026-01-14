import logging
from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from aiogram.filters import Command

from bot.core.database import (
    db_get_team_by_manager,
    get_sec_persona_settings,
    get_sec_incidents_for_team,
    get_sec_incidents_for_employee,
    get_open_critical_incidents_for_team,
    update_sec_incident_status,
    add_sec_incident_comment,
    create_sec_incident,
    db_get_employee,
    db_get_membership,
    db_get_team_by_id,
    get_sec_incident_by_id,
    get_sec_incident_actions
)
from bot.core.states import SecPersonaMenu, SecIncidentFollowup
from bot.utils import (
    send_or_edit_message,
    get_access_error_message
)
from bot.utils.keyboards import (
    sec_persona_main_keyboard,
    sec_incidents_filter_keyboard,
    sec_incident_actions_keyboard,
    sec_persona_employee_keyboard,
    sec_daily_security_answer_keyboard,
    cancel_keyboard
)
from bot.utils.text_constants import (
    get_no_data_message,
    get_processing_message,
    get_data_updated_message
)

# Создаем роутер для ИБ-персоны
sec_persona_router = Router()


@sec_persona_router.callback_query(F.data == "open_sec_persona_menu")
async def open_sec_persona_menu_callback(callback: CallbackQuery):
    """Открытие главного меню ИБ-персоны"""
    user_id = callback.from_user.id

    # Проверяем, является ли пользователь менеджером
    team = await db_get_team_by_manager(user_id)
    is_manager = bool(team)

    # Проверяем, является ли пользователь ИБ-специалистом
    employee = await db_get_employee(user_id)
    is_security_specialist = False

    if employee and employee.get('team_id'):
        membership = await db_get_membership(user_id, employee['team_id'])
        if membership and membership.get('role') == 'Специалист по безопасности':
            is_security_specialist = True
            # Получаем команду для ИБ-специалиста
            team = await db_get_team_by_id(employee['team_id'])

    if not team and not is_security_specialist:
        await callback.answer(get_access_error_message("доступа к ИБ-персоне"))
        return

    team_id = team['id'] if team else employee['team_id']

    # Проверяем настройки ИБ-персоны для команды
    settings = await get_sec_persona_settings(team_id)
    if not settings or not settings.get('enabled'):
        await send_or_edit_message(
            callback,
            "❌ ИБ-персона не включена для вашей команды.\n\n"
            "Обратитесь к менеджеру команды для активации ИБ-персоны.",
            reply_markup=cancel_keyboard()
        )
        await callback.answer()
        return

    welcome_text = (
        "🔐 <b>Цифровая персона инфобезопасника</b>\n\n"
        "Анализирую ежедневные отчёты на предмет потенциальных рисков безопасности:\n"
        "• Работа с ПДн и персональными данными\n"
        "• Доступы к продакшен-конфигурациям\n"
        "• Безопасность логирования и хранения данных\n"
        "• Интеграции с внешними сервисами\n\n"
        "Выберите действие:"
    )

    await send_or_edit_message(
        callback,
        welcome_text,
        reply_markup=sec_persona_main_keyboard(is_manager or is_security_specialist)
    )
    await callback.answer()


@sec_persona_router.callback_query(F.data == "sec_view_open_incidents")
async def sec_view_open_incidents_callback(callback: CallbackQuery):
    """Просмотр открытых ИБ-инцидентов"""
    user_id = callback.from_user.id

    # Определяем команду пользователя
    team = await db_get_team_by_manager(user_id)
    if not team:
        employee = await db_get_employee(user_id)
        if not employee or not employee.get('team_id'):
            await callback.answer("❌ Не удалось определить команду")
            return
        team_id = employee['team_id']
    else:
        team_id = team['id']

    logging.info(f"Пользователь {user_id} запросил открытые ИБ-инциденты команды {team_id}")

    # Получаем открытые инциденты для команды
    incidents = await get_sec_incidents_for_team(team_id, status='open')

    if not incidents:
        await send_or_edit_message(
            callback,
            "✅ <b>Открытых ИБ-инцидентов не найдено</b>\n\n"
            "Отличная работа! Рисков безопасности не обнаружено.",
            reply_markup=sec_incidents_filter_keyboard()
        )
        await callback.answer()
        return

    # Форматируем список инцидентов
    incidents_text = f"📋 <b>Открытые ИБ-инциденты ({len(incidents)})</b>\n\n"

    for i, incident in enumerate(incidents[:10], 1):  # Ограничиваем 10 инцидентами
        risk_icons = {
            'low': '🟢',
            'medium': '🟡',
            'high': '🔴',
            'critical': '🛑'
        }
        risk_icon = risk_icons.get(incident.get('risk_level', 'medium'), '⚪')

        employee = await db_get_employee(incident['employee_tg_id'])
        employee_name = employee.get('full_name',
                                     f"Сотрудник {incident['employee_tg_id']}") if employee else f"Сотрудник {incident['employee_tg_id']}"

        incidents_text += (
            f"{i}. {risk_icon} <b>{incident.get('title', 'Без названия')}</b>\n"
            f"   👤 {employee_name}\n"
            f"   📅 {incident.get('created_at', '')[:10]}\n"
            f"   <i>{incident.get('description', '')[:100]}{'...' if len(incident.get('description', '')) > 100 else ''}</i>\n\n"
        )

    if len(incidents) > 10:
        incidents_text += f"\n<i>... и ещё {len(incidents) - 10} инцидентов</i>"

    await send_or_edit_message(
        callback,
        incidents_text,
        reply_markup=sec_incidents_filter_keyboard()
    )
    await callback.answer()


@sec_persona_router.callback_query(F.data.startswith("sec_incident_"))
async def sec_incident_detail_callback(callback: CallbackQuery):
    """Просмотр деталей конкретного инцидента"""
    try:
        # Извлекаем ID инцидента из callback data
        incident_id = int(callback.data.split("_")[-1])
    except (ValueError, IndexError):
        await callback.answer("❌ Некорректный ID инцидента")
        return

    user_id = callback.from_user.id

    # Получаем инцидент по ID
    incident = await get_sec_incident_by_id(incident_id)

    if not incident:
        await send_or_edit_message(
            callback,
            "❌ ИБ-инцидент не найден",
            reply_markup=sec_incidents_filter_keyboard()
        )
        await callback.answer()
        return

    # Проверяем доступ к инциденту
    team = await db_get_team_by_manager(user_id)
    if not team or team['id'] != incident['team_id']:
        employee = await db_get_employee(user_id)
        if not employee or employee.get('team_id') != incident['team_id']:
            await callback.answer(get_access_error_message("просмотра этого инцидента"))
            return

    # Получаем информацию о сотруднике
    employee = await db_get_employee(incident['employee_tg_id'])
    employee_name = employee.get('full_name',
                                 f"Сотрудник {incident['employee_tg_id']}") if employee else f"Сотрудник {incident['employee_tg_id']}"

    # Форматируем уровень риска
    risk_icons = {
        'low': '🟢 Низкий',
        'medium': '🟡 Средний',
        'high': '🔴 Высокий',
        'critical': '🛑 Критичный'
    }
    risk_text = risk_icons.get(incident.get('risk_level', 'medium'), '⚪ Неизвестно')

    # Форматируем статус
    status_texts = {
        'open': '🟡 Открыт',
        'in_progress': '🔄 В работе',
        'resolved': '✅ Решён',
        'false_positive': '🚫 Ложное срабатывание'
    }
    status_text = status_texts.get(incident.get('status', 'open'), '🟡 Открыт')

    # Формируем текст с деталями инцидента
    incident_text = (
        f"🔐 <b>ИБ-инцидент #{incident_id}</b>\n\n"
        f"📌 <b>Название:</b> {incident.get('title', 'Без названия')}\n"
        f"👤 <b>Сотрудник:</b> {employee_name}\n"
        f"⚠️ <b>Уровень риска:</b> {risk_text}\n"
        f"📊 <b>Статус:</b> {status_text}\n"
        f"📅 <b>Создан:</b> {incident.get('created_at', '')}\n\n"
        f"📝 <b>Описание:</b>\n{incident.get('description', 'Нет описания')}\n\n"
        f"💡 <b>Рекомендуемые действия:</b>\n{incident.get('recommended_action', 'Не указаны')}\n"
    )

    # Получаем историю действий по инциденту
    actions = await get_sec_incident_actions(incident_id)

    if actions:
        incident_text += f"\n📋 <b>История ({len(actions)}):</b>\n"
        for action in actions[:5]:  # Ограничиваем 5 последними действиями
            actor = await db_get_employee(action['actor_tg_id'])
            actor_name = actor.get('full_name', f"Сотрудник {action['actor_tg_id']}") if actor else f"Система"

            if action['action_type'] == 'comment':
                incident_text += f"   💬 {actor_name}: {action['comment_text'][:100]}{'...' if len(action['comment_text']) > 100 else ''}\n"
            elif action['action_type'] == 'status_change':
                incident_text += f"   🔄 {actor_name} изменил статус\n"

    await send_or_edit_message(
        callback,
        incident_text,
        reply_markup=sec_incident_actions_keyboard(incident_id, incident['status'])
    )
    await callback.answer()


@sec_persona_router.callback_query(F.data.startswith("sec_incident_comment_"))
async def sec_incident_comment_start_callback(callback: CallbackQuery, state: FSMContext):
    """Начало добавления комментария к инциденту"""
    try:
        incident_id = int(callback.data.split("_")[-1])
    except (ValueError, IndexError):
        await callback.answer("❌ Некорректный ID инцидента")
        return

    # Сохраняем ID инцидента в состоянии
    await state.update_data(incident_id=incident_id)

    await send_or_edit_message(
        callback,
        "💬 <b>Добавление комментария к ИБ-инциденту</b>\n\n"
        "Введите текст комментария. Он будет добавлен к истории инцидента "
        "и будет виден всем участникам команды с доступом к ИБ-персоне.\n\n"
        "<i>Вы можете отменить операцию, нажав кнопку \"Отмена\"</i>",
        reply_markup=cancel_keyboard()
    )

    await state.set_state(SecIncidentFollowup.waiting_for_incident_comment)
    await callback.answer()


@sec_persona_router.message(SecIncidentFollowup.waiting_for_incident_comment)
async def sec_incident_comment_save_handler(message: Message, state: FSMContext):
    """Сохранение комментария к инциденту"""
    user_id = message.from_user.id
    comment_text = message.text.strip()

    if not comment_text or len(comment_text) < 2:
        await message.answer(
            "❌ Комментарий слишком короткий. Введите текст комментария:",
            reply_markup=cancel_keyboard()
        )
        return

    state_data = await state.get_data()
    incident_id = state_data.get('incident_id')

    if not incident_id:
        await message.answer(
            "❌ Ошибка: не найден инцидент",
            reply_markup=cancel_keyboard()
        )
        await state.clear()
        return

    # Добавляем комментарий к инциденту
    success = await add_sec_incident_comment(incident_id, user_id, comment_text)

    if success:
        await message.answer(
            "✅ <b>Комментарий успешно добавлен</b>\n\n"
            f"<i>Текст комментария:</i> {comment_text}",
            reply_markup=cancel_keyboard()
        )

        # Уведомляем менеджера команды о новом комментарии
        incident = await get_sec_incident_by_id(incident_id)

        if incident:
            team = await db_get_team_by_id(incident['team_id'])
            if team:
                from bot.utils.utils import send_message_with_retry
                manager_text = (
                    f"💬 <b>Новый комментарий к ИБ-инциденту #{incident_id}</b>\n\n"
                    f"<b>Инженер:</b> {message.from_user.full_name}\n"
                    f"<b>Комментарий:</b> {comment_text[:200]}{'...' if len(comment_text) > 200 else ''}"
                )
                await send_message_with_retry(
                    team['manager_tg_id'],
                    manager_text
                )
    else:
        await message.answer(
            "❌ <b>Не удалось добавить комментарий</b>\n\n"
            "Пожалуйста, попробуйте позже.",
            reply_markup=cancel_keyboard()
        )

    await state.clear()


@sec_persona_router.callback_query(F.data.startswith("sec_incident_resolved_"))
async def sec_incident_resolved_callback(callback: CallbackQuery):
    """Отметка инцидента как решённого"""
    try:
        incident_id = int(callback.data.split("_")[-1])
    except (ValueError, IndexError):
        await callback.answer("❌ Некорректный ID инцидента")
        return

    user_id = callback.from_user.id

    success = await update_sec_incident_status(
        incident_id=incident_id,
        new_status='resolved',
        actor_tg_id=user_id,
        comment_text="Инцидент отмечен как решённый"
    )

    if success:
        await callback.answer("✅ Инцидент отмечен как решённый")
        # Обновляем список инцидентов
        await sec_view_open_incidents_callback(callback)
    else:
        await callback.answer("❌ Не удалось обновить статус инцидента")


@sec_persona_router.callback_query(F.data.startswith("sec_incident_in_progress_"))
async def sec_incident_in_progress_callback(callback: CallbackQuery):
    """Изменение статуса инцидента на 'в работе'"""
    try:
        incident_id = int(callback.data.split("_")[-1])
    except (ValueError, IndexError):
        await callback.answer("❌ Некорректный ID инцидента")
        return

    user_id = callback.from_user.id

    success = await update_sec_incident_status(
        incident_id=incident_id,
        new_status='in_progress',
        actor_tg_id=user_id,
        comment_text="Инцидент взят в работу"
    )

    if success:
        await callback.answer("🔄 Инцидент помечен как 'в работе'")
        # Показываем обновлённые детали инцидента
        await sec_incident_detail_callback(callback)
    else:
        await callback.answer("❌ Не удалось обновить статус инцидента")


@sec_persona_router.callback_query(F.data.startswith("sec_incident_false_positive_"))
async def sec_incident_false_positive_callback(callback: CallbackQuery):
    """Отметка инцидента как ложного срабатывания"""
    try:
        incident_id = int(callback.data.split("_")[-1])
    except (ValueError, IndexError):
        await callback.answer("❌ Некорректный ID инцидента")
        return

    user_id = callback.from_user.id

    success = await update_sec_incident_status(
        incident_id=incident_id,
        new_status='false_positive',
        actor_tg_id=user_id,
        comment_text="Инцидент отмечен как ложное срабатывание"
    )

    if success:
        await callback.answer("🚫 Инцидент отмечен как ложное срабатывание")
        # Обновляем список инцидентов
        await sec_view_open_incidents_callback(callback)
    else:
        await callback.answer("❌ Не удалось обновить статус инцидента")


@sec_persona_router.callback_query(F.data == "sec_my_incidents")
async def sec_my_incidents_callback(callback: CallbackQuery):
    """Просмотр ИБ-инцидентов сотрудника"""
    user_id = callback.from_user.id

    employee = await db_get_employee(user_id)
    if not employee or not employee.get('team_id'):
        await callback.answer("❌ Не удалось определить вашу команду")
        return

    team_id = employee['team_id']

    logging.info(f"Сотрудник {user_id} запросил свои ИБ-инциденты в команде {team_id}")

    incidents = await get_sec_incidents_for_employee(team_id, user_id)

    if not incidents:
        await send_or_edit_message(
            callback,
            "✅ <b>У вас нет активных ИБ-инцидентов</b>\n\n"
            "Отличная работа! Рисков безопасности не обнаружено.",
            reply_markup=sec_persona_employee_keyboard(1)
        )
        await callback.answer()
        return

    # Группируем инциденты по статусам
    open_incidents = [i for i in incidents if i.get('status') == 'open']
    in_progress_incidents = [i for i in incidents if i.get('status') == 'in_progress']
    resolved_incidents = [i for i in incidents if i.get('status') == 'resolved']

    incidents_text = (
        f"🔐 <b>Ваши ИБ-инциденты</b>\n\n"
        f"🟡 <b>Открытые:</b> {len(open_incidents)}\n"
        f"🔄 <b>В работе:</b> {len(in_progress_incidents)}\n"
        f"✅ <b>Решённые:</b> {len(resolved_incidents)}\n\n"
    )

    if open_incidents:
        incidents_text += "<b>Требуют внимания:</b>\n"
        for i, incident in enumerate(open_incidents[:3], 1):
            risk_icons = {'low': '🟢', 'medium': '🟡', 'high': '🔴', 'critical': '🛑'}
            risk_icon = risk_icons.get(incident.get('risk_level', 'medium'), '⚪')

            incidents_text += (
                f"{i}. {risk_icon} <b>{incident.get('title', 'Без названия')}</b>\n"
                f"   <i>{incident.get('description', '')[:80]}{'...' if len(incident.get('description', '')) > 80 else ''}</i>\n\n"
            )

    await send_or_edit_message(
        callback,
        incidents_text,
        reply_markup=sec_persona_employee_keyboard(1)
    )
    await callback.answer()


@sec_persona_router.callback_query(F.data == "sec_manual_incident")
async def sec_manual_incident_start_callback(callback: CallbackQuery, state: FSMContext):
    """Начало ручного создания ИБ-инцидента"""
    user_id = callback.from_user.id

    employee = await db_get_employee(user_id)
    if not employee or not employee.get('team_id'):
        await callback.answer("❌ Не удалось определить вашу команду")
        return

    team_id = employee['team_id']

    # Сохраняем данные в состоянии
    await state.update_data(
        team_id=team_id,
        employee_tg_id=user_id
    )

    await send_or_edit_message(
        callback,
        "📝 <b>Сообщение об ИБ-событии</b>\n\n"
        "Опишите потенциальный риск безопасности, который вы обнаружили:\n\n"
        "<i>Примеры:</i>\n"
        "• \"Обнаружил логирование токенов в открытом виде\"\n"
        "• \"В коде есть хардкод паролей к БД\"\n"
        "• \"Нет валидации входных данных в API эндпоинте\"\n\n"
        "<b>Введите описание:</b>",
        reply_markup=cancel_keyboard()
    )

    await state.set_state(SecIncidentFollowup.waiting_for_security_answer)
    await callback.answer()


@sec_persona_router.callback_query(F.data == "sec_back_to_incidents_list")
async def sec_back_to_incidents_list_callback(callback: CallbackQuery):
    """Возврат к списку инцидентов"""
    await sec_view_open_incidents_callback(callback)


@sec_persona_router.callback_query(F.data.startswith("sec_filter_"))
async def sec_filter_incidents_callback(callback: CallbackQuery):
    """Фильтрация инцидентов по уровню риска"""
    filter_type = callback.data.split("_")[-1]

    user_id = callback.from_user.id

    # Определяем команду пользователя
    team = await db_get_team_by_manager(user_id)
    if not team:
        employee = await db_get_employee(user_id)
        if not employee or not employee.get('team_id'):
            await callback.answer("❌ Не удалось определить команду")
            return
        team_id = employee['team_id']
    else:
        team_id = team['id']

    # Маппинг фильтров на уровни риска
    risk_mapping = {
        'low': 'low',
        'medium': 'medium',
        'high': 'high',
        'critical': 'critical'
    }

    min_risk = risk_mapping.get(filter_type)

    if not min_risk:
        # Если фильтр не распознан, показываем все инциденты
        await sec_view_open_incidents_callback(callback)
        return

    # Получаем инциденты с фильтрацией по уровню риска
    incidents = await get_sec_incidents_for_team(team_id, min_risk=min_risk)

    if not incidents:
        filter_names = {
            'low': 'низкого',
            'medium': 'среднего',
            'high': 'высокого',
            'critical': 'критичного'
        }
        filter_name = filter_names.get(min_risk, '')

        await send_or_edit_message(
            callback,
            f"✅ <b>ИБ-инцидентов {filter_name} уровня не найдено</b>",
            reply_markup=sec_incidents_filter_keyboard()
        )
        await callback.answer()
        return

    # Форматируем отфильтрованный список
    incidents_text = f"📋 <b>ИБ-инциденты уровня '{min_risk}' ({len(incidents)})</b>\n\n"

    for i, incident in enumerate(incidents[:10], 1):
        risk_icons = {'low': '🟢', 'medium': '🟡', 'high': '🔴', 'critical': '🛑'}
        risk_icon = risk_icons.get(incident.get('risk_level', 'medium'), '⚪')

        employee = await db_get_employee(incident['employee_tg_id'])
        employee_name = employee.get('full_name',
                                     f"Сотрудник {incident['employee_tg_id']}") if employee else f"Сотрудник {incident['employee_tg_id']}"

        incidents_text += (
            f"{i}. {risk_icon} <b>{incident.get('title', 'Без названия')}</b>\n"
            f"   👤 {employee_name} | 📅 {incident.get('created_at', '')[:10]}\n"
            f"   <i>{incident.get('description', '')[:80]}{'...' if len(incident.get('description', '')) > 80 else ''}</i>\n\n"
        )

    await send_or_edit_message(
        callback,
        incidents_text,
        reply_markup=sec_incidents_filter_keyboard()
    )
    await callback.answer()


@sec_persona_router.callback_query(F.data == "sec_view_closed_incidents")
async def sec_view_closed_incidents_callback(callback: CallbackQuery):
    """Просмотр закрытых и ложноположительных инцидентов"""
    user_id = callback.from_user.id

    # Определяем команду пользователя
    team = await db_get_team_by_manager(user_id)
    if not team:
        employee = await db_get_employee(user_id)
        if not employee or not employee.get('team_id'):
            await callback.answer("❌ Не удалось определить команду")
            return
        team_id = employee['team_id']
    else:
        team_id = team['id']

    # Получаем закрытые инциденты
    resolved_incidents = await get_sec_incidents_for_team(team_id, status='resolved')
    false_positive_incidents = await get_sec_incidents_for_team(team_id, status='false_positive')

    all_incidents = resolved_incidents + false_positive_incidents

    if not all_incidents:
        await send_or_edit_message(
            callback,
            "✅ <b>Закрытых ИБ-инцидентов не найдено</b>\n\n"
            "Все активные инциденты ещё в работе.",
            reply_markup=sec_incidents_filter_keyboard()
        )
        await callback.answer()
        return

    incidents_text = (
        f"📋 <b>Закрытые ИБ-инциденты ({len(resolved_incidents) + len(false_positive_incidents)})</b>\n\n"
        f"✅ <b>Решённые:</b> {len(resolved_incidents)}\n"
        f"🚫 <b>Ложные срабатывания:</b> {len(false_positive_incidents)}\n\n"
    )

    for i, incident in enumerate(all_incidents[:10], 1):
        status_icon = "✅" if incident['status'] == 'resolved' else "🚫"
        risk_icons = {'low': '🟢', 'medium': '🟡', 'high': '🔴', 'critical': '🛑'}
        risk_icon = risk_icons.get(incident.get('risk_level', 'medium'), '⚪')

        employee = await db_get_employee(incident['employee_tg_id'])
        employee_name = employee.get('full_name',
                                     f"Сотрудник {incident['employee_tg_id']}") if employee else f"Сотрудник {incident['employee_tg_id']}"

        incidents_text += (
            f"{i}. {status_icon} {risk_icon} <b>{incident.get('title', 'Без названия')}</b>\n"
            f"   👤 {employee_name}\n"
            f"   📅 {incident.get('created_at', '')[:10]}\n\n"
        )

    if len(all_incidents) > 10:
        incidents_text += f"\n<i>... и ещё {len(all_incidents) - 10} инцидентов</i>"

    await send_or_edit_message(
        callback,
        incidents_text,
        reply_markup=sec_incidents_filter_keyboard()
    )
    await callback.answer()

@sec_persona_router.callback_query(F.data == "sec_enable_persona")
async def sec_enable_persona(callback: CallbackQuery):
    """Включение ИБ-персоны для команды (только менеджер)"""
    user_id = callback.from_user.id

    # Проверяем, является ли пользователь менеджером
    team = await db_get_team_by_manager(user_id)
    if not team:
        await callback.answer("❌ Только менеджер команды может включить ИБ-персону", show_alert=True)
        return

    team_id = team['id']

    # Включаем ИБ-персону в настройках команды
    from bot.core.database import enable_sec_persona  # предполагаем, что функция есть в db
    success = await enable_sec_persona(team_id)

    if success:
        await send_or_edit_message(
            callback,
            "✅ ИБ-персона успешно включена для вашей команды.\n\n"
            "Теперь сотрудники могут использовать цифровую персону для анализа инцидентов.",
            reply_markup=sec_persona_main_keyboard(is_manager=True)
        )
        await callback.answer("✅ ИБ-персона включена")
    else:
        await callback.answer("❌ Не удалось включить ИБ-персону. Попробуйте позже", show_alert=True)