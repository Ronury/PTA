from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from bot.config import EVENING_DB_VALUE, MORNING_DB_VALUE

import logging

def daily_time_keyboard(team_settings=None, include_back: bool = False):
    """Клавиатура для выбора времени дейли с настройками команды
    
    Args:
        team_settings: словарь настроек команды для отображения времени
        include_back: добавлять ли кнопку «Назад» (для флоу изменения настроек сотрудника)
    """
    from bot.config import EVENING_DISPLAY, MORNING_DISPLAY

    # Используем время команды, если доступно, иначе используем значения по умолчанию
    if team_settings:
        morning_time = team_settings['morning_time']
        evening_time = team_settings['evening_time']
        tz_label = 'ЕКБ'
        try:
            tz_value = team_settings['timezone']
            if tz_value == 'Europe/Moscow':
                tz_label = 'МСК'
        except Exception:
            pass
    else:
        morning_time = MORNING_DISPLAY
        evening_time = EVENING_DISPLAY
        tz_label = 'ЕКБ'
    
    buttons = [
        [InlineKeyboardButton(text=f"🌅 Утреннее дейли ({morning_time} {tz_label})",
                                      callback_data=f"set_time_{MORNING_DB_VALUE}")],
        [InlineKeyboardButton(text=f"🌆 Вечернее дейли ({evening_time} {tz_label})",
                                      callback_data=f"set_time_{EVENING_DB_VALUE}")]
    ]
    if include_back:
        buttons.append([InlineKeyboardButton(text="⬅️ Назад", callback_data="cancel_action")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def timezone_selection_keyboard():
    """Клавиатура выбора часового пояса команды"""
    buttons = [
        [InlineKeyboardButton(text="МСК (Europe/Moscow)", callback_data="set_timezone_msk")],
        [InlineKeyboardButton(text="ЕКБ (Asia/Yekaterinburg)", callback_data="set_timezone_ekb")]
    ]
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def role_selection_keyboard(include_back: bool = False):
    """Клавиатура для выбора роли в 2 столбца
    
    Args:
        include_back: добавлять ли кнопку «Назад» (для флоу изменения настроек сотрудника)
    """
    buttons = [
        [
            InlineKeyboardButton(text="👨‍💻 Разработчик", callback_data="set_role_Разработчик"),
            InlineKeyboardButton(text="🎨 Дизайнер", callback_data="set_role_Дизайнер")
        ],
        [
            InlineKeyboardButton(text="📊 Аналитик", callback_data="set_role_Аналитик"),
            InlineKeyboardButton(text="🧪 Тестировщик", callback_data="set_role_Тестировщик")
        ],
        [
            InlineKeyboardButton(text="📈 Product Manager", callback_data="set_role_Product Manager"),
            InlineKeyboardButton(text="🔧 DevOps", callback_data="set_role_DevOps")
        ],
        [
            InlineKeyboardButton(text="📊 Data Scientist", callback_data="set_role_Data Scientist"),
            InlineKeyboardButton(text="🔒 Специалист по безопасности", callback_data="set_role_Специалист по безопасности")
        ]
    ]
    if include_back:
        buttons.append([InlineKeyboardButton(text="⬅️ Назад", callback_data="cancel_action")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def team_time_settings_keyboard():
    """Клавиатура настроек времени команды - в несколько столбцов"""
    buttons = [
        [
            InlineKeyboardButton(text="🌅 Утренний опрос", callback_data="team_time_morning"),
            InlineKeyboardButton(text="🌆 Вечерний опрос", callback_data="team_time_evening")
        ],
        [
            InlineKeyboardButton(text="📊 Время отчетов", callback_data="team_time_report"),
            InlineKeyboardButton(text="📅 Дни недели", callback_data="team_time_days")
        ],
        [InlineKeyboardButton(text="⬅️ Назад", callback_data="cancel_team_edit_action")]
    ]
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def time_selection_keyboard(time_type: str, current_settings: dict = None):
    """Умная клавиатура выбора времени - показывает только логичные варианты"""
    from bot.config import PRESET_TIMES, get_time_from_display

    # Создаем более компактную клавиатуру с 3 кнопками в ряду
    buttons = []
    
    # Фильтруем время в зависимости от типа и текущих настроек
    filtered_times = []
    
    for time in PRESET_TIMES:
        # Конвертируем время в минуты для сравнения
        hour, minute = get_time_from_display(time)
        time_minutes = hour * 60 + minute
        
        # Определяем, подходит ли это время
        is_valid = True
        
        if current_settings:
            if time_type == 'morning':
                # Утреннее время должно быть меньше времени отчета
                if 'report_time' in current_settings:
                    report_hour, report_minute = get_time_from_display(current_settings['report_time'])
                    report_minutes = report_hour * 60 + report_minute
                    if time_minutes >= report_minutes:
                        is_valid = False
                        
            elif time_type == 'report':
                # Время отчета должно быть больше утреннего, но меньше вечернего
                if 'morning_time' in current_settings:
                    morning_hour, morning_minute = get_time_from_display(current_settings['morning_time'])
                    morning_minutes = morning_hour * 60 + morning_minute
                    if time_minutes <= morning_minutes:
                        is_valid = False
                        
                if 'evening_time' in current_settings:
                    evening_hour, evening_minute = get_time_from_display(current_settings['evening_time'])
                    evening_minutes = evening_hour * 60 + evening_minute
                    if time_minutes >= evening_minutes:
                        is_valid = False
                        
            elif time_type == 'evening':
                # Вечернее время должно быть больше времени отчета
                if 'report_time' in current_settings:
                    report_hour, report_minute = get_time_from_display(current_settings['report_time'])
                    report_minutes = report_hour * 60 + report_minute
                    if time_minutes <= report_minutes:
                        is_valid = False
        
        if is_valid:
            filtered_times.append(time)
    
    # Если нет подходящих вариантов, показываем все
    if not filtered_times:
        filtered_times = PRESET_TIMES
    
    # Группируем время по 3 кнопки в ряду для компактности
    for i in range(0, len(filtered_times), 3):
        row = []
        for j in range(3):
            if i + j < len(filtered_times):
                time = filtered_times[i + j]
                
                row.append(InlineKeyboardButton(
                    text=f"{time}", 
                    callback_data=f"team_time_{time_type}_{time}"
                ))
        buttons.append(row)
    
    # Добавляем кнопки навигации
    buttons.append([
        InlineKeyboardButton(text="⬅️ Назад", callback_data="team_time_settings")
    ])
    
    return InlineKeyboardMarkup(inline_keyboard=buttons)



def interactive_days_keyboard(time_type: str, current_days: str = None):
    """
    Интерактивная клавиатура для выбора дней недели с переключателями
    
    Args:
        time_type: тип времени (morning, evening, report)
        current_days: текущие дни в формате 'mon-fri' или список дней
    """
    # Определяем активные дни
    active_days = set()
    
    if current_days:
        if isinstance(current_days, str):
            # Просто разбиваем по дефисам (без специальных случаев)
            active_days = string_to_days(current_days)
        elif isinstance(current_days, (list, set)):
            # Если передан список или множество дней
            active_days = set(current_days)
    
    # Определяем дни недели и их отображение
    days_config = {
        'mon': 'ПН',
        'tue': 'ВТ', 
        'wed': 'СР',
        'thu': 'ЧТ',
        'fri': 'ПТ',
        'sat': 'СБ',
        'sun': 'ВС'
    }
    
    buttons = []
    row = []
    
    for day_code, day_display in days_config.items():
        # Определяем статус дня
        is_active = day_code in active_days
        status = "✅" if is_active else "❌"
        
        # Создаем кнопку
        button_text = f"{status}{day_display}"
        callback_data = f"toggle_day_{time_type}_{day_code}"
        
        row.append(InlineKeyboardButton(
            text=button_text,
            callback_data=callback_data
        ))
        
        # Добавляем кнопки по 3 в ряд
        if len(row) == 3:
            buttons.append(row)
            row = []
    
    # Добавляем оставшиеся кнопки
    if row:
        buttons.append(row)
    
    # Добавляем кнопки управления
    buttons.append([
        InlineKeyboardButton(text="⬅️ Назад", callback_data="team_time_settings")
    ])
    
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def days_to_string(active_days: set) -> str:
    """
    Преобразует множество активных дней в строку для сохранения в БД
    
    Args:
        active_days: множество активных дней (например, {'mon', 'tue', 'wed'})
    
    Returns:
        str: строка в формате для БД (например, 'mon,tue,wed')
    """
    if not active_days:
        return ""
    
    # Сортируем дни в правильном порядке
    day_order = ['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun']
    sorted_days = sorted(active_days, key=lambda x: day_order.index(x))
    
    return ','.join(sorted_days)


def string_to_days(days_string: str) -> set:
    """
    Преобразует строку дней в множество
    
    Args:
        days_string: строка дней (например, 'mon,tue,wed')
    
    Returns:
        set: множество дней
    """
    if not days_string:
        return set()
    
    return set(days_string.split(','))


def days_to_cron_days(days_string: str) -> str:
    """
    Преобразует строку дней в формат cron для APScheduler
    
    Args:
        days_string: строка дней в формате 'mon,fri' или 'mon,tue,wed'
    
    Returns:
        str: строка в формате cron для APScheduler
    """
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


def time_type_selection_keyboard():
    """Клавиатура выбора типа времени для настройки"""
    buttons = [
        [InlineKeyboardButton(text="🌅 Утренний опрос", callback_data="time_type_morning")],
        [InlineKeyboardButton(text="🌆 Вечерний опрос", callback_data="time_type_evening")],
        [InlineKeyboardButton(text="📊 Время отчетов", callback_data="time_type_report")],
        [InlineKeyboardButton(text="⬅️ Назад", callback_data="cancel_action")]
    ]
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def confirm_daily_keyboard(team_id: int = None, manual_poll: bool = False):
    """Клавиатура для подтверждения начала дейли опроса"""
    if team_id is not None:
        if manual_poll:
            callback_data = f"start_manual_poll_{team_id}"
        else:
            callback_data = f"start_daily_poll_{team_id}"
    else:
        if manual_poll:
            callback_data = "start_manual_poll"
        else:
            callback_data = "start_daily_poll"

    buttons = [[
        InlineKeyboardButton(text="✅ Да, готов(а)!", callback_data=callback_data)
    ]]
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def voice_confirmation_keyboard(question_type: str):
    """
    Клавиатура для подтверждения голосового ответа
    question_type: 'yesterday', 'today', 'problems'
    """
    buttons = [
        [
            InlineKeyboardButton(text="✅ Да, всё верно", callback_data=f"voice_confirm_{question_type}"),
            InlineKeyboardButton(text="❌ Нет, ответить заново", callback_data=f"voice_retry_{question_type}")
        ]
    ]
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def change_data_keyboard():
    """Клавиатура для изменения данных"""
    buttons = [
        [InlineKeyboardButton(text="✏️ Изменить данные", callback_data="change_data_start")]
    ]
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def gitverse_nickname_keyboard():
    """Клавиатура шага ввода ника GitVerse с кнопкой пропуска"""
    buttons = [
        [InlineKeyboardButton(text="Пропустить", callback_data="gitverse_skip")],
        [InlineKeyboardButton(text="❌ Отмена", callback_data="cancel_action")]
    ]
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def what_to_change_keyboard(include_gitverse: bool = False, include_leave: bool = False):
    """Клавиатура выбора поля для изменения
    
    Args:
        include_gitverse: добавлять ли пункт изменения ника GitVerse
        include_leave: добавлять ли пункт выхода из команды
    """
    buttons = [
        [
            InlineKeyboardButton(text="Изменить Имя", callback_data="change_field_full_name"),
            InlineKeyboardButton(text="Изменить Роль", callback_data="change_field_role")
        ],
        [
            InlineKeyboardButton(text="Изменить Время", callback_data="change_field_daily_time"),
            InlineKeyboardButton(text="Изменить даты отпуска", callback_data="change_field_vacation")
        ]
    ]
    if include_gitverse:
        buttons.append([
            InlineKeyboardButton(text="Изменить GitVerse ник", callback_data="change_field_gitverse_nickname")
        ])
    if include_leave:
        buttons.append([
            InlineKeyboardButton(text="Выйти из команды", callback_data="leave_team")
        ])
    buttons.append([InlineKeyboardButton(text="⬅️ Назад", callback_data="cancel_action")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def confirm_poll_keyboard():
    """Клавиатура подтверждения отправки опроса"""
    buttons = [
        [InlineKeyboardButton(text="✅ Да, отправить", callback_data="confirm_poll_yes")],
        [InlineKeyboardButton(text="❌ Отмена", callback_data="confirm_poll_no")]
    ]
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def confirm_delete_employee_keyboard(tg_id_to_delete: int):
    """Клавиатура подтверждения удаления сотрудника"""
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ Да, удалить", callback_data=f"confirm_delete_employee_yes_{tg_id_to_delete}")],
        [InlineKeyboardButton(text="↩️ Отмена", callback_data="cancel_action")]
    ])


def menu_inline_keyboard():
    """Клавиатура с кнопкой возврата в меню"""
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🏠 Меню", callback_data="go_to_menu")]
    ])


# Алиас для обратной совместимости
change_data_inline_keyboard = change_data_keyboard


def team_action_keyboard():
    """Клавиатура для выбора действия с командой"""
    buttons = [
        [InlineKeyboardButton(text="📘 Руководство по использованию", url="https://telegra.ph/Rukovodstvo-po-Daily-Bot-08-20")],
        [
            InlineKeyboardButton(text="🏗️ Создать команду", callback_data="create_team"),
            InlineKeyboardButton(text="🔗 Присоединиться к команде", callback_data="join_team")
        ]
    ]
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def team_action_keyboard_for_manager():
    """Клавиатура для выбора действия с командой (только присоединение для менеджеров)"""
    buttons = [
        [InlineKeyboardButton(text="🔗 Присоединиться к команде", callback_data="join_team")]
    ]
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def choose_team_keyboard(memberships: list[dict]):
    """Клавиатура выбора команды при множестве членств.
    Ожидает словари с ключами: team_id, team_name, is_manager, role
    """
    rows = []
    total_count=0
    for m in memberships:
        total_count+=1
        name = m.get('team_name') or m.get('name') or 'Команда'
        role = 'менеджер' if m.get('is_manager') else (m.get('role') or 'сотрудник')
        btn_text = f"{name} — {role}"
        rows.append([InlineKeyboardButton(text=btn_text, callback_data=f"choose_team_{m.get('team_id')}")])
    # Добавляем кнопку создания команды только если общее количество членств меньше 15
    if total_count < 15:
        rows.append([InlineKeyboardButton(text="🆕 Создать команду", callback_data="create_command_inline")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def manager_keyboard_with_invite():
    """Клавиатура менеджера с кнопкой добавления сотрудников"""
    buttons = [
        [
            InlineKeyboardButton(text="👥 Сотрудники", callback_data="view_employees"),
            InlineKeyboardButton(text="👤 Добавить", callback_data="add_employees")

        ],
        [

            InlineKeyboardButton(text="📅 Мои планы", callback_data="view_weekly_plan"),
            InlineKeyboardButton(text="📅 Планы команды", callback_data="view_team_weekly_plans")

        ],
        [
            InlineKeyboardButton(text="🚀 Запустить опрос", callback_data="launch_survey"),
            InlineKeyboardButton(text="📈 Отчёт", callback_data="view_report"),
            InlineKeyboardButton(text="🔐 ИБ Персона", callback_data="open_sec_persona_menu")

        ],
        [
            InlineKeyboardButton(text="📋 QA Отчёты", callback_data="view_qa_reports"),
            InlineKeyboardButton(text="🔧 Настройки", callback_data="team_settings"),
            InlineKeyboardButton(text="🤖 QA Ассистент", callback_data="qa_manager")
        ],
        [
            InlineKeyboardButton(text="📘 Руководство по использованию", url="https://telegra.ph/Rukovodstvo-po-Daily-Bot-08-20")
        ]
    ]
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def employee_main_keyboard(memberships_count: int, has_qa_access: bool = False):
    """Главное меню сотрудника с динамичной кнопкой смены/добавления команды.

    Args:
        memberships_count: количество членств пользователя
        has_qa_access: есть ли доступ к QA функциям
    """
    buttons = [
        [InlineKeyboardButton(text="✏️ Изменить данные", callback_data="change_data_start")],
        [InlineKeyboardButton(text="📅 Посмотреть планы на неделю", callback_data="view_weekly_plan")]
    ]

    # Добавляем кнопку QA если есть доступ
    if has_qa_access:
        buttons.append([InlineKeyboardButton(text="🐛 QA Ассистент", callback_data="qa_manager")])

    if memberships_count and memberships_count > 1:
        buttons.append([InlineKeyboardButton(text="🔀 Выбрать команду", callback_data="open_choose_team")])
    else:
        buttons.append([InlineKeyboardButton(text="➕ Добавить команду", callback_data="open_add_team")])

    return InlineKeyboardMarkup(inline_keyboard=buttons)




def add_team_info_keyboard():
    """Клавиатура инфо-экрана добавления команды."""
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="⬅️ Назад", callback_data="go_to_menu")],
        [InlineKeyboardButton(text="🆕 Создать", callback_data="create_command_inline")]
    ])


