import asyncio
import logging
import pytz
import json
from datetime import datetime
from aiogram import F
from aiogram.fsm.context import FSMContext
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton

from bot.config import TIME_CONSTANTS, MORNING_DB_VALUE, EVENING_DB_VALUE, REPORT_SEND_TIME
from bot.core import router, DailyPoll
from bot.core.database import (
    db_get_employees_for_daily,
    db_get_employee,
    db_add_report,
    db_update_report_llm_answer,
    db_get_team_by_id,
    db_get_team_questions,
    get_open_reports_for_daily,
    update_report_status,
    get_qa_reports_by_qa  # Импортируем для получения информации о QA
)
from bot.utils.llm_utils import llm_processor
from bot.utils import (
    is_on_vacation,
    confirm_daily_keyboard,
    send_or_edit_message,
    menu_inline_keyboard,
    validate_text_or_voice_message,
    get_error_message_for_expected_text_or_voice,
    send_message_with_retry,
    extract_text_from_message,
    voice_confirmation_keyboard
)
from bot.utils.utils import (
    is_gitverse_board_link,
    build_gitverse_personal_board_link,
    get_current_time
)
from apscheduler.triggers.cron import CronTrigger
from bot.core.database import db_get_membership

from bot.core.states import DailyPollQA


async def _check_and_send_qa_questions(message: Message, state: FSMContext):
    """Вызывается после последнего обычного вопроса дейли"""
    user_data = await state.get_data()
    user_id = user_data.get("user_id") or message.from_user.id
    team_id = user_data.get("team_id")

    if not team_id:
        await _complete_poll(message, state)
        return

    # Функция #1: Проверка наличия QA отчётов
    open_reports = await get_open_reports_for_daily(user_id, team_id)

    if not open_reports:
        await _complete_poll(message, state)
        return

    # Сохраняем список отчётов в состояние
    await state.update_data(
        qa_reports=[dict(r) for r in open_reports],
        current_qa_index=0
    )
    await _send_next_qa_question(message, state)


async def _send_next_qa_question(message: Message | CallbackQuery, state: FSMContext):
    """Отправляет следующий QA-вопрос или завершает опрос"""
    user_data = await state.get_data()
    reports = user_data.get("qa_reports", [])
    idx = user_data.get("current_qa_index", 0)

    if idx >= len(reports):
        # Все QA-отчёты обработаны → завершаем дейли
        await _complete_poll(message if isinstance(message, Message) else message.message, state)
        return

    report = reports[idx]
    reporter_id = report["reporter_tg_id"]

    # Получаем информацию о QA, который отправил отчёт
    reporter = await db_get_employee(reporter_id)
    reporter_name = reporter["full_name"] if reporter else f"QA {reporter_id}"

    # Формируем текст отчёта
    qa_text = (
        f"🐛 <b>Вопрос от QA ({reporter_name})</b>\n\n"
        f"📋 <b>Отчёт #{report['id']}</b>\n"
        f"📝 <b>Описание ошибки:</b>\n{report['report_text']}\n\n"
    )

    # Добавляем ссылку на коммит, если есть
    if report.get('commit_link'):
        qa_text += f"🔗 <b>Ссылка:</b> {report['commit_link']}\n\n"

    qa_text += f"📅 <i>Создано: {report['created_at'].strftime('%d.%m.%Y в %H:%M')}</i>\n\n"

    # Функция #2: Вопрос от системы
    qa_text += (
        f"<b>❓ Ты уже исправил эту ошибку?</b>\n\n"
        f"<i>Ответь текстом или голосовым сообщением:</i>\n"
        f"• Если исправил — напиши 'исправил', 'да', 'готово' или подробнее\n"
        f"• Если ещё нет — напиши 'нет', 'ещё не', 'в работе' или 'завтра'"
    )

    await state.update_data(current_qa_report_id=report["id"])
    await send_or_edit_message(message, qa_text)
    await state.set_state(DailyPollQA.qa_answer)


