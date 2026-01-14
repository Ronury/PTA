import logging
import os
import asyncio
import psycopg
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool
from functools import wraps
from datetime import datetime
import pytz
from bot.utils.utils import get_current_time
import json

# Параметры подключения к PostgreSQL
def get_database_dsn() -> str:
    dsn = os.getenv("DATABASE_URL")
    if dsn:
        return dsn
    host = os.getenv("PGHOST", "127.0.0.1")
    port = os.getenv("PGPORT", "55432")
    dbname = os.getenv("PGDATABASE", "dailybot")
    user = os.getenv("PGUSER", "dailybot")
    password = os.getenv("PGPASSWORD", "")
    sslmode = os.getenv("PGSSLMODE", "disable")
    auth = f":{password}" if password else ""
    return f"postgresql://{user}{auth}@{host}:{port}/{dbname}?sslmode={sslmode}"

# Глобальный пул соединений
_pg_pool: AsyncConnectionPool | None = None

async def get_pool() -> AsyncConnectionPool:
    global _pg_pool
    if _pg_pool is None:
        dsn = get_database_dsn()
        _pg_pool = AsyncConnectionPool(
            dsn,
            min_size=int(os.getenv("PGPOOL_MIN", "1")),
            max_size=int(os.getenv("PGPOOL_MAX", "10")),
            open=False,
        )
        await _pg_pool.open()
    return _pg_pool

async def close_pool() -> None:
    """Закрыть пул соединений PostgreSQL (если инициализирован)."""
    global _pg_pool
    if _pg_pool is not None:
        try:
            await _pg_pool.close()
        finally:
            _pg_pool = None

def db_retry(max_attempts=3, base_delay=0.1, max_delay=2.0):
    """
    Декоратор для повторных попыток операций с базой данных PostgreSQL.
    
    Args:
        max_attempts: Максимальное количество попыток (по умолчанию 3)
        base_delay: Базовая задержка в секундах (по умолчанию 0.1)
        max_delay: Максимальная задержка в секундах (по умолчанию 2.0)
    """
    def decorator(func):
        @wraps(func)
        async def wrapper(*args, **kwargs):
            last_exception = None
            
            for attempt in range(max_attempts):
                try:
                    return await func(*args, **kwargs)
                except psycopg.Error as e:
                    last_exception = e
                    error_msg = str(e).lower()
                    
                    # Эвристика для временных/сетевых ошибок
                    transient_markers = [
                        'deadlock detected',
                        'could not serialize',
                        'terminating connection',
                        'connection not open',
                        'closed connection',
                        'timeout',
                    ]
                    if any(msg in error_msg for msg in transient_markers):
                        if attempt < max_attempts - 1:
                            delay = min(base_delay * (2 ** attempt), max_delay)
                            logging.warning(
                                f"Проблема с PostgreSQL (попытка {attempt + 1}/{max_attempts}). Повтор через {delay:.2f} сек. Ошибка: {e}"
                            )
                            await asyncio.sleep(delay)
                            continue
                    
                    # Для не временных ошибок не повторяем
                    logging.error(f"Критическая ошибка базы данных: {e}")
                    raise
                except Exception as e:
                    # Для других типов ошибок не повторяем
                    logging.error(f"Неожиданная ошибка при работе с базой данных: {e}")
                    raise
            
            # Если все попытки исчерпаны
            logging.error(f"Все {max_attempts} попытки записи в базу данных исчерпаны. Последняя ошибка: {last_exception}")
            raise last_exception
        
        return wrapper
    return decorator

# --- Функции для работы с БД (PostgreSQL) ---
@db_retry(max_attempts=3)
async def init_db():
    """Инициализация базы данных: создание таблиц, если они не существуют, и применение миграций."""
    pool = await get_pool()
    async with pool.connection() as conn:
        async with conn.cursor() as cur:
            # Создаём все таблицы, если они не существуют
            await cur.execute("""
                -- Таблица команд
                CREATE TABLE IF NOT EXISTS public.teams (
                  id SERIAL PRIMARY KEY,
                  name TEXT NOT NULL,
                  chat_id BIGINT,
                  chat_topic_id BIGINT,
                  board_link TEXT,
                  morning_time TIME NOT NULL DEFAULT '09:00',
                  evening_time TIME NOT NULL DEFAULT '22:00',
                  report_time TIME NOT NULL DEFAULT '10:00',
                  report_days TEXT NOT NULL DEFAULT 'tue,wed,thu,fri',
                  timezone TEXT NOT NULL DEFAULT 'Asia/Yekaterinburg',
                  created_at TIMESTAMP NOT NULL DEFAULT NOW(),
                  test_flag BOOLEAN NOT NULL DEFAULT FALSE,
                  questions_json jsonb DEFAULT '[]'::jsonb
                );

                -- Таблица сотрудников
                CREATE TABLE IF NOT EXISTS public.employees (
                  tg_id BIGINT PRIMARY KEY,
                  username TEXT,
                  full_name TEXT,
                  team_id INTEGER REFERENCES public.teams(id) ON DELETE SET NULL
                );

                -- Таблица членства в командах
                CREATE TABLE IF NOT EXISTS public.user_team_memberships (
                  id SERIAL PRIMARY KEY,
                  employee_tg_id BIGINT NOT NULL REFERENCES public.employees(tg_id) ON DELETE CASCADE,
                  team_id INTEGER NOT NULL REFERENCES public.teams(id) ON DELETE CASCADE,
                  is_manager BOOLEAN NOT NULL DEFAULT FALSE,
                  role TEXT,
                  daily_time TEXT NOT NULL DEFAULT 'morning',
                  gitverse_nickname TEXT,
                  vacation_start TEXT,
                  vacation_end TEXT,
                  joined_at TIMESTAMP NOT NULL DEFAULT NOW(),
                  UNIQUE (employee_tg_id, team_id)
                );

                -- Таблица отчётов
                CREATE TABLE IF NOT EXISTS public.reports (
                  id SERIAL PRIMARY KEY,
                  employee_tg_id BIGINT NOT NULL REFERENCES public.employees(tg_id) ON DELETE CASCADE,
                  report_datetime TIMESTAMP NOT NULL,
                  llm_questions TEXT,
                  llm_answer TEXT,
                  answers_json jsonb DEFAULT '[]'::jsonb,
                  team_id INTEGER REFERENCES public.teams(id) ON DELETE SET NULL
                );

                -- Таблица приглашений
                CREATE TABLE IF NOT EXISTS public.team_invites (
                  id SERIAL PRIMARY KEY,
                  team_id INTEGER NOT NULL UNIQUE REFERENCES public.teams(id) ON DELETE CASCADE,
                  invite_code TEXT NOT NULL UNIQUE,
                  created_at TIMESTAMP NOT NULL DEFAULT NOW(),
                  is_active BOOLEAN NOT NULL DEFAULT TRUE
                );

                -- Таблица использования токенов LLM
                CREATE TABLE IF NOT EXISTS public.llm_token_usage (
                  id SERIAL PRIMARY KEY,
                  event TEXT NOT NULL,
                  team_id INTEGER REFERENCES public.teams(id) ON DELETE SET NULL,
                  employee_tg_id BIGINT REFERENCES public.employees(tg_id) ON DELETE SET NULL,
                  provider TEXT,
                  model TEXT,
                  model_version TEXT,
                  input_tokens INTEGER,
                  output_tokens INTEGER,
                  total_tokens INTEGER,
                  duration_ms INTEGER,
                  attempts INTEGER,
                  created_at TIMESTAMP NOT NULL DEFAULT NOW()
                );

                -- Добавляем недостающие колонки для метрик, если таблица уже существовала
                DO $$
                BEGIN
                    IF NOT EXISTS (
                        SELECT 1 FROM information_schema.columns 
                        WHERE table_name = 'llm_token_usage' AND column_name = 'duration_ms'
                    ) THEN
                        ALTER TABLE public.llm_token_usage ADD COLUMN duration_ms INTEGER;
                    END IF;
                    IF NOT EXISTS (
                        SELECT 1 FROM information_schema.columns 
                        WHERE table_name = 'llm_token_usage' AND column_name = 'attempts'
                    ) THEN
                        ALTER TABLE public.llm_token_usage ADD COLUMN attempts INTEGER;
                    END IF;
                END $$;

                -- Таблица спринтов (если понадобится)
                CREATE TABLE IF NOT EXISTS public.team_sprints (
                  id SERIAL PRIMARY KEY,
                  team_id INTEGER NOT NULL REFERENCES public.teams(id) ON DELETE CASCADE,
                  started_at TIMESTAMP NOT NULL DEFAULT NOW(),
                  finished_at TIMESTAMP,
                  is_active BOOLEAN NOT NULL DEFAULT TRUE
                );
                              
                -- Добавляем поле is_participant в таблицу user_team_memberships
                DO $$
                BEGIN
                    IF NOT EXISTS (
                        SELECT 1 
                        FROM information_schema.columns 
                        WHERE table_name='user_team_memberships' 
                        AND column_name='is_participant'
                    ) THEN
                        ALTER TABLE user_team_memberships 
                        ADD COLUMN is_participant BOOLEAN NOT NULL DEFAULT FALSE;
                        
                        -- Для всех НЕ-менеджеров устанавливаем is_participant = TRUE
                        UPDATE user_team_memberships
                        SET is_participant = TRUE
                        WHERE is_manager = FALSE;
                    END IF;
                END $$;

                -- Для всех НЕ-менеджеров устанавливаем is_participant = TRUE
                UPDATE user_team_memberships 
                SET is_participant = TRUE 
                WHERE is_manager = FALSE;

                -- Гарантируем default/NOT NULL для daily_time
                DO $$
                BEGIN
                    -- Заполняем пустые значения
                    UPDATE user_team_memberships
                    SET daily_time = 'morning'
                    WHERE daily_time IS NULL OR daily_time = '';

                    -- Устанавливаем дефолт и NOT NULL 
                    ALTER TABLE user_team_memberships 
                        ALTER COLUMN daily_time SET DEFAULT 'morning';
                    ALTER TABLE user_team_memberships 
                        ALTER COLUMN daily_time SET NOT NULL;
                EXCEPTION WHEN others THEN
                    -- игнорируем ошибки
                    NULL;
                END $$;

                -- Таблица кураторов (пользователи, которые могут создавать команды)
                CREATE TABLE IF NOT EXISTS public.curators (
                  tg_id BIGINT PRIMARY KEY,
                  added_at TIMESTAMP NOT NULL DEFAULT NOW()
                );
                
                -- Таблица хранит информацию "кто имеет доступ к QA функциям"
                CREATE TABLE IF NOT EXISTS public.qa_permissions (
                  id SERIAL PRIMARY KEY,
                  employee_tg_id BIGINT NOT NULL REFERENCES public.employees(tg_id) ON DELETE CASCADE,
                  team_id INTEGER NOT NULL REFERENCES public.teams(id) ON DELETE CASCADE,
                  has_qa_access BOOLEAN NOT NULL DEFAULT FALSE,
                  access_granted_at TIMESTAMP NOT NULL DEFAULT NOW(),
                  UNIQUE(employee_tg_id, team_id)
                );

                -- Таблица хранит все отчёты об ошибках которые отправляют QA
                CREATE TABLE IF NOT EXISTS public.qa_bug_reports (
                  id SERIAL PRIMARY KEY,
                  reporter_tg_id BIGINT NOT NULL REFERENCES public.employees(tg_id) ON DELETE CASCADE,
                  assignee_tg_id BIGINT NOT NULL REFERENCES public.employees(tg_id) ON DELETE CASCADE,
                  team_id INTEGER NOT NULL REFERENCES public.teams(id) ON DELETE CASCADE,
                  report_text TEXT NOT NULL,
                  commit_link TEXT,
                  status TEXT NOT NULL DEFAULT 'открыт' CHECK (status IN ('открыт', 'исправлен', 'ожидает проверки')),
                  developer_response TEXT,
                  created_at TIMESTAMP NOT NULL DEFAULT NOW(),
                  resolved_at TIMESTAMP
                );

                -- Таблица хранит специальные вопросы тестирования которые система будет задавать
                CREATE TABLE IF NOT EXISTS public.qa_testing_questions (
                  id SERIAL PRIMARY KEY,
                  team_id INTEGER NOT NULL REFERENCES public.teams(id) ON DELETE CASCADE,
                  qa_report_id INTEGER NOT NULL REFERENCES public.qa_bug_reports(id) ON DELETE CASCADE,
                  question_text TEXT NOT NULL,
                  answer_type TEXT NOT NULL DEFAULT 'да/нет' CHECK (answer_type IN ('да/нет', 'текст'))
                );
                
                CREATE TABLE IF NOT EXISTS public.sec_persona_settings (
                  id SERIAL PRIMARY KEY,
                  team_id INTEGER NOT NULL UNIQUE REFERENCES public.teams(id) ON DELETE CASCADE,
                  enabled BOOLEAN NOT NULL DEFAULT FALSE,
                  risk_threshold TEXT NOT NULL DEFAULT 'medium' CHECK (risk_threshold IN ('low', 'medium', 'high', 'critical')),
                  notify_security_role_only BOOLEAN NOT NULL DEFAULT TRUE,
                  llm_enabled BOOLEAN NOT NULL DEFAULT TRUE,
                  created_at TIMESTAMP NOT NULL DEFAULT NOW(),
                  updated_at TIMESTAMP NOT NULL DEFAULT NOW()
                ); 
                
                CREATE TABLE IF NOT EXISTS public.sec_incidents (
                  id SERIAL PRIMARY KEY,
                  team_id INTEGER NOT NULL REFERENCES public.teams(id) ON DELETE CASCADE,
                  employee_tg_id BIGINT NOT NULL REFERENCES public.employees(tg_id) ON DELETE CASCADE,
                  source_report_id INTEGER REFERENCES public.reports(id) ON DELETE SET NULL,
                  source_type TEXT NOT NULL CHECK (source_type IN ('daily', 'weekly_plan', 'manual_note', 'system')),
                  risk_level TEXT NOT NULL CHECK (risk_level IN ('low', 'medium', 'high', 'critical')),
                  title TEXT NOT NULL,
                  description TEXT,
                  recommended_action TEXT,
                  status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'in_progress', 'resolved', 'false_positive')),
                  created_at TIMESTAMP NOT NULL DEFAULT NOW(),
                  updated_at TIMESTAMP NOT NULL DEFAULT NOW(),
                  resolved_at TIMESTAMP,
                  resolved_by_tg_id BIGINT REFERENCES public.employees(tg_id) ON DELETE SET NULL
                );
                
                -- Индексы для быстрого поиска
                CREATE INDEX IF NOT EXISTS idx_sec_incidents_team_status ON public.sec_incidents(team_id, status);
                CREATE INDEX IF NOT EXISTS idx_sec_incidents_risk_created ON public.sec_incidents(risk_level, created_at);
                CREATE INDEX IF NOT EXISTS idx_sec_incidents_employee ON public.sec_incidents(employee_tg_id, team_id);             
                   
                CREATE TABLE IF NOT EXISTS public.sec_incident_actions (
                  id SERIAL PRIMARY KEY,
                  incident_id INTEGER NOT NULL REFERENCES public.sec_incidents(id) ON DELETE CASCADE,
                  actor_tg_id BIGINT NOT NULL REFERENCES public.employees(tg_id) ON DELETE CASCADE,
                  action_type TEXT NOT NULL CHECK (action_type IN ('comment', 'status_change', 'assignment', 'auto_generated')),
                  old_status TEXT,
                  new_status TEXT,
                  comment_text TEXT,
                  created_at TIMESTAMP NOT NULL DEFAULT NOW()
                );
        
                -- Индексы для истории инцидентов
                CREATE INDEX IF NOT EXISTS idx_sec_actions_incident ON public.sec_incident_actions(incident_id, created_at);
                CREATE INDEX IF NOT EXISTS idx_sec_actions_actor ON public.sec_incident_actions(actor_tg_id);   
                            
                    """)
        await conn.commit()
    logging.info("База данных инициализирована: все таблицы созданы или уже существуют.")
    await migrate_add_questions_fields()
    await migrate_add_weekly_plans_table()
    await migrate_update_weekly_plans_constraint()

