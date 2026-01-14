from aiogram.fsm.state import State, StatesGroup


# --- Классы для состояний FSM (Finite State Machine) ---
class Registration(StatesGroup):
    waiting_for_name = State()
    waiting_for_role = State()
    waiting_for_time = State()
    waiting_for_gitverse_nickname = State()


class DailyPoll(StatesGroup):
    waiting_for_answer = State()  # Ожидание ответа на текущий вопрос (новое состояние для динамических вопросов)
    waiting_for_llm_answer = State()  # Ожидание ответа на уточняющий вопрос от LLM (оставляем для совместимости)
    confirming_answer = State()
    
class ChangeData(StatesGroup):
    choosing_field = State()
    entering_new_value = State()


class Vacation(StatesGroup):
    waiting_for_start = State()
    waiting_for_end = State()


class ManualPoll(StatesGroup):
    waiting_for_confirmation = State()


class TeamRegistration(StatesGroup):
    choosing_action = State()
    waiting_for_team_name = State()
    waiting_for_timezone = State()
    waiting_for_chat_choice = State()
    waiting_for_chat_id = State()
    waiting_for_chat_topic = State()
    waiting_for_board_link = State()
    waiting_for_role = State()
    waiting_for_time = State()


class TeamEdit(StatesGroup):
    choosing_field = State()
    waiting_for_new_team_name = State()
    waiting_for_new_chat_id = State()
    waiting_for_new_chat_topic = State()
    waiting_for_new_board_link = State()
    waiting_for_timezone = State()


class TeamTimeSettings(StatesGroup):
    choosing_time_type = State()  # дейли или отчеты
    choosing_morning_time = State()  # выбор времени утреннего опроса
    choosing_evening_time = State()  # выбор времени вечернего опроса
    choosing_report_time = State()  # выбор времени отчетов
    choosing_report_days = State()  # выбор дней для отчетов
    confirming_settings = State()  # подтверждение настроек

# Тест для вопросов команды
class TeamQuestionsEdit(StatesGroup):
    choosing_action = State()
    waiting_for_question_type = State()  # Новое: выбор типа вопроса (общий или с вариациями)
    waiting_for_text = State()
    waiting_for_field = State()
    waiting_for_variants = State()
    waiting_for_board_related = State()
    waiting_for_morning_variant = State()
    waiting_for_evening_variant = State()
    waiting_for_edit_choice = State()
    waiting_for_edit_text = State()
    waiting_for_edit_field = State()
    waiting_for_edit_variants = State()
    waiting_for_edit_board_related = State()
    waiting_for_answer = State()  # Ожидание ответа на текущий вопрос
    waiting_for_llm_answer = State()  # Ожидание ответа на уточняющий вопрос от LLM

class WeeklyPlan(StatesGroup):
    waiting_for_plan = State()
    confirming_plan = State()


class QAMenu(StatesGroup):
    choosing_action = State()  # Главное меню QA: "Отправить отчёт" / "Мои отчёты" / "Назад"
    choosing_target_employee = State()  # Выбор сотрудника, кому отправить отчёт
    writing_bug_report = State()  # Ввод текста описания бага
    confirming_report = State()  # Превью и подтверждение отправки


class ManagerQASettings(StatesGroup):
    viewing_team_members = State()  # Список членов команды
    selecting_member = State()  # Выбор конкретного участника → показ статуса доступа
    choosing_action = State()  # Выбор действия: "Включить QA-доступ" / "Отключить QA-доступ"
    confirming_action = State()  # Подтверждение действия ("Ты уверен?")
    choosing_member = State()


class DailyPollQA(StatesGroup):
    qa_testing_question = State()  # Вопрос: «Нашёл ли ты ошибки во время тестирования?»
    qa_answer = State()  # Ответ разработчика на вопрос от QA
    confirming_qa_fix = State()  # Уточняющий вопрос: «Ты исправил ошибку?»

# --- Классы для ИБ-персоны ---
class SecPersonaMenu(StatesGroup):
    """Управление ИБ-персоной с точки зрения ИБ-специалиста/PM"""
    choosing_action = State()  # меню "Просмотр инцидентов / Настройки ИБ / Назад"
    filtering_incidents = State()  # выбор фильтров (статус, риск)
    viewing_incident_detail = State()  # просмотр конкретного инцидента
    adding_incident_comment = State()  # ввод комментария по инциденту


class SecPersonaSettingsFSM(StatesGroup):
    """Управление настройками ИБ-персоны для команды (PM)"""
    viewing_settings = State()  # просмотр текущих настроек
    choosing_setting_to_change = State()  # выбор "Порог риска / Кому слать уведомления / Включить LLM"
    changing_risk_threshold = State()  # ввод/выбор уровня риска
    changing_notify_mode = State()  # выбор режима "только ИБ-роли / PM+ИБ"
    changing_llm_mode = State()  # включение/выключение LLM-анализа


class SecIncidentFollowup(StatesGroup):
    """Дополнительные вопросы по ИБ при дейли/еженедельных планах"""
    waiting_for_security_answer = State()  # бот задал уточняющий ИБ-вопрос разработчику
    confirming_security_closure = State()  # бот уточняет: "Риск закрыт? Что конкретно сделано?"
    waiting_for_incident_comment = State()