@router.message(DailyPollQA.qa_answer)
async def process_qa_answer(message: Message, state: FSMContext):
    """Обрабатывает ответ разработчика на открытый QA-отчёт"""
    if not validate_text_or_voice_message(message):
        await send_or_edit_message(message, "Пожалуйста, ответьте текстом или голосовым сообщением.")
        return

    answer_text = message.text or await extract_text_from_message(message)
    answer_lower = answer_text.lower().strip()

    user_data = await state.get_data()
    report_id = user_data.get("current_qa_report_id")

    # Функция #3: Определение статуса по ответу
    if any(word in answer_lower for word in [
        "исправил", "да", "готово", "починил", "фикс", "fixed", "done",
        "ок", "сделал", "исправлено", "закрыто", "решил", "устранил"
    ]):
        new_status = "исправлен"
        logging.info(f"QA-отчёт {report_id} → статус: исправлен")

    elif any(word in answer_lower for word in [
        "нет", "ещё не", "в работе", "не успел", "не готово", "позже",
        "скоро", "завтра", "потом", "пока нет", "не исправил", "pending"
    ]):
        new_status = "ожидает проверки"
        logging.info(f"QA-отчёт {report_id} → статус: ожидает проверки")
    else:
        # Если ответ неоднозначный, оставляем как "открыт" и сохраняем ответ
        new_status = "открыт"
        logging.info(f"QA-отчёт {report_id} → статус: открыт (неоднозначный ответ)")

    # Сохраняем статус и ответ в БД
    await update_report_status(report_id, new_status, answer_text)
    logging.info(f"QA-отчёт {report_id} → статус {new_status} | ответ: {answer_text[:100]}")

    # Сохраняем информацию о QA отчётах для последующей обработки
    qa_reports_info = user_data.get("qa_reports_info", [])
    qa_reports_info.append({
        "report_id": report_id,
        "status": new_status,
        "answer": answer_text,
        "original_report": user_data.get("qa_reports", [])[user_data.get("current_qa_index", 0)]
    })
    await state.update_data(qa_reports_info=qa_reports_info)

    # Переходим к следующему отчёту
    await state.update_data(current_qa_index=user_data.get("current_qa_index", 0) + 1)
    await _send_next_qa_question(message, state)


async def get_questions(daily_time, is_manual_poll=False, user_id=None, team_id=None):
    """Получение текстов вопросов из базы данных с правильной логикой вариантов."""

    # Получаем информацию о команде и сотруднике
    if team_id is None:
        employee = await db_get_employee(user_id)
        if not employee or not employee.get('team_id'):
            logging.error(f"Не найден сотрудник или team_id для пользователя {user_id}")
            return {'questions': [], 'log_names': []}
        team_id = employee['team_id']

    team_info = await db_get_team_by_id(team_id)  # Использует переданную команду
    if not team_info:
        logging.error(f"Не найдена команда с ID {team_id}")
        return {'questions': [], 'log_names': []}

    # Получаем все вопросы команды
    questions = await db_get_team_questions(team_info['id'])
    if not questions:
        logging.warning(f"Вопросы для команды {team_info['id']} не найдены.")
        return {'questions': [], 'log_names': []}

    logging.info(f"Для пользователя {user_id} используется daily_time: '{daily_time}'")

    # Формируем вопросы
    formatted_questions = []
    for q in questions[:5]:  # Ограничиваем до 5 вопросов
        # Выбираем текст с учётом time_variants
        time_variants = q.get('time_variants', {})
        final_text = time_variants.get(daily_time, q.get('text', 'Текст вопроса не найден'))
        logging.info(f"Вопрос field={q.get('field')}, daily_time={daily_time}, final_text={final_text}")

        # Добавляем ссылку на доску
        if q.get('board_related') and team_info.get('board_link'):
            board_link = team_info['board_link']
            board_link_text = ""
            try:
                employee = await db_get_employee(user_id)  # Получаем employee для board_link
                if employee.get('gitverse_nickname') and is_gitverse_board_link(board_link):
                    personal = build_gitverse_personal_board_link(board_link, employee['gitverse_nickname'])
                    board_link_text = f"\n\n📋 <b>Доска (ваши задачи):</b> {personal}"
                else:
                    board_link_text = f"\n\n📋 <b>Доска команды:</b> {board_link}"

                final_text += board_link_text
            except Exception as e:
                logging.error(f"Ошибка при добавлении board_link: {e}")

        # Добавляем готовый вопрос в список
        formatted_questions.append({
            'text': final_text,
            'field': q['field'],
            'id': q['id'],
            'board_related': q.get('board_related', False)
        })

    # Возвращаем результат
    log_names = [q['field'] for q in formatted_questions]
    return {
        'first': formatted_questions[0]['text'] if len(formatted_questions) > 0 else None,
        'second': formatted_questions[1]['text'] if len(formatted_questions) > 1 else None,
        'third': formatted_questions[2]['text'] if len(formatted_questions) > 2 else None,
        'log_names': log_names,
        'questions': formatted_questions
    }