@db_retry(max_attempts=3)
async def db_add_llm_token_usage(
    event: str,
    team_id: int | None = None,
    employee_tg_id: int | None = None,
    *,
    provider: str | None = None,
    model: str | None = None,
    model_version: str | None = None,
    input_tokens: int | None = None,
    output_tokens: int | None = None,
    total_tokens: int | None = None,
    duration_ms: int | None = None,
    attempts: int | None = None,
) -> None:
    """Сохранить событие использования токенов LLM."""
    pool = await get_pool()
    async with pool.connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute(
                """
                INSERT INTO llm_token_usage (
                  event, team_id, employee_tg_id,
                  provider, model, model_version,
                  input_tokens, output_tokens, total_tokens,
                  duration_ms, attempts
                ) VALUES (
                  %s, %s, %s,
                  %s, %s, %s,
                  %s, %s, %s,
                  %s, %s
                )
                """,
                (
                    event, team_id, employee_tg_id,
                    provider, model, model_version,
                    input_tokens, output_tokens, total_tokens,
                    duration_ms, attempts,
                ),
            )
        await conn.commit()

@db_retry(max_attempts=3)
async def db_ensure_employee(tg_id: int, username: str | None, full_name: str | None) -> None:
    """Гарантировать существование записи в employees. Вставляет минимальные поля, если нет."""
    pool = await get_pool()
    async with pool.connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute(
                """
                INSERT INTO employees (tg_id, username, full_name)
                VALUES (%s, %s, %s)
                ON CONFLICT (tg_id) DO NOTHING
                """,
                (tg_id, username, full_name),
            )
        await conn.commit()

@db_retry(max_attempts=3)
async def db_add_employee(tg_id, username, full_name, role, daily_time, team_id=None):
    """Добавление нового сотрудника в базу данных (с поддержкой новой структуры таблиц)"""
    pool = await get_pool()
    async with pool.connection() as conn:
        async with conn.cursor() as cur:
            # 1. Вставляем или обновляем запись в employees (на случай, если пользователь уже есть)
            await cur.execute(
                """
                INSERT INTO employees (tg_id, username, full_name, team_id)
                VALUES (%s, %s, %s, %s)
                ON CONFLICT (tg_id) DO UPDATE
                SET username = EXCLUDED.username,
                    full_name = EXCLUDED.full_name,
                    team_id = EXCLUDED.team_id
                """,
                (tg_id, username, full_name, team_id)
            )

            # 2. Если указан team_id — добавляем запись в user_team_memberships
            if team_id is not None:
                await cur.execute(
                    """
                    INSERT INTO user_team_memberships (employee_tg_id, team_id, role, daily_time)
                    VALUES (%s, %s, %s, COALESCE(%s, 'morning'))
                    ON CONFLICT (employee_tg_id, team_id) DO UPDATE
                    SET role = EXCLUDED.role,
                        daily_time = EXCLUDED.daily_time
                    """,
                    (tg_id, team_id, role, daily_time)
                )

        await conn.commit()

async def db_get_employee(tg_id):
    """Получение информации о сотруднике по telegram ID"""
    pool = await get_pool()
    async with pool.connection() as conn:
        async with conn.cursor(row_factory=dict_row) as cur:
            # Обогащаем базовые данные персонифицированными значениями из membership для текущей выбранной команды (employees.team_id)
            await cur.execute(
                """
                SELECT 
                  e.tg_id,
                  e.username,
                  e.full_name,
                  m.role AS role,
                  m.daily_time AS daily_time,
                  m.vacation_start AS vacation_start,
                  m.vacation_end AS vacation_end,
                  e.team_id AS team_id,
                  m.gitverse_nickname AS gitverse_nickname
                FROM employees e
                LEFT JOIN user_team_memberships m 
                  ON m.employee_tg_id = e.tg_id AND m.team_id = e.team_id
                WHERE e.tg_id = %s
                """,
                (tg_id,)
            )
            return await cur.fetchone()

async def db_get_all_employees():
    """Получение всех сотрудников из базы данных"""
    pool = await get_pool()
    async with pool.connection() as conn:
        async with conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                "SELECT tg_id, username, full_name, team_id FROM employees"
            )
            return await cur.fetchall()

@db_retry(max_attempts=3)
async def db_delete_employee(tg_id):
    """Удаление сотрудника и всех его отчётов в одной транзакции"""
    pool = await get_pool()
    async with pool.connection() as conn:
        async with conn.cursor() as cur:
            # Сначала удаляем зависимые записи отчётов, затем сотрудника
            await cur.execute("DELETE FROM reports WHERE employee_tg_id = %s", (tg_id,))
            await cur.execute("DELETE FROM employees WHERE tg_id = %s", (tg_id,))
        await conn.commit()

