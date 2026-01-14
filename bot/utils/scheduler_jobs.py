import asyncio
import logging
from typing import Optional

import pytz
from apscheduler.job import Job
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

from bot.config import REPORT_SEND_TIME, TIME_CONSTANTS, TIMEZONE
from bot.utils.utils import get_current_time

# Ссылка на главный цикл событий бота, чтобы отправлять корутины из потоков
_MAIN_LOOP: Optional[asyncio.AbstractEventLoop] = None


def run_async_function(func, *args, **kwargs):
    """Синхронная обертка для выполнения асинхронных функций в планировщике.

    Работает корректно как из потока с активным asyncio-циклом, так и из
    потоков исполнителя (executor), где текущего цикла нет.
    """
    try:
        try:
            # Проверяем, есть ли запущенный цикл в текущем потоке
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None

        if loop and loop.is_running():
            # Мы находимся в потоке с активным циклом событий — планируем задачу здесь
            asyncio.create_task(func(*args, **kwargs))
        else:
            # Текущего цикла нет (мы в потоке executor'а). Если известен главный цикл —
            # планируем в нём и дожидаемся выполнения синхронно.
            global _MAIN_LOOP
            if _MAIN_LOOP and _MAIN_LOOP.is_running():
                future = asyncio.run_coroutine_threadsafe(func(*args, **kwargs), _MAIN_LOOP)
                future.result()
            else:
                # Фоллбек: запускаем корутину в новом цикле (может быть невалидно для некоторых lib)
                asyncio.run(func(*args, **kwargs))
    except Exception as e:
        logging.error(f"Ошибка при выполнении асинхронной функции {func.__name__}: {e}", exc_info=True)



async def send_report_for_team(team_id: int):
    """Отправка отчета для одной конкретной команды (запуск из планировщика команды)."""
    try:
        from bot.handlers.manager_handlers import format_and_send_report
        logging.info(f"Запуск отправки отчета для команды ID={team_id}")
        await format_and_send_report(send_to_chat=True, team_id=team_id)
        logging.info(f"Отчет отправлен для команды ID={team_id}")
    except Exception as e:
        logging.error(f"Ошибка при отправке отчета для команды ID={team_id}: {e}", exc_info=True)


async def send_invitations_to_teams_by_time(time_type: str, time_value: str):
    """Отправка приглашений командам с определенным временем"""
    try:
        from bot.core.database import db_get_teams_by_time
        from bot.handlers.daily_handlers import send_daily_questions_to_team
        from bot.utils.day_utils import get_computed_team_days
        
        logging.info(f"Поиск команд с временем {time_type}: {time_value}")
        teams = await db_get_teams_by_time(time_type, time_value)
        logging.info(f"Найдено команд: {len(teams)}")
        
        for team in teams:
            logging.info(f"Обработка команды '{team['name']}' (ID: {team['id']})")
            
            # Вычисляем правильные дни для данного типа времени
            computed_days = get_computed_team_days(team['report_days'])
            current_day = get_current_time().strftime('%a').lower()[:3]  # mon, tue, etc.
            
            logging.info(f"Текущий день: {current_day}")
            logging.info(f"Дни отчетов: {team['report_days']}")
            logging.info(f"Утренние дни: {computed_days['morning_days']}")
            logging.info(f"Вечерние дни: {computed_days['evening_days']}")
            
            if time_type == 'morning':
                # Для утренних дейли используем computed_days['morning_days']
                morning_days = computed_days['morning_days'].split(',')
                logging.info(f"Проверка утренних дней: {morning_days}")
                if current_day in morning_days:
                    logging.info(f"Отправка утренних приглашений для команды '{team['name']}'")
                    await send_daily_questions_to_team(team['id'], time_type)
                    logging.info(f"Приглашения отправлены для команды '{team['name']}' (ID: {team['id']}) - {time_type} {time_value}")
                else:
                    logging.info(f"Текущий день {current_day} не входит в утренние дни {morning_days}")
            elif time_type == 'evening':
                # Для вечерних дейли используем computed_days['evening_days']
                evening_days = computed_days['evening_days'].split(',')
                logging.info(f"Проверка вечерних дней: {evening_days}")
                if current_day in evening_days:
                    logging.info(f"Отправка вечерних приглашений для команды '{team['name']}'")
                    await send_daily_questions_to_team(team['id'], time_type)
                    logging.info(f"Приглашения отправлены для команды '{team['name']}' (ID: {team['id']}) - {time_type} {time_value}")
                else:
                    logging.info(f"Текущий день {current_day} не входит в вечерние дни {evening_days}")
            
    except Exception as e:
        logging.error(f"Ошибка при отправке приглашений командам с временем {time_type} {time_value}: {e}")
        import traceback
        logging.error(f"Traceback: {traceback.format_exc()}")