def cancel_keyboard():
    """Клавиатура с кнопкой отмены"""
    buttons = [
        [InlineKeyboardButton(text="❌ Отмена", callback_data="cancel_action")]
    ]
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def cancel_team_edit_keyboard():
    """Клавиатура с кнопкой назад для настроек команды"""
    buttons = [
        [InlineKeyboardButton(text="⬅️ Назад", callback_data="cancel_team_edit_action")]
    ]
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def back_to_employee_settings_keyboard():
    """Клавиатура с кнопкой назад к настройкам сотрудника"""
    buttons = [
        [InlineKeyboardButton(text="⬅️ Назад", callback_data="cancel_action")]
    ]
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def board_link_edit_keyboard():
    """Клавиатура редактирования ссылки на доску: удалить/назад"""
    buttons = [
        [InlineKeyboardButton(text="🗑 Удалить", callback_data="delete_board_link")],
        [InlineKeyboardButton(text="⬅️ Назад", callback_data="cancel_team_edit_action")]
    ]
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def add_chat_choice_keyboard():
    """Клавиатура для выбора добавления чата команды"""
    buttons = [
        [InlineKeyboardButton(text="✅ Да, добавить чат", callback_data="add_chat_yes")],
        [InlineKeyboardButton(text="⏭️ Пропустить", callback_data="add_chat_skip")]
    ]
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def add_board_choice_keyboard():
    """Клавиатура для выбора добавления ссылки на доску"""
    buttons = [
        [InlineKeyboardButton(text="✅ Да, добавить доску", callback_data="add_board_yes")],
        [InlineKeyboardButton(text="⏭️ Пропустить", callback_data="add_board_skip")]
    ]
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def team_edit_keyboard():
    """Клавиатура для выбора поля команды для редактирования"""
    buttons = [
        [InlineKeyboardButton(text="✏️ Название команды", callback_data="edit_team_name")],
        [InlineKeyboardButton(text="✏️ Изменить свои данные", callback_data="change_data_start")],
        [
            InlineKeyboardButton(text="📱 ID чата", callback_data="edit_chat_id"),
            InlineKeyboardButton(text="📋 ID топика", callback_data="edit_chat_topic")
        ],
        [
            InlineKeyboardButton(text="🔗 Доска", callback_data="edit_board_link"),
            InlineKeyboardButton(text="⏰ Время", callback_data="team_time_settings")
        ],
        [InlineKeyboardButton(text="🌍 Часовой пояс", callback_data="edit_timezone")],
        [InlineKeyboardButton(text="🔐 Настройки ИБ-персоны", callback_data="sec_open_settings")],
        [InlineKeyboardButton(text="👑 Режим менеджера", callback_data="manager_participation_settings")],
        [InlineKeyboardButton(text="🗑 Удалить команду", callback_data="delete_team")],
        [InlineKeyboardButton(text="❓ Вопросы опросов", callback_data="edit_questions")],
        [InlineKeyboardButton(text="⬅️ Назад", callback_data="cancel_team_edit")]
    ]
    return InlineKeyboardMarkup(inline_keyboard=buttons) 