@db_retry(max_attempts=3)
async def db_add_report(tg_id, team_id, report_datetime, answers_json, llm_questions: str | None = None) -> str:
    """Добавление отчета в базу данных с правильной обработкой времени"""
    pool = await get_pool()
    # Убедитесь что report_datetime это datetime объект
    if isinstance(report_datetime, str):
        report_datetime = datetime.fromisoformat(report_datetime)
    
    # Если есть timezone, конвертируем в UTC
    if report_datetime.tzinfo is not None:
        report_datetime = report_datetime.astimezone(pytz.UTC).replace(tzinfo=None)
    report_id = f"{tg_id}_{report_datetime.strftime('%Y%m%d_%H%M%S')}"
    
    # Валидация и сериализация answers_json
    if isinstance(answers_json, dict):
        answers_json_str = json.dumps(answers_json, ensure_ascii=False)
    elif isinstance(answers_json, str):
        # Проверяем что это валидный JSON
        try:
            json.loads(answers_json)
            answers_json_str = answers_json
        except json.JSONDecodeError as e:
            logging.error(f"Невалидный JSON в answers_json: {e}")
            answers_json_str = json.dumps({}, ensure_ascii=False)
    else:
        logging.error(f"Неверный тип answers_json: {type(answers_json)}")
        answers_json_str = json.dumps({}, ensure_ascii=False)
    
    async with pool.connection() as conn:
        async with conn.cursor(row_factory=dict_row) as cur:
            try:
                await cur.execute(
                    """
                    INSERT INTO reports (employee_tg_id, team_id, report_datetime, answers_json, llm_questions)
                    VALUES (%s, %s, %s, %s::jsonb, %s)
                    RETURNING id
                    """,
                    (tg_id, team_id, report_datetime, answers_json_str, llm_questions)
                )
                row = await cur.fetchone()
                await conn.commit()
                
                logging.info(f"В БД добавлен отчет от пользователя {tg_id} в {report_datetime.strftime('%H:%M:%S')}, ID={row['id']}")
                return str(row['id']) if row and row['id'] is not None else ""
                
            except Exception as e:
                logging.error(f"Ошибка при сохранении отчета: {e}, tg_id={tg_id}, answers_json={answers_json_str}")
                await conn.rollback()
                raise

@db_retry(max_attempts=3)
async def db_update_report_llm_answer(report_id: str, llm_answer: str) -> bool:
    """Обновить ответ на уточняющий вопрос LLM в БД"""
    pool = await get_pool()
    async with pool.connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute(
                """
                UPDATE reports
                SET llm_answer = %s
                WHERE id = %s
                """,
                (llm_answer, report_id)
            )
        await conn.commit()
    logging.info(f"LLM ответ для отчета {report_id} обновлен")
    return True

async def db_get_daily_period_reports(team_id=None, team=None):
    """Получение отчетов за дейли-период с учетом времени дейли и времени отчета команды"""
    pool = await get_pool()
    logging.info(f"=== Запрос отчетов: team_id={team_id}, team={'есть' if team else 'нет'} ===")
    async with pool.connection() as conn:
        from datetime import timedelta, datetime
        
        # Получаем настройки команды
        if team is None and team_id is not None:
            team = await db_get_team_by_id(team_id)
        
        if not team:
            # Если нет команды — используем UTC окно за последние 48 часов
            now_utc = datetime.utcnow()
            start_utc = (now_utc - timedelta(days=1)).strftime('%Y-%m-%d %H:%M:%S')
            end_utc = now_utc.strftime('%Y-%m-%d %H:%M:%S')
            if team_id is not None:
                async with conn.cursor(row_factory=dict_row) as cur:
                    await cur.execute(
                        """
                        SELECT e.full_name, e.role, r.answers_json, e.tg_id, r.report_datetime, e.daily_time, r.llm_questions, r.llm_answer
                        FROM reports r
                        JOIN employees e ON r.employee_tg_id = e.tg_id
                        WHERE r.team_id = %s AND r.report_datetime BETWEEN %s AND %s
                        ORDER BY r.report_datetime DESC
                        """,
                        (team_id, start_utc, end_utc)
                    )
                    return await cur.fetchall()
            else:
                async with conn.cursor(row_factory=dict_row) as cur:
                    await cur.execute(
                        """
                        SELECT e.full_name, e.role, r.answers_json, e.tg_id, r.report_datetime, e.daily_time, r.llm_questions, r.llm_answer
                        FROM reports r
                        JOIN employees e ON r.employee_tg_id = e.tg_id
                        WHERE r.report_datetime BETWEEN %s AND %s
                        ORDER BY r.report_datetime DESC
                        """,
                        (start_utc, end_utc)
                    )
                    return await cur.fetchall()
        
        # Получаем время команды
        try:
            morning_time = team['morning_time']
            evening_time = team['evening_time']
            report_time = team['report_time']
        except Exception as e:
            logging.error(f"Отсутствуют обязательные поля времени в объекте команды: {e}")
            return []
        if not morning_time or not evening_time or not report_time:
            logging.error("Некорректные настройки времени команды (пустые значения). Пропускаем выборку отчетов.")
            return []
        
        # Парсим время
        try:
            morning_hour, morning_minute = map(int, morning_time.split(':'))
            evening_hour, evening_minute = map(int, evening_time.split(':'))
            report_hour, report_minute = map(int, report_time.split(':'))
        except Exception as e:
            logging.error(f"Некорректный формат времени в настройках команды: {e}")
            return []
        
        # Получаем текущее время в TZ команды
        try:
            team_tz = pytz.timezone(team['timezone'])
        except Exception:
            team_tz = pytz.timezone('Asia/Yekaterinburg')
        now_team = datetime.now(team_tz)
        today = now_team.date()
        yesterday = today - timedelta(days=1)
        # Граница начала окна (вчерашний evening_time) в TZ команды
        start_team = team_tz.localize(datetime.combine(yesterday, datetime.min.time().replace(
            hour=evening_hour, minute=evening_minute, second=0
        )))
        end_team = now_team
        # Переводим границы в UTC
        start_utc = start_team.astimezone(pytz.UTC)
        end_utc = end_team.astimezone(pytz.UTC)
        # Форматируем для SQL
        evening_start_yesterday_str = start_utc.strftime('%Y-%m-%d %H:%M:%S')
        evening_end_today_str = end_utc.strftime('%Y-%m-%d %H:%M:%S')
        
        # Выполняем запрос с единым окном: от evening_time вчера до сейчас
        try:
            logging.info(
                f"Окно выборки отчетов: [{evening_start_yesterday_str} .. {evening_end_today_str}], team_id={team_id}"
            )
        except Exception:
            pass
        if team_id is not None:
            async with conn.cursor(row_factory=dict_row) as cur:
                await cur.execute(
                    """
                SELECT e.full_name, m.role, r.answers_json, e.tg_id, r.report_datetime, m.daily_time, r.llm_questions, r.llm_answer
                FROM reports r
                JOIN employees e ON r.employee_tg_id = e.tg_id
                LEFT JOIN user_team_memberships m ON m.employee_tg_id = e.tg_id AND m.team_id = r.team_id
                WHERE r.team_id = %s AND r.report_datetime BETWEEN %s AND %s
                ORDER BY r.report_datetime DESC
            """,
                    (
                        team_id,
                        evening_start_yesterday_str,
                        evening_end_today_str,
                    ),
                )
                rows = await cur.fetchall()
        else:
            async with conn.cursor(row_factory=dict_row) as cur:
                await cur.execute(
                    """
                SELECT e.full_name, m.role, r.answers_json, e.tg_id, r.report_datetime, m.daily_time, r.llm_questions, r.llm_answer
                FROM reports r
                JOIN employees e ON r.employee_tg_id = e.tg_id
                LEFT JOIN user_team_memberships m ON m.employee_tg_id = e.tg_id AND m.team_id = r.team_id
                WHERE r.report_datetime BETWEEN %s AND %s
                ORDER BY r.report_datetime DESC
            """,
                    (
                        evening_start_yesterday_str,
                        evening_end_today_str,
                    ),
                )
                rows = await cur.fetchall()
        try:
            logging.info(f"Найдено отчетов в окне: {len(rows)}")
            for i, row in enumerate(rows[:3]):
                logging.info(f"Отчет[{i}]: tg_id={row['tg_id']}, dt={row['report_datetime']}, daily_time={row['daily_time']}")
        except Exception:
            pass
        return rows

async def db_get_employees_for_daily(time_str, team_id=None):
    """Получение списка сотрудников для ежедневного опроса по времени и команде"""
    pool = await get_pool()
    async with pool.connection() as conn:
        if team_id is not None:
            # Используем membership для команды, исключая менеджеров
            async with conn.cursor() as cur:
                await cur.execute(
                    "SELECT employee_tg_id FROM user_team_memberships WHERE daily_time = %s AND team_id = %s AND (is_manager = FALSE OR is_participant = TRUE)",
                    (time_str, team_id),
                )
                rows = await cur.fetchall()
                return [row[0] for row in rows]
        else:
            # Без team_id выбираем по membership среди всех команд
            async with conn.cursor() as cur:
                await cur.execute(
                    "SELECT employee_tg_id FROM user_team_memberships WHERE daily_time = %s AND is_manager = FALSE",
                    (time_str,),
                )
                rows = await cur.fetchall()
                return [row[0] for row in rows]

async def db_get_last_report_date(tg_id):
    """Получение даты и времени последнего отчета сотрудника"""
    pool = await get_pool()
    async with pool.connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute("SELECT MAX(report_datetime) FROM reports WHERE employee_tg_id = %s", (tg_id,))
            result = await cur.fetchone()
        
        if result and result[0]:
            datetime_value = result[0]
            if hasattr(datetime_value, 'strftime'):
                datetime_str = datetime_value.strftime('%Y-%m-%d %H:%M:%S')
            else:
                datetime_str = str(datetime_value)
            
            try:
                if ' ' in datetime_str:
                    date_part, time_part = datetime_str.split(' ', 1)
                    date_obj = datetime.strptime(date_part, '%Y-%m-%d')
                    formatted_date = date_obj.strftime('%d.%m.%Y')
                    time_parts = time_part.split(':')
                    formatted_time = f"{time_parts[0]}:{time_parts[1]}"
                    return f"{formatted_date} в {formatted_time}"
                else:
                    date_obj = datetime.strptime(datetime_str, '%Y-%m-%d')
                    return date_obj.strftime('%d.%m.%Y')
            except:
                return datetime_str
        return "Никогда"

@db_retry(max_attempts=3)
async def db_update_employee_field(tg_id, field, value):
    """Обновление поля сотрудника. Поля, зависящие от команды, обновляются в user_team_memberships.
    Поддерживаемые per-team поля: role, daily_time, gitverse_nickname.
    Глобальные поля (employees): username, full_name, team_id.
    """
    per_team_fields = {"role", "daily_time", "gitverse_nickname"}
    pool = await get_pool()
    async with pool.connection() as conn:
        if field in per_team_fields:
            # Определяем текущую выбранную команду пользователя
            async with conn.cursor() as cur_get:
                await cur_get.execute("SELECT team_id FROM employees WHERE tg_id = %s", (tg_id,))
                row = await cur_get.fetchone()
                current_team_id = row[0] if row else None
            if current_team_id is None:
                # Нет выбранной команды — нечего обновлять в разрезе команды
                return
            # Обновляем или создаём membership
            if field == "role":
                await db_add_membership(tg_id, current_team_id, role=value)
            elif field == "daily_time":
                await db_add_membership(tg_id, current_team_id, daily_time=value)
            elif field == "gitverse_nickname":
                await db_add_membership(tg_id, current_team_id, gitverse_nickname=value)
            await conn.commit()
        else:
            # Обновляем базовые поля в employees
            async with conn.cursor() as cur:
                await cur.execute(f"UPDATE employees SET {field} = %s WHERE tg_id = %s", (value, tg_id))
            await conn.commit()