def _get_job_by_id(scheduler: AsyncIOScheduler, job_id: str) -> Job:
    """Получить задачу по ID"""
    try:
        return scheduler.get_job(job_id)
    except Exception:
        return None


def _add_or_update_job(scheduler: AsyncIOScheduler, job_id: str, func, trigger: CronTrigger, args=None) -> bool:
    """Добавить новую задачу или обновить существующую"""
    try:
        job = _get_job_by_id(scheduler, job_id)
        if job:
            # Получаем информацию о старой задаче
            old_trigger = job.trigger
            old_args = job.args
            
            # Проверяем, изменились ли параметры
            trigger_changed = str(old_trigger) != str(trigger)
            # Дополнительно учитываем смену часового пояса триггера
            try:
                old_tz = getattr(old_trigger, 'timezone', None)
                new_tz = getattr(trigger, 'timezone', None)
                if old_tz != new_tz:
                    trigger_changed = True
            except Exception:
                pass
            
            # Нормализуем аргументы для сравнения (преобразуем в кортежи)
            old_args_tuple = tuple(old_args) if old_args else ()
            new_args_tuple = tuple(args) if args else ()
            args_changed = old_args_tuple != new_args_tuple
            
            # Отладочная информация
            logging.debug(f"Сравнение аргументов для {job_id}: {old_args_tuple} vs {new_args_tuple} (изменены: {args_changed})")
            
            if trigger_changed or args_changed:
                # Обновляем существующую задачу
                scheduler.reschedule_job(job_id, trigger=trigger, args=args, misfire_grace_time=1200)
                
                # Логируем изменения
                changes = []
                if trigger_changed:
                    changes.append(f"триггер: {old_trigger} → {trigger}")
                if args_changed:
                    changes.append(f"аргументы: {old_args_tuple} → {new_args_tuple}")
                
                logging.info(f"Задача {job_id} обновлена: {', '.join(changes)}")
                
                # Показываем время следующего запуска (в TZ триггера)
                try:
                    tz = getattr(trigger, 'timezone', None)
                except Exception:
                    tz = None
                base_now = get_current_time()
                now_for_trigger = base_now.astimezone(tz) if tz else base_now
                next_run = trigger.get_next_fire_time(None, now_for_trigger)
                if next_run:
                    time_until = int((next_run - now_for_trigger).total_seconds())
                    hours, remainder = divmod(time_until, 3600)
                    minutes, seconds = divmod(remainder, 60)
                    time_str = f"{hours:02d}:{minutes:02d}:{seconds:02d}"
                    logging.info(f"Следующий запуск {job_id}: {next_run.strftime('%Y-%m-%d %H:%M:%S')} (через {time_str})")
                else:
                    logging.warning(f"Не удалось определить время следующего запуска для {job_id}")
            else:
                logging.info(f"Задача {job_id} не изменилась, обновление не требуется")
        else:
            # Добавляем новую задачу
            scheduler.add_job(func, trigger=trigger, args=args, id=job_id, misfire_grace_time=1200)
            logging.info(f"Задача {job_id} добавлена с триггером {trigger}")
            
            # Показываем время первого запуска
            try:
                tz = getattr(trigger, 'timezone', None)
            except Exception:
                tz = None
            base_now = get_current_time()
            now_for_trigger = base_now.astimezone(tz) if tz else base_now
            next_run = trigger.get_next_fire_time(None, now_for_trigger)
            if next_run:
                time_until = int((next_run - now_for_trigger).total_seconds())
                hours, remainder = divmod(time_until, 3600)
                minutes, seconds = divmod(remainder, 60)
                time_str = f"{hours:02d}:{minutes:02d}:{seconds:02d}"
                logging.info(f"Первый запуск {job_id}: {next_run.strftime('%Y-%m-%d %H:%M:%S')} (через {time_str})")
            else:
                logging.warning(f"Не удалось определить время первого запуска для {job_id}")
        return True
    except Exception as e:
        logging.error(f"Ошибка при добавлении/обновлении задачи {job_id}: {e}")
        return False