def _get_greeting(time_str):
    """Получить приветствие в зависимости от времени"""
    if ':' in time_str:
        hour = int(time_str.split(':')[0])
    else:
        if time_str == MORNING_DB_VALUE:
            hour = TIME_CONSTANTS['morning']['hour']
        elif time_str == EVENING_DB_VALUE:
            hour = TIME_CONSTANTS['evening']['hour']
        else:
            hour = TIME_CONSTANTS['morning']['hour']
    if hour < 12:
        return "☀️<b>Доброе утро</b>☀️"
    elif hour < 18:
        return "🌞<b>Добрый день</b>🌞"
    else:
        return "🌙<b>Добрый вечер</b>🌙"


def _calculate_deadline_time(daily_time: str, report_time_override: str | None = None) -> tuple:
    """Рассчитать время до дедлайна отправки отчета"""
    from datetime import datetime, timedelta
    from bot.utils.utils import get_current_time

    now = get_current_time()
    if report_time_override:
        try:
            override_hour, override_minute = map(int, report_time_override.split(":"))
        except Exception:
            override_hour = REPORT_SEND_TIME['hour']
            override_minute = REPORT_SEND_TIME['minute']
    else:
        override_hour = REPORT_SEND_TIME['hour']
        override_minute = REPORT_SEND_TIME['minute']

    if daily_time == EVENING_DB_VALUE:
        midnight = now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
        report_time = now.replace(
            hour=override_hour,
            minute=override_minute,
            second=0,
            microsecond=0
        ) + timedelta(days=1)
        time_to_midnight = midnight - now
        time_from_midnight = report_time - midnight
        total_time = time_to_midnight + time_from_midnight
        deadline = now + total_time
    else:
        deadline = now.replace(
            hour=override_hour,
            minute=override_minute,
            second=0,
            microsecond=0
        )
        if now >= deadline:
            deadline = deadline + timedelta(days=1)

    time_diff = deadline - now
    total_minutes = int(time_diff.total_seconds() / 60)
    hours = total_minutes // 60
    minutes = total_minutes % 60

    return hours, minutes, deadline