@db_retry(max_attempts=3)
async def db_update_vacation(tg_id, start, end):
    """Обновление информации об отпуске сотрудника в рамках выбранной команды."""
    pool = await get_pool()
    async with pool.connection() as conn:
        async with conn.cursor() as cur_get:
            await cur_get.execute("SELECT team_id FROM employees WHERE tg_id = %s", (tg_id,))
            row = await cur_get.fetchone()
            current_team_id = row[0] if row else None
        if current_team_id is None:
            return
        async with conn.cursor() as cur_upd:
            await cur_upd.execute(
                "UPDATE user_team_memberships SET vacation_start = %s, vacation_end = %s WHERE employee_tg_id = %s AND team_id = %s",
                (start, end, tg_id, current_team_id),
            )
        await conn.commit()

# --- Функции для работы с командами ---
@db_retry(max_attempts=3)
async def db_create_team(
    name, chat_id=None, chat_topic_id=None, board_link=None,
    morning_time='09:00', evening_time='22:00', report_time='19:00', report_days='fri',
    timezone: str = 'Asia/Yekaterinburg', test_flag: bool = False
):
    """Создание новой команды с начальными вопросами
    [{"id": 1, "text": "Как у тебя дела?", "field": "mood", "board_related": false, "time_variants": {}}, 
    {"id": 2, "text": "Вопрос с вариантами", "field": "ok", "board_related": false, "time_variants": {"evening": "Что сделал сегодня?", "morning": "Что ты сделал вчера?"}}]
    """
    default_questions = [
        {
            "id": 1,
            "text": "Что вы сделали за эту неделю?",
            "field": "done_week",
            "time_variants": {},
            "board_related": False
        },
        {
            "id": 2,
            "text": "Какие трудности возникли во время работы?",
            "field": "problems_week",
            "time_variants": {},
            "board_related": False
        },
        {
            "id": 3,
            "text": "Какие цели вы ставите перед собой на следующую неделю?",
            "field": "goals_next_week",
            "time_variants": {},
            "board_related": True
        }
    ]
    pool = await get_pool()
    async with pool.connection() as conn:
        created_at = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        async with conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                """
                INSERT INTO teams (
                    name, chat_id, chat_topic_id, board_link,
                    morning_time, evening_time, report_time, report_days, timezone,
                    created_at, test_flag, questions_json
                )
                VALUES (
                    %s, %s, %s, %s,
                    %s, %s, %s, %s, %s,
                    %s, %s, %s
                )
                RETURNING id
                """,
                (
                    name, chat_id, chat_topic_id, board_link,
                    morning_time, evening_time, report_time, report_days, timezone,
                    created_at, test_flag, json.dumps(default_questions, ensure_ascii=False)
                ),
            )
            row = await cur.fetchone()
        await conn.commit()
        return int(row['id']) if row and row['id'] is not None else 0

async def db_get_team_by_manager(manager_tg_id):
    """Получение команды менеджера по membership (если выбрана текущая — проверяем её, иначе первую по имени)."""
    pool = await get_pool()
    async with pool.connection() as conn:
        # Сначала пробуем взять текущую команду пользователя
        async with conn.cursor() as cur_get:
            await cur_get.execute("SELECT team_id FROM employees WHERE tg_id = %s", (manager_tg_id,))
            row = await cur_get.fetchone()
            current_team_id = row[0] if row else None
        if current_team_id is not None:
            # Проверяем, что это действительно команда, где он менеджер
            async with conn.cursor() as cur_chk:
                await cur_chk.execute(
                    "SELECT 1 FROM user_team_memberships WHERE employee_tg_id = %s AND team_id = %s AND is_manager = TRUE",
                    (manager_tg_id, current_team_id),
                )
                ok = await cur_chk.fetchone()
            if ok:
                async with conn.cursor(row_factory=dict_row) as cur:
                    await cur.execute(
                        """
                        SELECT id, name, chat_id, chat_topic_id, board_link,
                               to_char(morning_time, 'HH24:MI') AS morning_time,
                               to_char(evening_time, 'HH24:MI') AS evening_time,
                               to_char(report_time,  'HH24:MI') AS report_time,
                               report_days, timezone, created_at, test_flag, questions_json
                        FROM teams WHERE id = %s
                        """,
                        (current_team_id,),
                    )
                    return await cur.fetchone()
        # Нет текущей менеджерской команды — возвращаем None
        return None

async def db_get_team_by_id(team_id):
    """Получение команды по ID"""
    pool = await get_pool()
    async with pool.connection() as conn:
        async with conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                """
                SELECT id, name, chat_id, chat_topic_id, board_link,
                       to_char(morning_time, 'HH24:MI') AS morning_time,
                       to_char(evening_time, 'HH24:MI') AS evening_time,
                       to_char(report_time, 'HH24:MI') AS report_time,
                       report_days, timezone, created_at, test_flag, questions_json
                FROM teams WHERE id = %s
                """,
                (team_id,),
            )
            return await cur.fetchone()

async def db_get_all_teams():
    """Получение всех команд"""
    pool = await get_pool()
    async with pool.connection() as conn:
        async with conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                """
                SELECT id, name, chat_id, chat_topic_id, board_link,
                       to_char(morning_time, 'HH24:MI') AS morning_time,
                       to_char(evening_time, 'HH24:MI') AS evening_time,
                       to_char(report_time, 'HH24:MI') AS report_time,
                       report_days, timezone, created_at, test_flag, questions_json
                FROM teams
                """
            )
            return await cur.fetchall()

async def db_get_team_employees(team_id):
    """Получение всех сотрудников команды (membership + базовые данные)"""
    return await db_get_team_members(team_id)

@db_retry(max_attempts=3)
async def db_update_employee_team(tg_id, team_id):
    """Обновление команды сотрудника"""
    pool = await get_pool()
    async with pool.connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute("UPDATE employees SET team_id = %s WHERE tg_id = %s", (team_id, tg_id))
        await conn.commit()

@db_retry(max_attempts=3)
async def db_update_team_field(team_id: int, field: str, value):
    """Обновление поля команды"""
    pool = await get_pool()
    async with pool.connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute(f"UPDATE teams SET {field} = %s WHERE id = %s", (value, team_id))
        await conn.commit()


# --- Новые функции для работы с членствами (user_team_memberships) ---

@db_retry(max_attempts=3)
async def db_add_membership(
    employee_tg_id: int,
    team_id: int,
    *,
    is_manager: bool = False,
    role: str | None = None,
    daily_time: str | None = None,
    gitverse_nickname: str | None = None,
    vacation_start: str | None = None,
    vacation_end: str | None = None,
) -> int:
    """Добавить связь сотрудник-команда с персонифицированными полями."""
    pool = await get_pool()
    async with pool.connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute(
                """
                INSERT INTO user_team_memberships (
                    employee_tg_id, team_id, is_manager, role, daily_time, gitverse_nickname, vacation_start, vacation_end
                ) VALUES (
                    %s, %s, %s, %s, COALESCE(%s, 'morning'), %s, %s, %s
                )
                ON CONFLICT (employee_tg_id, team_id) DO UPDATE
                SET is_manager = (user_team_memberships.is_manager OR EXCLUDED.is_manager),
                    role = COALESCE(EXCLUDED.role, user_team_memberships.role),
                    daily_time = COALESCE(EXCLUDED.daily_time, user_team_memberships.daily_time),
                    gitverse_nickname = COALESCE(EXCLUDED.gitverse_nickname, user_team_memberships.gitverse_nickname),
                    vacation_start = COALESCE(EXCLUDED.vacation_start, user_team_memberships.vacation_start),
                    vacation_end = COALESCE(EXCLUDED.vacation_end, user_team_memberships.vacation_end)
                RETURNING id
                """,
                (
                    employee_tg_id,
                    team_id,
                    is_manager,
                    role,
                    daily_time,
                    gitverse_nickname,
                    vacation_start,
                    vacation_end,
                ),
            )
            row = await cur.fetchone()
        await conn.commit()
        return int(row[0]) if row and row[0] is not None else 0


@db_retry(max_attempts=3)
async def db_remove_membership(employee_tg_id: int, team_id: int) -> None:
    """Удалить связь сотрудник-команда."""
    pool = await get_pool()
    async with pool.connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute(
                "DELETE FROM user_team_memberships WHERE employee_tg_id = %s AND team_id = %s",
                (employee_tg_id, team_id),
            )
        await conn.commit()


@db_retry(max_attempts=3)
async def db_update_membership_field(employee_tg_id: int, team_id: int, field: str, value) -> None:
    """Обновить конкретное поле membership."""
    pool = await get_pool()
    async with pool.connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute(
                f"UPDATE user_team_memberships SET {field} = %s WHERE employee_tg_id = %s AND team_id = %s",
                (value, employee_tg_id, team_id),
            )
        await conn.commit()


async def db_get_user_memberships(employee_tg_id: int):
    """Список членств пользователя с данными команды и полями membership."""
    pool = await get_pool()
    async with pool.connection() as conn:
        async with conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                """
                SELECT m.employee_tg_id, m.team_id, m.is_manager, m.role, m.daily_time, m.gitverse_nickname,
                       m.vacation_start, m.vacation_end,
                       t.name AS team_name,
                       t.chat_id, t.chat_topic_id, t.board_link,
                       to_char(t.morning_time, 'HH24:MI') AS morning_time,
                       to_char(t.evening_time, 'HH24:MI') AS evening_time,
                       to_char(t.report_time,  'HH24:MI') AS report_time,
                       t.report_days, t.timezone, t.id AS id
                FROM user_team_memberships m
                JOIN teams t ON t.id = m.team_id
                WHERE m.employee_tg_id = %s
                ORDER BY t.name ASC
                """,
                (employee_tg_id,),
            )
            return await cur.fetchall()


async def db_get_membership(employee_tg_id: int, team_id: int):
    """Получить одно членство пользователя в команде."""
    pool = await get_pool()
    async with pool.connection() as conn:
        async with conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                """
                SELECT employee_tg_id, team_id, is_manager, is_participant, role, daily_time, gitverse_nickname,
                       vacation_start, vacation_end
                FROM user_team_memberships
                WHERE employee_tg_id = %s AND team_id = %s
                """,
                (employee_tg_id, team_id),
            )
            return await cur.fetchone()