async def setup_team_scheduler_jobs(scheduler: AsyncIOScheduler, team_id: int):
    """Настройка задач планировщика для конкретной команды"""
    try:
        from bot.core.database import db_get_team_by_id
        from bot.handlers.daily_handlers import send_daily_questions_to_team
        from bot.utils.day_utils import get_computed_team_days
        
        team = await db_get_team_by_id(team_id)
        if not team:
            logging.error(f"Команда с ID {team_id} не найдена")
            return
        
        # Вычисляем morning_days и evening_days из report_days
        computed_days = get_computed_team_days(team['report_days'])
        morning_days = computed_days['morning_days']
        evening_days = computed_days['evening_days']
        
        logging.info(f"Настройка планировщика для команды '{team['name']}' (ID: {team_id})")
        logging.info(f"Время утреннего опроса: {team['morning_time']} ({morning_days})")
        logging.info(f"Время вечернего опроса: {team['evening_time']} ({evening_days})")
        logging.info(f"Время отчетов: {team['report_time']} ({team['report_days']})")
        
        # Функция для преобразования дней в формат APScheduler
        def days_to_cron_days(days_string: str) -> str:
            """Преобразует строку дней в формат cron для APScheduler"""
            if not days_string:
                return "mon,tue,wed,thu,fri"  # По умолчанию
            
            # Просто сортируем дни по числовым значениям для APScheduler
            day_mapping = {
                'mon': 1, 'tue': 2, 'wed': 3, 
                'thu': 4, 'fri': 5, 'sat': 6, 'sun': 0
            }
            
            days = days_string.split(',')
            sorted_days = sorted(days, key=lambda x: day_mapping.get(x, 0))
            
            return ','.join(sorted_days)
        
        # Создаем обертки для корутин
        def morning_daily_wrapper():
            """Обертка для утреннего опроса команды с QA уведомлениями"""
            run_async_function(send_daily_questions_with_qa_notifications, team_id, 'morning')

        def evening_daily_wrapper():
            """Обертка для вечернего опроса команды с QA уведомлениями"""
            run_async_function(send_daily_questions_with_qa_notifications, team_id, 'evening')
        
        def report_wrapper():
            """Обертка для отправки отчета конкретной команды"""
            run_async_function(send_report_for_team, team_id)
        
        # Добавляем или обновляем задачи для утреннего опроса
        morning_hour, morning_minute = map(int, team['morning_time'].split(':'))
        morning_cron_days = days_to_cron_days(morning_days)
        # Часовой пояс для этой команды
        try:
            team_timezone = team['timezone'] or TIMEZONE
        except Exception:
            team_timezone = TIMEZONE

        morning_trigger = CronTrigger(
            hour=morning_hour,
            minute=morning_minute,
            day_of_week=morning_cron_days,
            timezone=team_timezone
        )
        _add_or_update_job(
            scheduler,
            f'morning_daily_team_{team_id}',
            morning_daily_wrapper,
            morning_trigger
        )
        
        # Добавляем или обновляем задачи для вечернего опроса
        evening_hour, evening_minute = map(int, team['evening_time'].split(':'))
        evening_cron_days = days_to_cron_days(evening_days)
        evening_trigger = CronTrigger(
            hour=evening_hour,
            minute=evening_minute,
            day_of_week=evening_cron_days,
            timezone=team_timezone
        )
        _add_or_update_job(
            scheduler,
            f'evening_daily_team_{team_id}',
            evening_daily_wrapper,
            evening_trigger
        )
        
        # Добавляем или обновляем задачи для отчетов
        report_hour, report_minute = map(int, team['report_time'].split(':'))
        report_cron_days = days_to_cron_days(team['report_days'])
        report_trigger = CronTrigger(
            hour=report_hour,
            minute=report_minute,
            day_of_week=report_cron_days,
            timezone=team_timezone
        )
        _add_or_update_job(
            scheduler,
            f'report_team_{team_id}',
            report_wrapper,
            report_trigger
        )
        
        logging.info(f"Планировщик настроен для команды '{team['name']}' (ID: {team_id})")
        
    except Exception as e:
        logging.error(f"Ошибка при настройке задач планировщика для команды {team_id}: {e}")