def question_type_keyboard() -> InlineKeyboardMarkup:
    """Клавиатура для выбора типа вопроса: общий или с вариациями"""
    buttons = [
        [InlineKeyboardButton(text="Общий", callback_data="question_type_common")],
        [InlineKeyboardButton(text="С вариациями (утро/вечер)", callback_data="question_type_variants")],
        [InlineKeyboardButton(text="⬅ Назад", callback_data="cancel_team_edit_action")]
    ]
    return InlineKeyboardMarkup(inline_keyboard=buttons)

def team_questions_keyboard(questions: list = None) -> InlineKeyboardMarkup:
    """Клавиатура для редактирования вопросов"""
    buttons = []
    if questions:
        for q in questions:
            buttons.append([
                InlineKeyboardButton(
                    text=f"Удалить #{q['id']}: {q['text'][:20]}...",
                    callback_data=f"delete_question_{q['id']}"
                ),
                InlineKeyboardButton(
                    text=f"Редактировать #{q['id']}",
                    callback_data=f"edit_question_{q['id']}" 
                )
            ])
    buttons.append([InlineKeyboardButton(text="➕ Добавить вопрос", callback_data="add_question")])
    buttons.append([InlineKeyboardButton(text="⬅️ Назад", callback_data="cancel_team_edit_action")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)

def yes_no_keyboard() -> InlineKeyboardMarkup:
    """Клавиатура Да/Нет"""
    buttons = [
        [InlineKeyboardButton(text="Да", callback_data="yes")],
        [InlineKeyboardButton(text="Нет", callback_data="no")]
    ]
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def manager_main_keyboard(memberships_count: int, has_qa_access: bool = False):
    """Главное меню менеджера c динамичной кнопкой смены/добавления команды.

    Args:
        memberships_count: количество членств пользователя
        has_qa_access: есть ли доступ к QA функциям (не используется в текущей реализации)
    """
    base = manager_keyboard_with_invite().inline_keyboard[:]
    if memberships_count and memberships_count > 1:
        base.append([InlineKeyboardButton(text="🔀 Выбрать команду", callback_data="open_choose_team")])
    else:
        base.append([InlineKeyboardButton(text="➕ Добавить команду", callback_data="open_add_team")])
    return InlineKeyboardMarkup(inline_keyboard=base)


def manager_participation_keyboard(current_state: bool):
    """Клавиатура выбора режима участия менеджера"""
    status = "✅ Участвую в опросах" if current_state else "❌ Не участвую в опросах"
    buttons = [
        [InlineKeyboardButton(text=status, callback_data="toggle_manager_participation")],
        [InlineKeyboardButton(text="⬅️ Назад", callback_data="team_settings")]
    ]
    return InlineKeyboardMarkup(inline_keyboard=buttons)

def select_team_keyboard(teams: list, action: str = "write") -> InlineKeyboardMarkup:
    prefix = "start_write_weekly_plan" if action == "write" else "view_weekly_plan"
    buttons = [
        [InlineKeyboardButton(text=team['name'], callback_data=f"{prefix}_{team['id']}")]
        for team in teams
    ]
    logging.info(f"Created select_team_keyboard with action={action}, buttons={[b[0].callback_data for b in buttons]}")
    return InlineKeyboardMarkup(inline_keyboard=buttons)

def write_weekly_plan_keyboard(team_id: int) -> InlineKeyboardMarkup:
    """Клавиатура с кнопкой 'Написать планы' для конкретной команды"""
    buttons = [
        [InlineKeyboardButton(text="✍️ Написать планы", callback_data=f"start_write_weekly_plan_{team_id}")]
    ]
    return InlineKeyboardMarkup(inline_keyboard=buttons)


# --- Клавиатуры для QA системы ---

def qa_main_keyboard():
    """Главное меню QA после нажатия кнопки '🐛 Отправить отчёт'"""
    buttons = [
        [InlineKeyboardButton(text="📝 Отправить отчёт об ошибке", callback_data="qa_send_report")],
        [InlineKeyboardButton(text="📊 История моих отчётов", callback_data="qa_view_history")],
        [InlineKeyboardButton(text="⬅️ Назад", callback_data="cancel_action")]
    ]
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def select_target_employee_keyboard(team_id: int, qa_tg_id: int, employees: list):
    """Клавиатура выбора разработчика для отправки отчёта об ошибке"""
    buttons = []

    for employee in employees:
        if employee['tg_id'] == qa_tg_id:
            continue

        employee_name = employee.get('full_name', f"Сотрудник {employee['tg_id']}")
        role = employee.get('role', 'разработчик')

        button_text = f"{employee_name} ({role})"
        callback_data = f"qa_target_{employee['tg_id']}"

        buttons.append([InlineKeyboardButton(text=button_text, callback_data=callback_data)])

    buttons.append([InlineKeyboardButton(text="❌ Отмена", callback_data="qa_cancel")])

    return InlineKeyboardMarkup(inline_keyboard=buttons)


def confirm_bug_report_keyboard():
    """Клавиатура подтверждения отправки отчёта об ошибке"""
    buttons = [
        [InlineKeyboardButton(text="✅ Отправить отчёт", callback_data="qa_confirm_send")],
        [
            InlineKeyboardButton(text="✏️ Исправить", callback_data="qa_edit_report"),
            InlineKeyboardButton(text="❌ Отмена", callback_data="qa_cancel")
        ]
    ]
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def manager_qa_keyboard():
    """Меню PM для управления QA доступом"""
    buttons = [
        [InlineKeyboardButton(text="✅ Выдать доступ QA", callback_data="pm_grant_qa_access")],
        [InlineKeyboardButton(text="❌ Отобрать доступ QA", callback_data="pm_revoke_qa_access")],
        [InlineKeyboardButton(text="📋 Список QA с доступом", callback_data="pm_view_qa_list")],
        [InlineKeyboardButton(text="⬅️ Назад", callback_data="back_to_team_management")]
    ]
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def qa_members_with_toggle_keyboard(team_id: int, members: list, qa_permissions: list):
    buttons = []

    qa_access_set = {perm['employee_tg_id'] for perm in qa_permissions}

    for member in members:
        tg_id = member['tg_id']
        name = member.get('full_name', f"Сотрудник {tg_id}")
        role = member.get('role', 'сотрудник')

        has_access = tg_id in qa_access_set
        status = "✅" if has_access else "❌"

        buttons.append([
            InlineKeyboardButton(
                text=f"{status} {name} ({role})",
                callback_data=f"pm_toggle_access_{tg_id}"
            )
        ])

    buttons.append([
        InlineKeyboardButton(text="⬅️ Назад", callback_data="qa_manager")
    ])

    return InlineKeyboardMarkup(inline_keyboard=buttons)


def qa_status_keyboard(report_id: int = None):
    """Клавиатура для подтверждения статуса исправления ошибки"""
    if report_id:
        buttons = [
            [
                InlineKeyboardButton(text="✅ Исправил", callback_data=f"qa_fixed_yes_{report_id}"),
                InlineKeyboardButton(text="❌ Ещё не исправил", callback_data=f"qa_fixed_no_{report_id}")
            ]
        ]
    else:
        buttons = [
            [
                InlineKeyboardButton(text="✅ Исправил", callback_data="qa_fixed_yes"),
                InlineKeyboardButton(text="❌ Ещё не исправил", callback_data="qa_fixed_no")
            ]
        ]

    return InlineKeyboardMarkup(inline_keyboard=buttons)


def qa_reports_filter_keyboard():
    """Клавиатура фильтрации QA отчётов для PM"""
    buttons = [
        [InlineKeyboardButton(text="🟢 Открытые отчёты", callback_data="qa_filter_open")],
        [InlineKeyboardButton(text="✅ Исправленные отчёты", callback_data="qa_filter_fixed")],
        [InlineKeyboardButton(text="⏳ Ожидающие проверки", callback_data="qa_filter_pending")],
        [InlineKeyboardButton(text="📋 Все отчёты", callback_data="qa_filter_all")],
        [InlineKeyboardButton(text="⬅️ Назад", callback_data="go_to_menu")]
    ]
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def qa_report_details_keyboard(report_id: int, current_status: str):
    """Клавиатура для детального просмотра QA отчёта"""
    buttons = []

    if current_status == 'open':
        buttons.append(
            [InlineKeyboardButton(text="✅ Отметить как исправленный", callback_data=f"qa_mark_fixed_{report_id}")])
    elif current_status == 'pending':
        buttons.append([InlineKeyboardButton(text="🔄 Вернуть в работу", callback_data=f"qa_reopen_{report_id}")])

    buttons.append([InlineKeyboardButton(text="📋 К списку отчётов", callback_data="view_qa_reports")])
    buttons.append([InlineKeyboardButton(text="⬅️ Назад в меню", callback_data="cancel_team_edit_action")])

    return InlineKeyboardMarkup(inline_keyboard=buttons)


# keyboards.py - добавление новых функций для ИБ-персоны

def sec_persona_main_keyboard() -> InlineKeyboardMarkup:
    """Главное меню ИБ-персоны (для ИБ-специалиста и/или PM)"""
    buttons = [
        [InlineKeyboardButton(text="📊 Открытые ИБ-риски", callback_data="sec_view_open_incidents")],
        [InlineKeyboardButton(text="📉 Закрытые/ложноположительные", callback_data="sec_view_closed_incidents")],
        [InlineKeyboardButton(text="⚙️ Настройки ИБ-персоны", callback_data="sec_open_settings")],
        [InlineKeyboardButton(text="⬅️ Главное меню", callback_data="back_to_main")]
    ]
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def sec_incidents_filter_keyboard() -> InlineKeyboardMarkup:
    """Фильтрация списка инцидентов по уровню риска"""
    buttons = [
        [InlineKeyboardButton(text="🟢 Low", callback_data="sec_filter_risk_low")],
        [InlineKeyboardButton(text="🟡 Medium", callback_data="sec_filter_risk_medium")],
        [InlineKeyboardButton(text="🔴 High", callback_data="sec_filter_risk_high")],
        [InlineKeyboardButton(text="🛑 Critical", callback_data="sec_filter_risk_critical")],
        [InlineKeyboardButton(text="⬅️ Назад", callback_data="sec_back_to_incidents_menu")]
    ]
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def sec_incident_actions_keyboard(incident_id: int) -> InlineKeyboardMarkup:
    """Действия над конкретным инцидентом"""
    buttons = [
        [InlineKeyboardButton(text="✏️ Добавить комментарий", callback_data=f"sec_incident_comment_{incident_id}")],
        [InlineKeyboardButton(text="✅ Отметить как решённый", callback_data=f"sec_incident_resolved_{incident_id}")],
        [InlineKeyboardButton(text="⏳ В работе", callback_data=f"sec_incident_in_progress_{incident_id}")],
        [InlineKeyboardButton(text="🚫 Ложное срабатывание",
                              callback_data=f"sec_incident_false_positive_{incident_id}")],
        [InlineKeyboardButton(text="⬅️ Список инцидентов", callback_data="sec_back_to_incidents_list")]
    ]
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def sec_settings_keyboard() -> InlineKeyboardMarkup:
    """Настройки ИБ-персоны (для PM)"""
    buttons = [
        [InlineKeyboardButton(text="📈 Порог уведомлений (risk)", callback_data="sec_setting_risk_threshold")],
        [InlineKeyboardButton(text="👤 Кому слать уведомления", callback_data="sec_setting_notify_mode")],
        [InlineKeyboardButton(text="🤖 LLM-анализ включён/выключен", callback_data="sec_setting_llm_mode")],
        [InlineKeyboardButton(text="❌ Отключить ИБ-персону", callback_data="sec_disable_persona")],
        [InlineKeyboardButton(text="✅ Включить ИБ-персону", callback_data="sec_enable_persona")],
        [InlineKeyboardButton(text="⬅️ Назад", callback_data="back_to_team_management")]
    ]
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def sec_persona_employee_keyboard(memberships_count: int) -> InlineKeyboardMarkup:
    """Дополнительная клавиатура сотрудника с ИБ-функциями"""
    buttons = [
        [InlineKeyboardButton(text="✏️ Изменить данные", callback_data="change_data_start")],
        [InlineKeyboardButton(text="📅 Посмотреть планы на неделю", callback_data="view_weekly_plan")],
        [InlineKeyboardButton(text="🔐 Мои ИБ-риски", callback_data="sec_my_incidents")],
        [InlineKeyboardButton(text="✉️ Сообщить об ИБ-событии", callback_data="sec_manual_incident")]
    ]

    # Добавляем кнопку выбора/добавления команды как в employee_main_keyboard
    if memberships_count and memberships_count > 1:
        buttons.append([InlineKeyboardButton(text="🔀 Выбрать команду", callback_data="open_choose_team")])
    else:
        buttons.append([InlineKeyboardButton(text="➕ Добавить команду", callback_data="open_add_team")])

    return InlineKeyboardMarkup(inline_keyboard=buttons)


def sec_daily_security_answer_keyboard() -> InlineKeyboardMarkup:
    """Для быстрых ответов при ИБ-вопросе в дейли"""
    buttons = [
        [
            InlineKeyboardButton(text="✅ Всё ок, рисков нет", callback_data="sec_daily_ok"),
            InlineKeyboardButton(text="⚠️ Есть риск, нужен разбор", callback_data="sec_daily_risk")
        ],
        [InlineKeyboardButton(text="✏️ Написать текстом", callback_data="sec_daily_custom")]
    ]
    return InlineKeyboardMarkup(inline_keyboard=buttons)


# Добавьте эти функции в существующий файл

def sec_persona_main_keyboard(is_manager: bool = False) -> InlineKeyboardMarkup:
    """Главное меню ИБ-персоны (для ИБ-специалиста и/или PM)"""
    buttons = [
        [InlineKeyboardButton(text="📊 Открытые ИБ-риски", callback_data="sec_view_open_incidents")],
        [InlineKeyboardButton(text="📉 Закрытые/ложноположительные", callback_data="sec_view_closed_incidents")]
    ]

    if is_manager:
        buttons.append([InlineKeyboardButton(text="⚙️ Настройки ИБ-персоны", callback_data="sec_open_settings")])
        buttons.append([InlineKeyboardButton(text="📋 ИБ-отчёты", callback_data="sec_view_security_reports")])

    buttons.append([InlineKeyboardButton(text="⬅️ Назад", callback_data="cancel_action")])

    return InlineKeyboardMarkup(inline_keyboard=buttons)


def sec_risk_threshold_keyboard() -> InlineKeyboardMarkup:
    """Клавиатура выбора порога риска"""
    buttons = [
        [InlineKeyboardButton(text="🟢 Low", callback_data="sec_risk_low")],
        [InlineKeyboardButton(text="🟡 Medium", callback_data="sec_risk_medium")],
        [InlineKeyboardButton(text="🔴 High", callback_data="sec_risk_high")],
        [InlineKeyboardButton(text="🛑 Critical", callback_data="sec_risk_critical")],
        [InlineKeyboardButton(text="⬅️ Назад", callback_data="sec_open_settings")]
    ]
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def sec_notify_mode_keyboard() -> InlineKeyboardMarkup:
    """Клавиатура выбора режима уведомлений"""
    buttons = [
        [InlineKeyboardButton(text="👤 Только ИБ-специалисты", callback_data="sec_notify_security_only")],
        [InlineKeyboardButton(text="👥 PM + ИБ-специалисты", callback_data="sec_notify_pm_and_security")],
        [InlineKeyboardButton(text="⬅️ Назад", callback_data="sec_open_settings")]
    ]
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def sec_llm_mode_keyboard() -> InlineKeyboardMarkup:
    """Клавиатура управления LLM-анализом"""
    buttons = [
        [InlineKeyboardButton(text="✅ Включить LLM-анализ", callback_data="sec_llm_enable")],
        [InlineKeyboardButton(text="❌ Выключить LLM-анализ", callback_data="sec_llm_disable")],
        [InlineKeyboardButton(text="⬅️ Назад", callback_data="sec_open_settings")]
    ]
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def sec_incident_actions_keyboard(incident_id: int, current_status: str) -> InlineKeyboardMarkup:
    """Действия над конкретным инцидентом"""
    buttons = [
        [InlineKeyboardButton(text="✏️ Добавить комментарий", callback_data=f"sec_incident_comment_{incident_id}")]
    ]

    if current_status == 'open':
        buttons.append([
            InlineKeyboardButton(text="✅ Решён", callback_data=f"sec_incident_resolved_{incident_id}"),
            InlineKeyboardButton(text="🔄 В работе", callback_data=f"sec_incident_in_progress_{incident_id}")
        ])
        buttons.append([InlineKeyboardButton(text="🚫 Ложное срабатывание",
                                             callback_data=f"sec_incident_false_positive_{incident_id}")])
    elif current_status == 'in_progress':
        buttons.append([
            InlineKeyboardButton(text="✅ Решён", callback_data=f"sec_incident_resolved_{incident_id}"),
            InlineKeyboardButton(text="🚫 Ложное срабатывание",
                                 callback_data=f"sec_incident_false_positive_{incident_id}")
        ])

    buttons.append([InlineKeyboardButton(text="⬅️ Список инцидентов", callback_data="sec_back_to_incidents_list")])

    return InlineKeyboardMarkup(inline_keyboard=buttons)