async def db_get_user_manager_teams(employee_tg_id: int):
    """Список команд, где пользователь является менеджером."""
    pool = await get_pool()
    async with pool.connection() as conn:
        async with conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                """
                SELECT t.id, t.name, t.chat_id, t.chat_topic_id, t.board_link,
                       to_char(t.morning_time, 'HH24:MI') AS morning_time,
                       to_char(t.evening_time, 'HH24:MI') AS evening_time,
                       to_char(t.report_time,  'HH24:MI') AS report_time,
                       t.report_days, t.timezone, t.created_at, t.test_flag
                FROM user_team_memberships m
                JOIN teams t ON t.id = m.team_id
                WHERE m.employee_tg_id = %s AND m.is_manager = TRUE
                ORDER BY t.name ASC
                """,
                (employee_tg_id,),
            )
            return await cur.fetchall()


async def db_get_team_members(team_id: int):
    """Получить список членов команды с их per-team полями из membership и базовыми данными пользователя."""
    pool = await get_pool()
    async with pool.connection() as conn:
        async with conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                """
                SELECT e.tg_id, e.username, e.full_name,
                       m.role AS role,
                       m.daily_time AS daily_time,
                       m.vacation_start, m.vacation_end,
                       m.is_manager,  m.is_participant,
                       m.gitverse_nickname AS gitverse_nickname
                FROM employees e
                LEFT JOIN user_team_memberships m ON e.tg_id = m.employee_tg_id AND m.team_id = %s
                WHERE m.team_id = %s
                ORDER BY e.full_name ASC
                """,
                (team_id, team_id),
            )
            return await cur.fetchall()


async def db_get_employees_for_daily_by_membership(time_str: str, team_id: int):
    """Получить TGID сотрудников команды по группе времени из membership."""
    pool = await get_pool()
    async with pool.connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute(
                "SELECT employee_tg_id FROM user_team_memberships WHERE team_id = %s AND daily_time = %s",
                (team_id, time_str),
            )
            rows = await cur.fetchall()
            return [row[0] for row in rows]


@db_retry(max_attempts=3)
async def db_add_report_with_team(
    tg_id: int,
    team_id: int,
    yesterday: str,
    today: str,
    problems: str,
    llm_questions: str | None = None,
) -> int:
    """Добавить отчёт, жёстко связывая его с командой."""
    pool = await get_pool()
    async with pool.connection() as conn:
        now_local = get_current_time()
        report_datetime = datetime.utcnow().strftime('%Y-%m-%d %H:%M:%S')
        async with conn.cursor() as cur:
            await cur.execute(
                """
                INSERT INTO reports (employee_tg_id, report_datetime, yesterday, today, problems, llm_questions, team_id)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                RETURNING id
                """,
                (tg_id, report_datetime, yesterday, today, problems, llm_questions, team_id),
            )
            row = await cur.fetchone()
        await conn.commit()
        logging.info(f"В БД добавлен отчет от пользователя {tg_id} для команды {team_id} в {now_local.strftime('%H:%M:%S')}")
        return int(row[0]) if row and row[0] is not None else 0


# --- Функции для работы с приглашениями ---
@db_retry(max_attempts=3)
async def db_create_invite(team_id, invite_code):
    """Создание приглашения в команду (одна ссылка на команду)"""
    pool = await get_pool()
    async with pool.connection() as conn:
        from datetime import datetime
        created_at = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        async with conn.cursor() as cur:
            await cur.execute(
                """
                INSERT INTO team_invites (team_id, invite_code, created_at, is_active)
                VALUES (%s, %s, %s, TRUE)
                ON CONFLICT (team_id) DO UPDATE
                SET invite_code = EXCLUDED.invite_code,
                    created_at = EXCLUDED.created_at,
                    is_active = TRUE
                """,
                (team_id, invite_code, created_at),
            )
        await conn.commit()

async def db_get_invite_by_code(invite_code):
    """Получение приглашения по коду"""
    pool = await get_pool()
    async with pool.connection() as conn:
        async with conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                "SELECT id, team_id, invite_code, created_at, is_active FROM team_invites WHERE invite_code = %s",
                (invite_code,),
            )
            return await cur.fetchone()

async def db_get_team_invite(team_id):
    """Получение приглашения команды (одна ссылка на команду)"""
    pool = await get_pool()
    async with pool.connection() as conn:
        async with conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                "SELECT id, invite_code, created_at, is_active FROM team_invites WHERE team_id = %s",
                (team_id,),
            )
            return await cur.fetchone()

@db_retry(max_attempts=3)
async def db_toggle_invite_status(team_id, is_active):
    """Активировать или деактивировать приглашение команды"""
    pool = await get_pool()
    async with pool.connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute("UPDATE team_invites SET is_active = %s WHERE team_id = %s", (is_active, team_id))
        await conn.commit()

# --- Функции для работы с настройками времени команды ---
async def db_get_team_time_settings(team_id: int):
    """Получение настроек времени команды"""
    pool = await get_pool()
    async with pool.connection() as conn:
        async with conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                """
                SELECT to_char(morning_time, 'HH24:MI') AS morning_time,
                       to_char(evening_time, 'HH24:MI') AS evening_time,
                       to_char(report_time, 'HH24:MI') AS report_time,
                       report_days
                FROM teams WHERE id = %s
                """,
                (team_id,),
            )
            return await cur.fetchone()

@db_retry(max_attempts=3)
async def db_update_team_time_settings(team_id: int, morning_time: str, evening_time: str, 
                                     report_time: str, report_days: str):
    """Обновление настроек времени команды"""
    pool = await get_pool()
    async with pool.connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute(
                """
                UPDATE teams SET 
                    morning_time = %s, evening_time = %s, report_time = %s, report_days = %s
                WHERE id = %s
                """,
                (morning_time, evening_time, report_time, report_days, team_id),
            )
        await conn.commit()

async def db_get_teams_by_time(time_type: str, time_value: str):
    """Получение команд по времени (для планировщика)"""
    pool = await get_pool()
    async with pool.connection() as conn:
        async with conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                f"""
                SELECT id, name, chat_id, chat_topic_id, report_days, questions_json
                FROM teams WHERE {time_type}_time = %s
                """,
                (time_value,),
            )
            return await cur.fetchall()

async def db_get_all_teams_with_times():
    """Получение всех команд с настройками времени"""
    pool = await get_pool()
    async with pool.connection() as conn:
        async with conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                """
                SELECT id, name, chat_id, chat_topic_id, board_link,
                       to_char(morning_time, 'HH24:MI') AS morning_time,
                       to_char(evening_time, 'HH24:MI') AS evening_time,
                       to_char(report_time, 'HH24:MI') AS report_time,
                       report_days, timezone, created_at, test_flag, questions_json
                FROM teams
                """
            )
            return await cur.fetchall()

# --- Функции для работы с вопросами команды ---
@db_retry(max_attempts=3)
async def migrate_add_questions_fields():
    """Миграция для добавления полей questions_json и answers_json"""
    pool = await get_pool()
    async with pool.connection() as conn:
        async with conn.cursor() as cur:
            # Добавляем колонки, если их нет 
            # Для teams: questions_json как JSONB
            await cur.execute("""
                DO $$
                BEGIN
                    IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name = 'teams' AND column_name = 'questions_json') THEN
                        ALTER TABLE teams ADD COLUMN questions_json JSONB DEFAULT '[]'::JSONB;
                    END IF;
                END $$;
            """)
            # Для reports: answers_json
            await cur.execute("""
                DO $$
                BEGIN
                    IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name = 'reports' AND column_name = 'answers_json') THEN
                        ALTER TABLE reports ADD COLUMN answers_json JSONB DEFAULT '{}'::JSONB;
                    END IF;
                END $$;
            """)

            # Заполняем дефолтными вопросами команды с пустым questions_json
            default_questions = json.dumps([
                {
                    "id": 1,
                    "text": "Вопрос с вариантами",
                    "field": "yesterday",
                    "time_variants": {"morning": " Что вы сделали вчера?", "evening": " Что вы сделали сегодня?"},
                    "board_related": False
                },
                {
                    "id": 2,
                    "text": "Вопрос с вариантами",
                    "field": "today",
                    "time_variants": {"morning": "Что вы планируете сделать сегодня?", "evening": "Что вы планируете сделать завтра?"},
                    "board_related": True
                },
                {
                    "id": 3,
                    "text": "Какие есть трудности или проблемы? (Если нет, напишите 'нет')",
                    "field": "problems",
                    "time_variants": {},
                    "board_related": False
                }
            ], ensure_ascii=False)

            # Обновляем команды, у которых questions_json пуст или NULL
            await cur.execute(
                """
                UPDATE teams 
                SET questions_json = %s 
                WHERE questions_json IS NULL OR questions_json = '[]'::jsonb
                """,
                (default_questions,)
            )

        await conn.commit()
    logging.info("Миграция questions_json и answers_json завершена")

async def db_get_team_questions(team_id: int) -> list:
    """Получить вопросы команды из БД"""
    pool = await get_pool()
    async with pool.connection() as conn:
        async with conn.cursor(row_factory=dict_row) as cur:
            await cur.execute("SELECT questions_json FROM teams WHERE id = %s", (team_id,))
            row = await cur.fetchone()
            return row['questions_json'] if row and row['questions_json'] else []

@db_retry(max_attempts=3)
async def db_update_team_questions(team_id: int, questions: list) -> bool:
    """Обновить вопросы команды в БД с валидацией структуры"""
    # Валидация структуры вопросов
    for q in questions:
        if not isinstance(q, dict):
            logging.error(f"Некорректный формат вопроса: {q}")
            return False
        if not all(key in q for key in ['id', 'text', 'field']):
            logging.error(f"Отсутствуют обязательные поля в вопросе: {q}")
            return False
        if not isinstance(q['id'], int):
            logging.error(f"Поле 'id' должно быть целым числом: {q}")
            return False
        if not isinstance(q['text'], str):
            logging.error(f"Поле 'text' должно быть строкой: {q}")
            return False
        if not isinstance(q['field'], str):
            logging.error(f"Поле 'field' должно быть строкой: {q}")
            return False
        if 'time_variants' in q and not isinstance(q['time_variants'], dict):
            logging.error(f"Поле 'time_variants' должно быть словарем: {q}")
            return False
        if 'board_related' in q and not isinstance(q['board_related'], bool):
            logging.error(f"Поле 'board_related' должно быть булевым: {q}")
            return False

    pool = await get_pool()
    async with pool.connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute(
                "UPDATE teams SET questions_json = %s WHERE id = %s",
                (json.dumps(questions, ensure_ascii=False), team_id)
            )
        await conn.commit()
    logging.info(f"Вопросы для команды {team_id} обновлены: {questions}")
    return True 