async def update_team_scheduler_jobs(scheduler: AsyncIOScheduler, team_id: int):
    """Обновление задач планировщика для команды"""
    await setup_team_scheduler_jobs(scheduler, team_id)


async def remove_team_scheduler_jobs(scheduler: AsyncIOScheduler, team_id: int):
    """Удаление задач планировщика для команды"""
    job_ids = [
        f'morning_daily_team_{team_id}',
        f'evening_daily_team_{team_id}',
        f'report_team_{team_id}'
    ]
    
    for job_id in job_ids:
        try:
            scheduler.remove_job(job_id)
            logging.info(f"Задача планировщика {job_id} удалена")
        except Exception as e:
            logging.warning(f"Не удалось удалить задачу планировщика {job_id}: {e}")


async def setup_all_teams_scheduler_jobs(scheduler: AsyncIOScheduler):
    """Настройка задач планировщика для всех команд"""
    try:
        from bot.core.database import db_get_all_teams_with_times
        
        teams = await db_get_all_teams_with_times()
        for team in teams:
            await setup_team_scheduler_jobs(scheduler, team['id'])

        logging.info(f"Задачи планировщика настроены для {len(teams)} команд")
        
    except Exception as e:
        logging.error(f"Ошибка при настройке задач планировщика для всех команд: {e}")


def _format_time_until(seconds: int) -> str:
    """Форматировать время до следующего запуска"""
    hours, remainder = divmod(seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}"


def _get_job_name(job_id: str) -> str:
    """Получить человекочитаемое имя задачи"""
    job_names = {
        'morning_daily': "Утренний опрос",
        'evening_daily': "Вечерний опрос", 
        'report_team': "Отчет команды"
    }
    return job_names.get(job_id, job_id)


def log_next_run_times(scheduler: AsyncIOScheduler):
    """Логирует информацию о следующем выполнении задач"""
    try:
        base_now = get_current_time()
        for job in scheduler.get_jobs():
            try:
                tz = getattr(job.trigger, 'timezone', None)
                now_for_trigger = base_now.astimezone(tz) if tz else base_now
                next_run = job.trigger.get_next_fire_time(None, now_for_trigger)
                if next_run:
                    time_until = int((next_run - now_for_trigger).total_seconds())
                    job_name = _get_job_name(job.id)
                    formatted_time = _format_time_until(time_until)
                    logging.info(f"{job_name}: следующий запуск - {next_run.strftime('%Y-%m-%d %H:%M:%S')} "
                                f"(через {formatted_time})")
                else:
                    logging.warning(f"Не удалось определить время следующего выполнения для задачи {job.id}")
            except Exception as e:
                logging.error(f"Ошибка при получении времени выполнения для задачи {job.id}: {e}")
    except Exception as e:
        logging.error(f"Ошибка при логировании времени выполнения задач: {e}")