async def _send_daily_invitation(tg_id, time_str, greeting, timezone_str, team_id: int | None = None):
    """Отправить приглашение на дейли конкретному пользователю"""
    employee = await db_get_employee(tg_id)
    daily_time = employee["daily_time"] if employee else MORNING_DB_VALUE

    deadline = None
    team = None
    if team_id:
        from bot.core.database import db_get_team_by_id
        team = await db_get_team_by_id(team_id)
    elif employee and employee['team_id']:
        from bot.core.database import db_get_team_by_id
        team = await db_get_team_by_id(employee['team_id'])

    if team and team.get('report_time') and team.get('report_days'):
        try:
            from apscheduler.triggers.cron import CronTrigger
            from bot.config import TIMEZONE
            report_time_str = team['report_time']
            report_hour, report_minute = map(int, report_time_str.split(':'))
            report_days = team['report_days']
            team_timezone = (team.get('timezone') or TIMEZONE) if isinstance(team, dict) else TIMEZONE
            trigger = CronTrigger(hour=report_hour, minute=report_minute, day_of_week=report_days,
                                  timezone=team_timezone)
            tz = pytz.timezone(team_timezone)
            now = datetime.now(tz)
            today_key = now.strftime('%a').lower()[:3]
            days_list = [d.strip() for d in report_days.split(',') if d.strip()]
            today_deadline = now.replace(hour=report_hour, minute=report_minute, second=0, microsecond=0)
            if today_key in days_list and now <= today_deadline:
                deadline = today_deadline
            else:
                deadline = trigger.get_next_fire_time(None, now)
        except Exception:
            deadline = None

    if deadline is None:
        _, _, deadline = _calculate_deadline_time(daily_time)

    try:
        team_timezone = team['timezone'] if team else None
    except Exception:
        team_timezone = None

    if team_timezone:
        now_local = datetime.now(pytz.timezone(team_timezone))
    else:
        from bot.utils.utils import get_current_time
        now_local = get_current_time()

    total_minutes = max(0, int((deadline - now_local).total_seconds() // 60))
    hours = total_minutes // 60
    minutes = total_minutes % 60

    deadline_str = deadline.strftime("%H:%M")
    delta_days = (deadline.date() - now_local.date()).days
    if delta_days == 0:
        day_label = "сегодня"
    elif delta_days == 1:
        day_label = "завтра"
    else:
        day_label = deadline.strftime("%d.%m")

    team_name_line = ""
    try:
        if team:
            team_name_line = f"Команда: <b>{team['name']}</b>\n\n"
    except Exception:
        team_name_line = ""

    message_text = (
        f"{greeting}\n"
        f"Пришло время дейли!\n\n"
        f"{team_name_line}"
        f"У вас есть <b>{hours} ч. {minutes} мин.</b> на отправку отчёта\n"
        f"Дедлайн: <b>{day_label}, {deadline_str} ({timezone_str})</b>\n\n"
        f"Можно отвечать текстовыми и голосовыми сообщениями🗣\n\n"
        f"<b>Готовы ответить на несколько вопросов?</b>"
    )

    message_result = await send_message_with_retry(
        tg_id, message_text, reply_markup=confirm_daily_keyboard(team_id=team_id)
    )

    if message_result:
        logging.info(f"Отправлено приглашение на дейли пользователю {tg_id}")
    else:
        logging.error(f"Не удалось отправить приглашение на дейли пользователю {tg_id} после всех попыток")


async def send_daily_questions(time_str: str, team_id: int = None):
    """Отправка приглашений на ежедневный опрос сотрудникам команды"""
    if team_id:
        logging.info(f"Запуск рассылки дейли-опроса для команды {team_id} в группе {time_str}")
    else:
        logging.info(f"Запуск рассылки дейли-опроса для всех команд в группе {time_str}")

    greeting = _get_greeting(time_str)
    timezone_str = 'ЕКБ'
    if team_id:
        try:
            team = await db_get_team_by_id(team_id)
            if team and team['timezone'] == 'Europe/Moscow':
                timezone_str = 'МСК'
        except Exception:
            pass

    if time_str == MORNING_DB_VALUE:
        display_time = TIME_CONSTANTS['morning']['display']
    elif time_str == EVENING_DB_VALUE:
        display_time = TIME_CONSTANTS['evening']['display']
    else:
        display_time = time_str

    employees_to_ask = await db_get_employees_for_daily(time_str, team_id)

    for tg_id in employees_to_ask:
        emp = await db_get_employee(tg_id)
        if not emp or is_on_vacation(emp["vacation_start"], emp["vacation_end"]):
            continue

        await _send_daily_invitation(tg_id, display_time, greeting, timezone_str, team_id=team_id)
        await asyncio.sleep(1)


async def send_daily_questions_to_all_teams(time_str: str):
    """Отправка приглашений на ежедневный опрос во все команды"""
    logging.info(f"Запуск рассылки дейли-опроса во все команды для группы {time_str}")

    try:
        from bot.core.database import db_get_all_teams
        teams = await db_get_all_teams()

        for team in teams:
            await send_daily_questions(time_str, team['id'])
            logging.info(f"Приглашения отправлены для команды '{team['name']}' (ID: {team['id']})")

    except Exception as e:
        logging.error(f"Ошибка при отправке приглашений по командам: {e}")


async def send_daily_questions_to_team(team_id: int, time_type: str):
    """Отправка приглашений на ежедневный опрос конкретной команде"""
    try:
        from bot.core.database import db_get_team_by_id
        team = await db_get_team_by_id(team_id)
        if not team:
            logging.error(f"Команда с ID {team_id} не найдена")
            return

        if time_type == 'morning':
            time_str = team['morning_time']
        elif time_type == 'evening':
            time_str = team['evening_time']
        else:
            logging.error(f"Неизвестный тип времени: {time_type}")
            return

        logging.info(f"Отправка {time_type} опроса для команды '{team['name']}' (ID: {team_id}) в {time_str}")

        time_key = MORNING_DB_VALUE if time_type == 'morning' else EVENING_DB_VALUE
        await send_daily_questions(time_key, team_id)

    except Exception as e:
        logging.error(f"Ошибка при отправке вопросов команде {team_id}: {e}")


async def _send_notifications_for_pending_qa_issues(employee_id: int, team_id: int, report_id: int,
                                                    qa_reports_info: list):
    """Отправка уведомлений о неисправленных QA ошибках"""
    # Функция #2: Проверяем статусы QA отчётов
    pending_reports = [r for r in qa_reports_info if r.get("status") == "ожидает проверки"]

    if not pending_reports:
        logging.info(f"Все QA ошибки исправлены для отчёта {report_id}")
        return

    # Получаем информацию о команде и сотруднике
    team = await db_get_team_by_id(team_id)
    employee = await db_get_employee(employee_id)

    if not team or not employee:
        logging.error(f"Не удалось получить информацию для уведомлений QA")
        return

    employee_name = employee.get('full_name', f'Сотрудник {employee_id}')
    team_name = team.get('name', f'Команда {team_id}')

    # Формируем сообщение для QA
    for pending_report in pending_reports:
        reporter_id = pending_report.get("original_report", {}).get("reporter_tg_id")
        if not reporter_id:
            continue

        # Получаем информацию о QA
        qa_employee = await db_get_employee(reporter_id)
        qa_name = qa_employee.get('full_name', f'QA {reporter_id}') if qa_employee else f'QA {reporter_id}'

        # Формируем сообщение
        notification_text = (
            f"⚠️ <b>Уведомление от QA системы</b>\n\n"
            f"👤 <b>Разработчик:</b> {employee_name}\n"
            f"🏢 <b>Команда:</b> {team_name}\n"
            f"📋 <b>Отчёт о дейли:</b> #{report_id}\n\n"
            f"🐛 <b>Не исправленная ошибка:</b>\n"
            f"• Описание: {pending_report.get('original_report', {}).get('report_text', 'Нет описания')}\n"
            f"• Ответ разработчика: {pending_report.get('answer', 'Нет ответа')}\n\n"
            f"<i>Статус: ожидает исправления</i>"
        )

        # Отправляем уведомление QA
        try:
            from bot.utils import send_message_with_retry
            await send_message_with_retry(reporter_id, notification_text)
            logging.info(f"Уведомление отправлено QA {reporter_id} ({qa_name}) о неисправленной ошибке")
        except Exception as e:
            logging.error(f"Ошибка отправки уведомления QA {reporter_id}: {e}")


async def _complete_poll(message: Message, state: FSMContext):
    """Завершение опроса и сохранение отчёта"""
    user_data = await state.get_data()
    user_id = user_data.get('user_id')
    if user_id is None:
        user_id = message.from_user.id

    answers = user_data.get('answers', {})
    is_manual_poll = user_data.get('is_manual_poll', False)
    team_id = user_data.get('team_id')
    qa_reports_info = user_data.get('qa_reports_info', [])

    # Проверка наличия пользователя в БД
    employee = await db_get_employee(user_id)
    if employee is None:
        logging.error(f"Пользователь {user_id} не найден в БД")
        await send_or_edit_message(message, "Ошибка: вы не зарегистрированы.")
        return

    test_enabled = False
    if team_id:
        team = await db_get_team_by_id(team_id)
        try:
            test_enabled = bool(team.get('test_flag'))
        except Exception:
            test_enabled = False

    llm_questions_text = None
    if test_enabled:
        try:
            employee = await db_get_employee(user_id)
            emp_name = employee.get('full_name', '')
            emp_role = employee.get('role', '')
            llm_response = await llm_processor.generate_clarifying_questions_async(
                name=emp_name,
                role=emp_role,
                answers=answers,
                questions=user_data['questions'],
                daily_time=employee.get('daily_time', 'morning'),
                team_id=team_id,
                employee_tg_id=user_id
            )
            if isinstance(llm_response, str) and not llm_response.strip().startswith("❌"):
                llm_questions_text = llm_response.strip()
        except Exception as e:
            logging.error(f"Ошибка LLM при генерации уточняющих вопросов: {e}")
            llm_questions_text = None

    llm_text_clean = llm_questions_text.strip() if llm_questions_text else ""
    if llm_text_clean and llm_text_clean.lower() != "none":
        try:
            await send_or_edit_message(message, f"<b>Уточняющий вопрос по вашему отчёту:</b>\n{llm_text_clean}")
            report_id = await db_add_report(
                tg_id=user_id,
                team_id=user_data['team_id'],
                report_datetime=get_current_time(user_data.get('team_timezone', 'UTC')),
                answers_json=json.dumps(answers, ensure_ascii=False),
                llm_questions=llm_text_clean
            )
            await state.update_data(pending_report_id=report_id)

            # Функция #1: Проверка наличия QA отчётов
            if qa_reports_info:
                # Отправляем уведомления о неисправленных ошибках
                await _send_notifications_for_pending_qa_issues(
                    user_id, team_id, report_id, qa_reports_info
                )

            await state.set_state(DailyPoll.waiting_for_llm_answer)
        except Exception as e:
            logging.error(f"Не удалось отправить уточняющий вопрос: {e}")
    else:
        try:
            report_id = await db_add_report(
                tg_id=user_id,
                team_id=user_data['team_id'],
                report_datetime=get_current_time(user_data.get('team_timezone', 'UTC')),
                answers_json=json.dumps(answers, ensure_ascii=False),
                llm_questions=None
            )

            # Функция #1: Проверка наличия QA отчётов
            if qa_reports_info:
                # Отправляем уведомления о неисправленных ошибках
                await _send_notifications_for_pending_qa_issues(
                    user_id, team_id, report_id, qa_reports_info
                )

            poll_type_full = "ручной дейли опрос (запущенный менеджером)" if is_manual_poll else "дейли опрос"
            logging.info(f"Пользователь {user_id} успешно завершил {poll_type_full} и отправил отчет #{report_id}")

            from bot.utils.text_constants import get_report_accepted_message
            await send_or_edit_message(message, get_report_accepted_message(), reply_markup=menu_inline_keyboard())
            await state.clear()
        except Exception as e:
            logging.error(f"Ошибка сохранения отчёта: {e}")
            await send_or_edit_message(message, "❌ Ошибка при сохранении отчёта. Пожалуйста, попробуйте позже.")


async def _send_next_question(message: Message, state: FSMContext):
    """Отправка следующего вопроса или завершение опроса"""
    user_data = await state.get_data()
    questions = user_data['questions']
    index = user_data.get('current_question_index', 0) + 1

    if index < len(questions):
        await state.update_data(current_question_index=index)
        await send_or_edit_message(message, questions[index]['text'], disable_web_page_preview=True)
        await state.set_state(DailyPoll.waiting_for_answer)
    else:
        # После последнего обычного вопроса проверяем QA отчёты
        await _check_and_send_qa_questions(message, state)


@router.callback_query(F.data.startswith("start_daily_poll"))
async def start_poll(callback: CallbackQuery, state: FSMContext):
    """Начало ежедневного опроса"""
    user_id = callback.from_user.id
    logging.info(f"Пользователь {user_id} начал дейли опрос")

    parts = callback.data.split('_')
    if len(parts) == 4:
        try:
            invitation_team_id = int(parts[3])
        except ValueError:
            invitation_team_id = None
    else:
        invitation_team_id = None

    if not invitation_team_id:
        employee = await db_get_employee(user_id)
        if not employee or not employee['team_id']:
            await callback.answer("❌ Вы не состоите в команде")
            return
        team_id = employee['team_id']
    else:
        team_id = invitation_team_id

    membership = await db_get_membership(user_id, team_id)
    if not membership:
        await callback.answer("❌ Вы не состоите в этой команде")
        return

    daily_time = membership["daily_time"] if membership else MORNING_DB_VALUE
    logging.info(f"Дейли опрос: daily_time из membership = {daily_time}, team_id = {team_id}")

    questions = await get_questions(daily_time, is_manual_poll=False, user_id=user_id, team_id=team_id)
    if not questions['questions']:
        await callback.answer("❌ Нет вопросов для опроса. Обратитесь к менеджеру для настройки вопросов.")
        return

    await state.update_data(
        daily_time=daily_time,
        is_manual_poll=False,
        team_id=team_id,
        team_timezone=(await db_get_team_by_id(team_id))['timezone'],
        questions=questions['questions'],
        current_question_index=0,
        answers={},
        user_id=user_id,
        qa_reports_info=[]  # Инициализируем пустой список для информации о QA отчётах
    )
    await send_or_edit_message(callback, questions['first'])
    await state.set_state(DailyPoll.waiting_for_answer)
    await callback.answer()


@router.callback_query(F.data.startswith("start_manual_poll"))
async def start_manual_poll(callback: CallbackQuery, state: FSMContext):
    """Начало ручного опроса менеджером"""
    user_id = callback.from_user.id
    logging.info(f"Пользователь {user_id} начал ручной дейли опрос")

    parts = callback.data.split('_')
    if len(parts) == 4:
        try:
            invitation_team_id = int(parts[3])
        except ValueError:
            invitation_team_id = None
    else:
        invitation_team_id = None

    if not invitation_team_id:
        employee = await db_get_employee(user_id)
        if not employee or not employee['team_id']:
            await callback.answer("❌ Вы не состоите в команде")
            return
        team_id = employee['team_id']
    else:
        team_id = invitation_team_id

    membership = await db_get_membership(user_id, team_id)
    if not membership:
        await callback.answer("❌ Вы не состоите в этой команде")
        return

    daily_time = membership["daily_time"] if membership else MORNING_DB_VALUE
    logging.info(f"Ручной опрос: daily_time из membership = {daily_time}, team_id = {team_id}")

    questions = await get_questions(daily_time, is_manual_poll=True, user_id=user_id, team_id=team_id)
    if not questions['questions']:
        await callback.answer("❌ Нет вопросов для опроса. Обратитесь к менеджеру для настройки вопросов.")
        return

    await state.update_data(
        daily_time=daily_time,
        is_manual_poll=True,
        team_id=team_id,
        team_timezone=(await db_get_team_by_id(team_id))['timezone'],
        questions=questions['questions'],
        current_question_index=0,
        answers={},
        user_id=user_id,
        qa_reports_info=[]  # Инициализируем пустой список для информации о QA отчётах
    )
    await send_or_edit_message(callback, questions['first'])
    await state.set_state(DailyPoll.waiting_for_answer)
    await callback.answer()


@router.message(DailyPoll.waiting_for_answer)
async def process_answer(message: Message, state: FSMContext):
    """Обработка ответа на текущий вопрос"""
    if not validate_text_or_voice_message(message):
        user_data = await state.get_data()
        questions = user_data['questions']
        index = user_data.get('current_question_index', 0)
        field = questions[index]['field'] if index < len(questions) else 'unknown'
        await send_or_edit_message(message, get_error_message_for_expected_text_or_voice(field))
        return

    user_id = message.from_user.id
    user_data = await state.get_data()
    questions = user_data['questions']
    index = user_data.get('current_question_index', 0)
    field = questions[index]['field'] if index < len(questions) else 'unknown'

    if message.text:
        response_text = message.text
        poll_type = "(ручной опрос)" if user_data.get('is_manual_poll', False) else ""
        logging.info(
            f"Пользователь {user_id} ответил на вопрос '{field}' {poll_type} (текстовое): {response_text[:50]}...")

        current_answers = user_data.get('answers', [])
        updated_answers = [ans for ans in current_answers if ans['field'] != field]
        updated_answers.append({"field": field, "answer": response_text})
        await state.update_data(answers=updated_answers)

        await _send_next_question(message, state)
    elif message.voice:
        try:
            response_text = await extract_text_from_message(message)
        except Exception as e:
            logging.error(f"Ошибка при извлечении текста из голосового сообщения: {e}")
            from bot.utils.text_constants import get_error_message
            await send_or_edit_message(message, get_error_message("voice"))
            return

        poll_type = "(ручной опрос)" if user_data.get('is_manual_poll', False) else ""
        logging.info(
            f"Пользователь {user_id} ответил на вопрос '{field}' {poll_type} (голосовое): {response_text[:50]}...")
        await state.update_data(temp_answer=response_text, temp_field=field)
        confirmation_text = f"<b>Распознанный текст:</b>\n<i>{response_text}</i>\n\n<b>Всё верно?</b>"
        await send_or_edit_message(message, confirmation_text, reply_markup=voice_confirmation_keyboard(field))
        await state.set_state(DailyPoll.confirming_answer)


@router.callback_query(F.data.startswith("voice_confirm_"))
async def confirm_answer_voice(callback: CallbackQuery, state: FSMContext):
    """Подтверждение голосового ответа на текущий вопрос"""
    user_data = await state.get_data()
    temp_answer = user_data.get('temp_answer')
    temp_field = user_data.get('temp_field')

    if not temp_answer or not temp_field:
        await callback.answer("Ошибка: не найден временный ответ")
        return

    user_id = callback.from_user.id
    logging.info(f"Callback user_id: {user_id}, Message user_id: {callback.message.from_user.id}")
    poll_type = "(ручной опрос)" if user_data.get('is_manual_poll', False) else ""
    logging.info(f"Пользователь {user_id} подтвердил голосовой ответ на вопрос '{temp_field}' {poll_type}")

    await state.update_data(answers={**user_data.get('answers', {}), temp_field: temp_answer})
    await _send_next_question(callback.message, state)
    await callback.answer()


@router.callback_query(F.data.startswith("voice_retry_"))
async def retry_answer_voice(callback: CallbackQuery, state: FSMContext):
    """Повторный ввод ответа на текущий вопрос"""
    user_data = await state.get_data()
    questions = user_data['questions']
    index = user_data.get('current_question_index', 0)
    field = questions[index]['field'] if index < len(questions) else 'unknown'
    poll_type = "(ручной опрос)" if user_data.get('is_manual_poll', False) else ""
    logging.info(f"Пользователь {callback.from_user.id} решил переответить на вопрос '{field}' {poll_type}")
    await send_or_edit_message(callback, questions[index]['text'], disable_web_page_preview=True)
    await state.set_state(DailyPoll.waiting_for_answer)
    await callback.answer()


@router.message(DailyPoll.waiting_for_llm_answer)
async def process_llm_answer(message: Message, state: FSMContext):
    """Обработка ответа пользователя на уточняющий вопрос LLM и завершение отчёта"""
    if not validate_text_or_voice_message(message):
        await send_or_edit_message(message, get_error_message_for_expected_text_or_voice('llm'))
        return

    user_data = await state.get_data()
    report_id = user_data.get('pending_report_id')
    if not report_id:
        logging.warning("Не найден pending_report_id для ответа на LLM вопрос")
        from bot.utils.text_constants import get_report_accepted_message
        await send_or_edit_message(message, get_report_accepted_message(), reply_markup=menu_inline_keyboard())
        await state.clear()
        return

    if message.text:
        llm_answer_text = message.text
    else:
        try:
            llm_answer_text = await extract_text_from_message(message)
        except Exception as e:
            logging.error(f"Ошибка при извлечении текста ответа на LLM вопрос: {e}")
            from bot.utils.text_constants import get_error_message
            await send_or_edit_message(message, get_error_message("voice"))
            return

    try:
        await db_update_report_llm_answer(report_id, llm_answer_text)
    except Exception as e:
        logging.error(f"Не удалось сохранить llm_answer для отчёта {report_id}: {e}")

    from bot.utils.text_constants import get_report_accepted_message
    await send_or_edit_message(message, get_report_accepted_message(), reply_markup=menu_inline_keyboard())
    await state.clear()