@db_retry(max_attempts=3)
async def db_update_membership_participation(tg_id: int, team_id: int) -> bool:
    """Переключает статус участия менеджера в опросах."""
    pool = await get_pool()
    async with pool.connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute("""
                UPDATE user_team_memberships 
                SET is_participant = NOT is_participant 
                WHERE employee_tg_id = %s AND team_id = %s AND is_manager = TRUE
                RETURNING is_participant
            """, (tg_id, team_id))
            row = await cur.fetchone()
            await conn.commit()
            return row[0] if row else False
# --- Функции для работы с кураторами ---

@db_retry(max_attempts=3)
async def db_is_curator(tg_id: int) -> bool:
    """Проверить, является ли пользователь куратором."""
    print("DB CHECK:", tg_id)
    pool = await get_pool()
    async with pool.connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute("SELECT 1 FROM curators WHERE tg_id = %s", (tg_id,))
            row = await cur.fetchone()
            return bool(row)

@db_retry(max_attempts=3)
async def db_add_curator(tg_id: int) -> None:
    """Добавить пользователя в список кураторов."""
    print("ADDING CURATOR:", tg_id)
    pool = await get_pool()
    async with pool.connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute(
                """
                INSERT INTO curators (tg_id)
                VALUES (%s)
                ON CONFLICT (tg_id) DO NOTHING
                """,
                (tg_id,),
            )
        await conn.commit()

@db_retry(max_attempts=3)
async def db_remove_curator(tg_id: int) -> None:
    """Удалить пользователя из списка кураторов."""
    pool = await get_pool()
    async with pool.connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute("DELETE FROM curators WHERE tg_id = %s", (tg_id,))
        await conn.commit()

@db_retry(max_attempts=3)
async def db_list_curators() -> list[int]:
    """Получить список TGID всех кураторов."""
    pool = await get_pool()
    async with pool.connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute("SELECT tg_id FROM curators ORDER BY added_at ASC")
            rows = await cur.fetchall()
            return [row[0] for row in rows]


# --- Миграция и функции для weekly_plans ---

@db_retry(max_attempts=3)
async def migrate_add_weekly_plans_table():
    """Миграция: создание таблицы weekly_plans без ограничений"""
    pool = await get_pool()
    async with pool.connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute("""
                CREATE TABLE IF NOT EXISTS public.weekly_plans (
                    id SERIAL PRIMARY KEY,
                    employee_tg_id BIGINT NOT NULL,
                    team_id INTEGER NOT NULL,
                    week_start_date DATE NOT NULL,
                    plan_text TEXT,
                    updated_at TIMESTAMP NOT NULL DEFAULT NOW()
                );
            """)
        await conn.commit()
    logging.info("Таблица weekly_plans создана или уже существует.")


@db_retry(max_attempts=3)
async def db_save_weekly_plan(employee_tg_id: int, team_id: int, week_start_date: str, plan_text: str):
    async with (await get_pool()).connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute("""
                INSERT INTO weekly_plans (employee_tg_id, team_id, week_start_date, plan_text)
                VALUES (%s, %s, %s, %s)
                ON CONFLICT (employee_tg_id, team_id, week_start_date)
                DO UPDATE SET plan_text = EXCLUDED.plan_text, updated_at = NOW()
            """, (employee_tg_id, team_id, week_start_date, plan_text))
        await conn.commit()

async def db_get_weekly_plan(employee_tg_id: int, week_start_date: str, team_id: int) -> dict | None:
    async with (await get_pool()).connection() as conn:
        async with conn.cursor(row_factory=dict_row) as cur:  # Добавляем row_factory=dict_row
            await cur.execute(
                "SELECT plan_text FROM weekly_plans WHERE employee_tg_id = %s AND week_start_date = %s AND team_id = %s",
                (employee_tg_id, week_start_date, team_id)
            )
            return await cur.fetchone()

@db_retry(max_attempts=3)
async def migrate_update_weekly_plans_constraint():
    """Миграция: обновление уникального ограничения в weekly_plans"""
    pool = await get_pool()
    async with pool.connection() as conn:
        async with conn.cursor() as cur:
            # Проверяем наличие старого ограничения unique_employee_week
            await cur.execute("""
                SELECT 1 FROM pg_constraint
                WHERE conname = 'unique_employee_week';
            """)
            old_constraint_exists = await cur.fetchone()

            # Проверяем наличие старого индекса idx_weekly_plans_employee_week
            await cur.execute("""
                SELECT 1 FROM pg_indexes
                WHERE indexname = 'idx_weekly_plans_employee_week';
            """)
            old_index_exists = await cur.fetchone()

            # Проверяем наличие нового ограничения unique_employee_team_week
            await cur.execute("""
                SELECT 1 FROM pg_constraint
                WHERE conname = 'unique_employee_team_week';
            """)
            new_constraint_exists = await cur.fetchone()

            # Удаляем старое ограничение, если оно существует
            if old_constraint_exists:
                await cur.execute("""
                    ALTER TABLE public.weekly_plans
                    DROP CONSTRAINT unique_employee_week;
                """)
                logging.info("Старое ограничение unique_employee_week удалено.")

            # Удаляем старый индекс, если он существует
            if old_index_exists:
                await cur.execute("""
                    DROP INDEX IF EXISTS idx_weekly_plans_employee_week;
                """)
                logging.info("Старый индекс idx_weekly_plans_employee_week удален.")

            # Добавляем новое ограничение, если его нет
            if not new_constraint_exists:
                await cur.execute("""
                    ALTER TABLE public.weekly_plans
                    ADD CONSTRAINT unique_employee_team_week
                    UNIQUE (employee_tg_id, team_id, week_start_date);
                """)
                logging.info("Уникальное ограничение unique_employee_team_week добавлено.")

            # Проверяем и добавляем новый индекс
            await cur.execute("""
                SELECT 1 FROM pg_indexes
                WHERE indexname = 'idx_weekly_plans_employee_team_week';
            """)
            new_index_exists = await cur.fetchone()
            if not new_index_exists:
                await cur.execute("""
                    CREATE UNIQUE INDEX idx_weekly_plans_employee_team_week
                    ON public.weekly_plans (employee_tg_id, team_id, week_start_date);
                """)
                logging.info("Уникальный индекс idx_weekly_plans_employee_team_week добавлен.")
            else:
                logging.info("Индекс idx_weekly_plans_employee_team_week уже существует.")
        await conn.commit()
    logging.info("Миграция unique_employee_team_week завершена.")


# --- Функции для работы с QA системами ---

@db_retry(max_attempts=3)
async def grant_qa_access(team_id: int, user_id: int) -> bool:
    """Включает QA доступ для сотрудника"""
    pool = await get_pool()
    async with pool.connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute(
                """
                INSERT INTO qa_permissions (employee_tg_id, team_id, has_qa_access)
                VALUES (%s, %s, TRUE)
                ON CONFLICT (employee_tg_id, team_id) 
                DO UPDATE SET has_qa_access = TRUE
                """,
                (user_id, team_id)
            )
        await conn.commit()
    return True


@db_retry(max_attempts=3)
async def revoke_qa_access(team_id: int, user_id: int) -> bool:
    """Отключает QA доступ для сотрудника"""
    pool = await get_pool()
    async with pool.connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute(
                "UPDATE qa_permissions SET has_qa_access = FALSE WHERE employee_tg_id = %s AND team_id = %s",
                (user_id, team_id)
            )
        await conn.commit()
    return True


async def is_qa_enabled(team_id: int, user_id: int) -> bool:
    """Проверяет, есть ли у сотрудника доступ к QA"""
    pool = await get_pool()
    async with pool.connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute(
                "SELECT 1 FROM qa_permissions WHERE employee_tg_id = %s AND team_id = %s AND has_qa_access = TRUE",
                (user_id, team_id)
            )
            row = await cur.fetchone()
            return bool(row)


@db_retry(max_attempts=3)
async def save_bug_report(qa_id: int, target_id: int, team_id: int, description: str, commit_link: str = None) -> int:
    """Сохраняет новый отчёт об ошибке в БД"""
    # Добавляем логирование для отладки
    logging.info(f"Попытка сохранить QA отчёт: qa_id={qa_id}, target_id={target_id}, team_id={team_id}")
    
    # Проверяем, что оба пользователя существуют в БД
    pool = await get_pool()
    async with pool.connection() as conn:
        async with conn.cursor() as cur:
            # Проверяем существование QA
            await cur.execute("SELECT 1 FROM employees WHERE tg_id = %s", (qa_id,))
            if not await cur.fetchone():
                logging.error(f"QA с tg_id={qa_id} не найден в базе данных")
                raise ValueError(f"QA с ID {qa_id} не найден в базе данных")
            
            # Проверяем существование target
            await cur.execute("SELECT 1 FROM employees WHERE tg_id = %s", (target_id,))
            if not await cur.fetchone():
                logging.error(f"Разработчик с tg_id={target_id} не найден в базе данных")
                raise ValueError(f"Разработчик с ID {target_id} не найден в базе данных")
            
            # Проверяем членство в команде
            await cur.execute(
                "SELECT 1 FROM user_team_memberships WHERE employee_tg_id = %s AND team_id = %s",
                (qa_id, team_id)
            )
            if not await cur.fetchone():
                logging.error(f"QA {qa_id} не является членом команды {team_id}")
                raise ValueError(f"QA не является членом команды {team_id}")
            
            await cur.execute(
                "SELECT 1 FROM user_team_memberships WHERE employee_tg_id = %s AND team_id = %s",
                (target_id, team_id)
            )
            if not await cur.fetchone():
                logging.error(f"Разработчик {target_id} не является членом команды {team_id}")
                raise ValueError(f"Разработчик не является членом команды {team_id}")
    
    # Если все проверки пройдены, сохраняем отчёт
    async with pool.connection() as conn:
        async with conn.cursor() as cur:
            try:
                await cur.execute(
                    """
                    INSERT INTO qa_bug_reports (reporter_tg_id, assignee_tg_id, team_id, report_text, commit_link, status, created_at)
                    VALUES (%s, %s, %s, %s, %s, 'открыт', NOW())
                    RETURNING id
                    """,
                    (qa_id, target_id, team_id, description, commit_link)
                )
                row = await cur.fetchone()
                report_id = row[0] if row else 0
                
                await conn.commit()
                logging.info(f"QA отчёт успешно сохранён с ID={report_id}")
                return report_id
            except Exception as e:
                logging.error(f"Ошибка при сохранении QA отчёта: {e}")
                await conn.rollback()
                raise