async def create_and_start_scheduler(send_daily_questions_func, format_and_send_report_func):
    """Создание и запуск планировщика с настроенными задачами"""
    scheduler = AsyncIOScheduler(timezone=TIMEZONE, misfire_grace_time=1200)
    # Запоминаем главный цикл событий
    global _MAIN_LOOP
    try:
        _MAIN_LOOP = asyncio.get_running_loop()
    except RuntimeError:
        _MAIN_LOOP = None
    
    # Настраиваем индивидуальные задачи для каждой команды
    await setup_all_teams_scheduler_jobs(scheduler)
    

    
    scheduler.start()
    logging.info(f"Планировщик запущен с часовым поясом: {TIMEZONE}")
    log_next_run_times(scheduler)
    return scheduler

from datetime import datetime
import pytz

async def setup_weekly_plan_job(scheduler, team_id: int):
    from bot.core.database import db_get_team_by_id
    """Настроить задачу отправки запроса на планы каждую неделю в понедельник 9:00"""
    team = await db_get_team_by_id(team_id)
    if not team:
        logging.error(f"Команда с ID {team_id} не найдена в setup_weekly_plan_job")
        return

    tz = pytz.timezone(team['timezone'])
    job_id = f"weekly_plan_{team_id}"

    # Удаляем старую задачу, если есть
    scheduler = AsyncIOScheduler()
    if scheduler.get_job(job_id):
        scheduler.remove_job(job_id)
        logging.info(f"Старая задача {job_id} удалена")

    scheduler.add_job(
        send_weekly_plan_request_to_team,
        # 'cron',
        # minute='*/1',  # Каждую минуту
        # timezone=tz,
        # args=[team_id],
        # id=job_id,
        # replace_existing=True,
        # misfire_grace_time=300
        'cron',
        day_of_week='mon',
        hour=9,
        minute=0,
        timezone=tz,
        args=[team_id],
        id=job_id,
        replace_existing=True,
        misfire_grace_time=300  # 5 минут
    )
    logging.info(f"Задача weekly_plan настроена для команды {team_id} в {team['timezone']}")
    scheduler.start()  # Убедимся, что планировщик стартует


async def send_weekly_plan_request_to_team(team_id: int):
    from bot.core.database import db_get_team_members, db_get_team_by_id
    from bot.core.bot_instance import bot, dp
    from bot.utils.keyboards import write_weekly_plan_keyboard, select_team_keyboard
    from bot.core.database import get_pool
    from datetime import datetime, timedelta
    from bot.core import WeeklyPlan

    logging.info(f"Начало выполнения send_weekly_plan_request_to_team для team_id={team_id}")
    
    team = await db_get_team_by_id(team_id)
    if not team:
        logging.error(f"Команда с ID {team_id} не найдена")
        return

    members = await db_get_team_members(team_id)
    logging.info(f"Члены команды {team['name']}: {members}")
    if not members:
        logging.warning(f"Нет членов команды для team_id={team_id}")
        return

    tz = pytz.timezone(team['timezone'])
    now = datetime.now(tz)
    monday = (now - timedelta(days=now.weekday())).date()
    logging.info(f"Текущая дата: {now}, понедельник: {monday}")

    for member in members:
        tg_id = member['tg_id']
        logging.info(f"Обработка пользователя {tg_id}")
        vacation_start = member.get('vacation_start')
        vacation_end = member.get('vacation_end')
        in_vacation = False
        if vacation_start and vacation_end:
            try:
                v_start = datetime.strptime(vacation_start, '%d-%m-%Y').date()
                v_end = datetime.strptime(vacation_end, '%d-%m-%Y').date()
                if v_start <= monday <= v_end:
                    in_vacation = True
                    logging.info(f"Пользователь {tg_id} в отпуске (с {v_start} по {v_end})")
            except Exception as e:
                logging.error(f"Ошибка проверки отпуска для {tg_id}: {e}", exc_info=True)
        if not in_vacation:
            try:
                await bot.send_message(
                    chat_id=tg_id,
                    text=f"📅 Что у Вас в планах на этой неделе для команды {team['name']}?",
                    reply_markup=write_weekly_plan_keyboard(team_id)
                )
                await dp.fsm.storage.set_data(chat_id=tg_id, user_id=tg_id, data={'selected_team_id': team_id})
                logging.info(f"Запрос на план для команды {team['name']} отправлен пользователю {tg_id}")
            except Exception as e:
                logging.error(f"Не удалось отправить запрос на план пользователю {tg_id} для команды {team['name']}: {e}", exc_info=True)