async def get_bug_reports_for_user(user_id: int, team_id: int, status: str = None) -> list:
    """Получает все отчёты об ошибках для конкретного разработчика"""
    logging.info(f"Запрос QA отчётов для user_id={user_id}, team_id={team_id}, status={status}")
    
    pool = await get_pool()
    async with pool.connection() as conn:
        async with conn.cursor(row_factory=dict_row) as cur:
            try:
                if status:
                    await cur.execute(
                        """
                        SELECT 
                            qbr.id, 
                            qbr.reporter_tg_id, 
                            qbr.assignee_tg_id,
                            qbr.report_text, 
                            qbr.commit_link, 
                            qbr.status, 
                            qbr.developer_response, 
                            qbr.created_at, 
                            qbr.resolved_at,
                            e.full_name as reporter_name,
                            e.username as reporter_username
                        FROM qa_bug_reports qbr
                        LEFT JOIN employees e ON qbr.reporter_tg_id = e.tg_id
                        WHERE qbr.assignee_tg_id = %s AND qbr.team_id = %s AND qbr.status = %s
                        ORDER BY qbr.created_at DESC
                        """,
                        (user_id, team_id, status)
                    )
                else:
                    await cur.execute(
                        """
                        SELECT 
                            qbr.id, 
                            qbr.reporter_tg_id, 
                            qbr.assignee_tg_id,
                            qbr.report_text, 
                            qbr.commit_link, 
                            qbr.status, 
                            qbr.developer_response, 
                            qbr.created_at, 
                            qbr.resolved_at,
                            e.full_name as reporter_name,
                            e.username as reporter_username
                        FROM qa_bug_reports qbr
                        LEFT JOIN employees e ON qbr.reporter_tg_id = e.tg_id
                        WHERE qbr.assignee_tg_id = %s AND qbr.team_id = %s
                        ORDER BY qbr.created_at DESC
                        """,
                        (user_id, team_id)
                    )
                
                results = await cur.fetchall()
                logging.info(f"Найдено {len(results)} QA отчётов для user_id={user_id}")
                return results
            except Exception as e:
                logging.error(f"Ошибка при получении QA отчётов: {e}")
                return []


@db_retry(max_attempts=3)
async def update_report_status(report_id: int, status: str, answer_text: str = None) -> bool:
    """Обновить статус отчёта и СОХРАНИТЬ ответ разработчика"""
    logging.info(f"Обновление QA-отчёта {report_id}: статус='{status}', ответ={answer_text[:50] if answer_text else 'нет'}...")
    
    pool = await get_pool()
    async with pool.connection() as conn:
        async with conn.cursor() as cur:
            # КРИТИЧНО: Обновляем И статус, И ответ разработчика
            if status == "исправлен":
                # Если исправлен - устанавливаем resolved_at
                await cur.execute(
                    """
                    UPDATE qa_bug_reports
                    SET status = %s, 
                        developer_response = %s,
                        resolved_at = NOW()
                    WHERE id = %s
                    RETURNING id
                    """,
                    (status, answer_text, report_id)
                )
            else:
                # Для остальных статусов - только обновляем статус и ответ
                await cur.execute(
                    """
                    UPDATE qa_bug_reports
                    SET status = %s,
                        developer_response = %s
                    WHERE id = %s
                    RETURNING id
                    """,
                    (status, answer_text, report_id)
                )
            
            row = await cur.fetchone()
            if not row:
                logging.error(f"QA-отчёт с ID {report_id} не найден при обновлении")
                return False
        
        await conn.commit()
    
    logging.info(f"✅ QA-отчёт {report_id} успешно обновлён: статус={status}, ответ сохранён")
    return True


async def get_qa_report_with_response(report_id: int) -> dict | None:
    """Получить QA отчёт с ответом разработчика"""
    pool = await get_pool()
    async with pool.connection() as conn:
        async with conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                """
                SELECT 
                    qbr.id,
                    qbr.reporter_tg_id,
                    qbr.assignee_tg_id,
                    qbr.team_id,
                    qbr.report_text,
                    qbr.commit_link,
                    qbr.status,
                    qbr.developer_response,
                    qbr.created_at,
                    qbr.resolved_at,
                    e1.full_name as reporter_name,
                    e2.full_name as developer_name
                FROM qa_bug_reports qbr
                LEFT JOIN employees e1 ON qbr.reporter_tg_id = e1.tg_id
                LEFT JOIN employees e2 ON qbr.assignee_tg_id = e2.tg_id
                WHERE qbr.id = %s
                """,
                (report_id,)
            )
            return await cur.fetchone()    


async def get_team_qa_members(team_id: int) -> list:
    """Получает список всех QA с доступом в команде"""
    pool = await get_pool()
    async with pool.connection() as conn:
        async with conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                """
                SELECT e.tg_id, e.full_name, e.username, m.role
                FROM qa_permissions qp
                JOIN employees e ON qp.employee_tg_id = e.tg_id
                LEFT JOIN user_team_memberships m ON m.employee_tg_id = e.tg_id AND m.team_id = %s
                WHERE qp.team_id = %s AND qp.has_qa_access = TRUE
                ORDER BY e.full_name ASC
                """,
                (team_id, team_id)
            )
            return await cur.fetchall()


async def get_qa_reports_by_qa(qa_id: int, team_id: int) -> list:
    """Получает все отчёты которые отправил конкретный QA"""
    pool = await get_pool()
    async with pool.connection() as conn:
        async with conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                """
                SELECT id, assignee_tg_id, report_text, commit_link, status, developer_response, created_at, resolved_at
                FROM qa_bug_reports 
                WHERE reporter_tg_id = %s AND team_id = %s
                ORDER BY created_at DESC
                """,
                (qa_id, team_id)
            )
            return await cur.fetchall()


async def validate_same_team(qa_id: int, target_id: int, team_id: int) -> bool:
    """Проверяет что QA и разработчик в одной команде"""
    pool = await get_pool()
    async with pool.connection() as conn:
        async with conn.cursor() as cur:
            try:
                await cur.execute(
                    """
                    SELECT 1 
                    FROM user_team_memberships utm1
                    INNER JOIN user_team_memberships utm2 
                        ON utm1.team_id = utm2.team_id
                    WHERE utm1.employee_tg_id = %s 
                        AND utm2.employee_tg_id = %s 
                        AND utm1.team_id = %s
                    """,
                    (qa_id, target_id, team_id)
                )
                row = await cur.fetchone()
                result = bool(row)
                logging.info(f"Проверка членства в команде: qa_id={qa_id}, target_id={target_id}, team_id={team_id}, result={result}")
                return result
            except Exception as e:
                logging.error(f"Ошибка при проверке членства в команде: {e}")
                return False

async def get_open_reports_for_daily(user_id: int, team_id: int) -> list:
    """Получает только ОТКРЫТЫЕ отчёты для дейли вопросов"""
    logging.info(f"Запрос открытых QA отчётов для user_id={user_id}, team_id={team_id}")
    
    pool = await get_pool()
    async with pool.connection() as conn:
        async with conn.cursor(row_factory=dict_row) as cur:
            try:
                await cur.execute(
                    """
                    SELECT 
                        qbr.id, 
                        qbr.reporter_tg_id, 
                        qbr.report_text, 
                        qbr.commit_link,
                        e.full_name as reporter_name
                    FROM qa_bug_reports qbr
                    LEFT JOIN employees e ON qbr.reporter_tg_id = e.tg_id
                    WHERE qbr.assignee_tg_id = %s AND qbr.team_id = %s AND qbr.status = 'открыт'
                    ORDER BY qbr.created_at ASC
                    """,
                    (user_id, team_id)
                )
                
                results = await cur.fetchall()
                logging.info(f"Найдено {len(results)} открытых QA отчётов")
                return results
            except Exception as e:
                logging.error(f"Ошибка при получении открытых QA отчётов: {e}")
                return []


@db_retry(max_attempts=3)
async def enable_sec_persona(
        team_id: int,
        risk_threshold: str = 'medium',
        notify_security_role_only: bool = True,
        llm_enabled: bool = True
) -> bool:
    """Включает ИБ-персону и сохраняет настройки для команды."""
    pool = await get_pool()
    async with pool.connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute(
                """
                INSERT INTO sec_persona_settings 
                (team_id, enabled, risk_threshold, notify_security_role_only, llm_enabled, updated_at)
                VALUES (%s, TRUE, %s, %s, %s, NOW())
                ON CONFLICT (team_id) DO UPDATE
                SET enabled = TRUE,
                    risk_threshold = EXCLUDED.risk_threshold,
                    notify_security_role_only = EXCLUDED.notify_security_role_only,
                    llm_enabled = EXCLUDED.llm_enabled,
                    updated_at = NOW()
                """,
                (team_id, risk_threshold, notify_security_role_only, llm_enabled)
            )
        await conn.commit()
    logging.info(f"ИБ-персона включена для команды {team_id}")
    return True


@db_retry(max_attempts=3)
async def disable_sec_persona(team_id: int) -> bool:
    """Выключает ИБ-персону для команды."""
    pool = await get_pool()
    async with pool.connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute(
                "UPDATE sec_persona_settings SET enabled = FALSE, updated_at = NOW() WHERE team_id = %s",
                (team_id,)
            )
        await conn.commit()
    logging.info(f"ИБ-персона выключена для команды {team_id}")
    return True


async def get_sec_persona_settings(team_id: int) -> dict | None:
    """Читает настройки ИБ-персоны для команды."""
    pool = await get_pool()
    async with pool.connection() as conn:
        async with conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                """
                SELECT team_id, enabled, risk_threshold, notify_security_role_only, llm_enabled,
                       created_at, updated_at
                FROM sec_persona_settings
                WHERE team_id = %s
                """,
                (team_id,)
            )
            return await cur.fetchone()


@db_retry(max_attempts=3)
async def create_sec_incident(
        team_id: int,
        employee_tg_id: int,
        source_report_id: int | None,
        source_type: str,
        risk_level: str,
        title: str,
        description: str | None = None,
        recommended_action: str | None = None
) -> int:
    """Создаёт новый ИБ-инцидент."""
    pool = await get_pool()
    async with pool.connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute(
                """
                INSERT INTO sec_incidents 
                (team_id, employee_tg_id, source_report_id, source_type, 
                 risk_level, title, description, recommended_action)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id
                """,
                (team_id, employee_tg_id, source_report_id, source_type,
                 risk_level, title, description, recommended_action)
            )
            row = await cur.fetchone()

            # Создаём автоматическую запись о создании
            if row and row[0]:
                await cur.execute(
                    """
                    INSERT INTO sec_incident_actions 
                    (incident_id, actor_tg_id, action_type, new_status, comment_text)
                    VALUES (%s, %s, 'auto_generated', 'open', 'Инцидент создан автоматически ИБ-персоной')
                    """,
                    (row[0], employee_tg_id)
                )

        await conn.commit()

    incident_id = row[0] if row and row[0] else 0
    logging.info(f"Создан ИБ-инцидент {incident_id} для сотрудника {employee_tg_id} в команде {team_id}")
    return incident_id


async def get_sec_incidents_for_team(
        team_id: int,
        status: str | None = None,
        min_risk: str | None = None
) -> list:
    """Получает ИБ-инциденты команды с фильтрацией."""
    pool = await get_pool()
    async with pool.connection() as conn:
        async with conn.cursor(row_factory=dict_row) as cur:
            query = """
                SELECT si.*, e.full_name as employee_name, e.username as employee_username
                FROM sec_incidents si
                JOIN employees e ON si.employee_tg_id = e.tg_id
                WHERE si.team_id = %s
            """
            params = [team_id]

            if status:
                query += " AND si.status = %s"
                params.append(status)

            # Фильтр по минимальному уровню риска
            risk_ranks = {'low': 1, 'medium': 2, 'high': 3, 'critical': 4}
            if min_risk and min_risk in risk_ranks:
                # Собираем уровни риска >= min_risk
                valid_risks = [risk for risk, rank in risk_ranks.items() if rank >= risk_ranks[min_risk]]
                if valid_risks:
                    placeholders = ', '.join(['%s'] * len(valid_risks))
                    query += f" AND si.risk_level IN ({placeholders})"
                    params.extend(valid_risks)

            query += " ORDER BY si.risk_level DESC, si.created_at DESC"
            await cur.execute(query, params)
            return await cur.fetchall()


async def get_sec_incidents_for_employee(
        team_id: int,
        employee_tg_id: int,
        status: str | None = None
) -> list:
    """Получает ИБ-инциденты конкретного разработчика."""
    pool = await get_pool()
    async with pool.connection() as conn:
        async with conn.cursor(row_factory=dict_row) as cur:
            if status:
                await cur.execute(
                    """
                    SELECT si.*, e.full_name as employee_name, e.username as employee_username
                    FROM sec_incidents si
                    JOIN employees e ON si.employee_tg_id = e.tg_id
                    WHERE si.team_id = %s AND si.employee_tg_id = %s AND si.status = %s
                    ORDER BY si.risk_level DESC, si.created_at DESC
                    """,
                    (team_id, employee_tg_id, status)
                )
            else:
                await cur.execute(
                    """
                    SELECT si.*, e.full_name as employee_name, e.username as employee_username
                    FROM sec_incidents si
                    JOIN employees e ON si.employee_tg_id = e.tg_id
                    WHERE si.team_id = %s AND si.employee_tg_id = %s
                    ORDER BY si.risk_level DESC, si.created_at DESC
                    """,
                    (team_id, employee_tg_id)
                )
            return await cur.fetchall()


@db_retry(max_attempts=3)
async def update_sec_incident_status(
        incident_id: int,
        new_status: str,
        actor_tg_id: int,
        comment_text: str | None = None
) -> bool:
    """Обновляет статус ИБ-инцидента и создаёт запись в истории."""
    pool = await get_pool()
    async with pool.connection() as conn:
        async with conn.cursor() as cur:
            # Получаем текущий статус
            await cur.execute(
                "SELECT status FROM sec_incidents WHERE id = %s",
                (incident_id,)
            )
            row = await cur.fetchone()
            if not row:
                return False

            old_status = row[0]

            # Обновляем инцидент
            update_query = """
                UPDATE sec_incidents 
                SET status = %s, updated_at = NOW()
            """
            update_params = [new_status]

            if new_status in ('resolved', 'false_positive'):
                update_query += ", resolved_at = NOW(), resolved_by_tg_id = %s"
                update_params.append(actor_tg_id)

            update_query += " WHERE id = %s"
            update_params.append(incident_id)

            await cur.execute(update_query, tuple(update_params))

            # Создаём запись в истории действий
            await cur.execute(
                """
                INSERT INTO sec_incident_actions 
                (incident_id, actor_tg_id, action_type, old_status, new_status, comment_text)
                VALUES (%s, %s, 'status_change', %s, %s, %s)
                """,
                (incident_id, actor_tg_id, old_status, new_status, comment_text)
            )

        await conn.commit()

    logging.info(f"Статус инцидента {incident_id} изменён с '{old_status}' на '{new_status}'")
    return True


@db_retry(max_attempts=3)
async def add_sec_incident_comment(
        incident_id: int,
        actor_tg_id: int,
        comment_text: str
) -> bool:
    """Добавляет комментарий к ИБ-инциденту."""
    pool = await get_pool()
    async with pool.connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute(
                """
                INSERT INTO sec_incident_actions 
                (incident_id, actor_tg_id, action_type, comment_text)
                VALUES (%s, %s, 'comment', %s)
                """,
                (incident_id, actor_tg_id, comment_text)
            )
        await conn.commit()

    logging.info(f"Добавлен комментарий к инциденту {incident_id}")
    return True


async def get_open_critical_incidents_for_team(team_id: int) -> list:
    """Получает только открытые критические инциденты (high и critical)."""
    pool = await get_pool()
    async with pool.connection() as conn:
        async with conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                """
                SELECT si.*, e.full_name as employee_name, e.username as employee_username
                FROM sec_incidents si
                JOIN employees e ON si.employee_tg_id = e.tg_id
                WHERE si.team_id = %s 
                AND si.status IN ('open', 'in_progress')
                AND si.risk_level IN ('high', 'critical')
                ORDER BY si.risk_level DESC, si.created_at DESC
                """,
                (team_id,)
            )
            return await cur.fetchall()


async def get_sec_incidents_summary_for_report(team_id: int, report_date: str) -> dict:
    """Возвращает статистику ИБ-инцидентов для отчёта."""
    pool = await get_pool()
    async with pool.connection() as conn:
        async with conn.cursor(row_factory=dict_row) as cur:
            # Считаем инциденты по статусам и уровням риска
            await cur.execute(
                """
                SELECT 
                    status,
                    risk_level,
                    COUNT(*) as count
                FROM sec_incidents
                WHERE team_id = %s 
                AND DATE(created_at) <= %s
                GROUP BY status, risk_level
                ORDER BY status, risk_level
                """,
                (team_id, report_date)
            )
            rows = await cur.fetchall()

            # Формируем структурированный результат
            summary = {
                'open': {'low': 0, 'medium': 0, 'high': 0, 'critical': 0},
                'in_progress': {'low': 0, 'medium': 0, 'high': 0, 'critical': 0},
                'resolved': {'low': 0, 'medium': 0, 'high': 0, 'critical': 0},
                'false_positive': {'low': 0, 'medium': 0, 'high': 0, 'critical': 0},
                'total_by_risk': {'low': 0, 'medium': 0, 'high': 0, 'critical': 0},
                'total': 0
            }

            for row in rows:
                status = row['status']
                risk_level = row['risk_level']
                count = row['count']

                if status in summary and risk_level in summary[status]:
                    summary[status][risk_level] = count
                    summary['total_by_risk'][risk_level] += count
                    summary['total'] += count

            # Получаем последние 5 открытых инцидентов для отчёта
            await cur.execute(
                """
                SELECT si.id, si.title, si.risk_level, si.description,
                       e.full_name as employee_name,
                       DATE(si.created_at) as created_date
                FROM sec_incidents si
                JOIN employees e ON si.employee_tg_id = e.tg_id
                WHERE si.team_id = %s 
                AND si.status IN ('open', 'in_progress')
                AND DATE(si.created_at) <= %s
                ORDER BY si.risk_level DESC, si.created_at DESC
                LIMIT 5
                """,
                (team_id, report_date)
            )
            summary['recent_open_incidents'] = await cur.fetchall()

            # Получаем статистику разрешения за период
            await cur.execute(
                """
                SELECT 
                    COUNT(*) as resolved_count,
                    AVG(EXTRACT(EPOCH FROM (resolved_at - created_at))/86400) as avg_resolution_days
                FROM sec_incidents
                WHERE team_id = %s 
                AND status = 'resolved'
                AND DATE(resolved_at) >= %s::date - INTERVAL '30 days'
                """,
                (team_id, report_date)
            )
            resolution_stats = await cur.fetchone()
            summary['resolution_stats'] = resolution_stats or {'resolved_count': 0, 'avg_resolution_days': 0}

            return summary


# --- Функции для работы с ИБ-персоной (добавить в существующий файл) ---

@db_retry(max_attempts=3)
async def update_sec_persona_settings(
        team_id: int,
        risk_threshold: str = None,
        notify_security_role_only: bool = None,
        llm_enabled: bool = None
) -> bool:
    """Обновляет настройки ИБ-персоны для команды."""
    pool = await get_pool()
    async with pool.connection() as conn:
        # Собираем только те поля, которые нужно обновить
        updates = []
        params = []

        if risk_threshold is not None:
            updates.append("risk_threshold = %s")
            params.append(risk_threshold)

        if notify_security_role_only is not None:
            updates.append("notify_security_role_only = %s")
            params.append(notify_security_role_only)

        if llm_enabled is not None:
            updates.append("llm_enabled = %s")
            params.append(llm_enabled)

        if not updates:
            return True  # Нечего обновлять

        updates.append("updated_at = NOW()")
        params.append(team_id)

        query = f"""
            UPDATE sec_persona_settings 
            SET {', '.join(updates)}
            WHERE team_id = %s
        """

        async with conn.cursor() as cur:
            await cur.execute(query, tuple(params))
        await conn.commit()

    logging.info(f"Настройки ИБ-персоны обновлены для команды {team_id}")
    return True


async def get_sec_incident_by_id(incident_id: int) -> dict | None:
    """Получает ИБ-инцидент по ID."""
    pool = await get_pool()
    async with pool.connection() as conn:
        async with conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                """
                SELECT si.*, e.full_name as employee_name, e.username as employee_username
                FROM sec_incidents si
                JOIN employees e ON si.employee_tg_id = e.tg_id
                WHERE si.id = %s
                """,
                (incident_id,)
            )
            return await cur.fetchone()


async def get_sec_incident_actions(incident_id: int) -> list:
    """Получает историю действий по ИБ-инциденту."""
    pool = await get_pool()
    async with pool.connection() as conn:
        async with conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                """
                SELECT sia.*, e.full_name as actor_name
                FROM sec_incident_actions sia
                LEFT JOIN employees e ON sia.actor_tg_id = e.tg_id
                WHERE sia.incident_id = %s
                ORDER BY sia.created_at DESC
                """,
                (incident_id,)
            )
            return await cur.fetchall()
        
def validate_answers_json(answers_json) -> dict:
    """Валидация и нормализация answers_json"""
    if answers_json is None:
        return {}
    
    if isinstance(answers_json, dict):
        return answers_json
    
    if isinstance(answers_json, str):
        try:
            parsed = json.loads(answers_json)
            if isinstance(parsed, dict):
                return parsed
            logging.error(f"answers_json после парсинга не словарь: {type(parsed)}")
            return {}
        except json.JSONDecodeError as e:
            logging.error(f"Ошибка парсинга answers_json: {e}")
            return {}
    
    logging.error(f"Неожиданный тип answers_json: {type(answers_json)}")
    return {}