async def create_and_start_weekly_plan_scheduler():
    from apscheduler.schedulers.asyncio import AsyncIOScheduler
    from bot.core.database import db_get_all_teams_with_times
    scheduler = AsyncIOScheduler(timezone="Asia/Yekaterinburg")  # или общий TIMEZONE

    teams = await db_get_all_teams_with_times()
    for team in teams:
        await setup_weekly_plan_job(scheduler, team['id'])

    scheduler.start()
    logging.info("✅ Weekly plan scheduler запущен")
    return scheduler


async def send_daily_questions_with_qa_notifications(team_id: int, time_type: str):
    """
    Отправка дейли вопросов с уведомлениями об открытых QA отчётах

    Args:
        team_id: ID команды
        time_type: 'morning' или 'evening'
    """
    try:
        from bot.core.database import db_get_team_members, get_open_reports_for_daily
        from bot.handlers.daily_handlers import send_daily_questions_to_team
        from bot.core.bot_instance import bot

        # Сначала отправляем обычные дейли вопросы
        await send_daily_questions_to_team(team_id, time_type)

        # Получаем всех членов команды
        members = await db_get_team_members(team_id)

        for member in members:
            tg_id = member['tg_id']

            # Проверяем, есть ли открытые QA отчёты для этого разработчика
            open_reports = await get_open_reports_for_daily(tg_id, team_id)

            if open_reports:
                # Формируем сообщение с напоминанием
                report_count = len(open_reports)
                report_text = "отчёт" if report_count == 1 else "отчёта" if 2 <= report_count <= 4 else "отчётов"

                message_text = (
                    f"🐛 <b>Напоминание о QA отчётах</b>\n\n"
                    f"У вас есть <b>{report_count}</b> открытых {report_text} об ошибках от QA.\n\n"
                )

                # Добавляем краткую информацию по каждому отчёту
                for i, report in enumerate(open_reports[:3], 1):  # Показываем первые 3
                    reporter_id = report['reporter_tg_id']
                    report_text_short = report['report_text'][:100] + "..." if len(report['report_text']) > 100 else \
                    report['report_text']

                    # Получаем имя QA
                    from bot.core.database import db_get_employee
                    qa_employee = await db_get_employee(reporter_id)
                    qa_name = qa_employee.get('full_name', f"QA {reporter_id}") if qa_employee else f"QA {reporter_id}"

                    message_text += f"{i}. От {qa_name}: {report_text_short}\n"

                if len(open_reports) > 3:
                    message_text += f"\n...и ещё {len(open_reports) - 3} отчётов\n"

                message_text += (
                    f"\n📝 <b>Не забудьте ответить на эти вопросы в своем дейли-отчёте!</b>\n"
                    f"Или используйте /qa_report для управления отчётами."
                )

                # Отправляем уведомление
                try:
                    await bot.send_message(
                        chat_id=tg_id,
                        text=message_text,
                        parse_mode="HTML"
                    )
                    logging.info(f"Отправлено напоминание о QA отчётах пользователю {tg_id}, команда {team_id}")
                except Exception as e:
                    logging.error(f"Не удалось отправить QA напоминание {tg_id}: {e}")

        logging.info(f"Дейли вопросы с QA напоминаниями отправлены для команды {team_id}")

    except Exception as e:
        logging.error(f"Ошибка при отправке дейли вопросов с QA уведомлениями: {e}")