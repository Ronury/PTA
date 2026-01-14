import logging
from aiogram import F
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery
from bot.utils.keyboards import manager_main_keyboard
from bot.utils.keyboards import manager_keyboard_with_invite

from bot.core import router
from bot.core.database import (
    db_get_team_by_manager,
    grant_qa_access,
    revoke_qa_access,
    get_team_qa_members,
    db_get_team_members,
    is_qa_enabled
)
from bot.core.states import ManagerQASettings
from bot.utils import send_or_edit_message
from bot.utils.keyboards import (
    manager_qa_keyboard,
    qa_members_with_toggle_keyboard,
    cancel_keyboard,
    yes_no_keyboard
)
from bot.utils.text_constants import get_access_error_message


@router.callback_query(F.data == "qa_manager")
async def qa_manager_menu(callback: CallbackQuery, state: FSMContext):
    """Меню управления QA доступом для PM"""
    user_id = callback.from_user.id

    # Проверяем, является ли пользователь менеджером
    team = await db_get_team_by_manager(user_id)
    if not team:
        await callback.answer(get_access_error_message("управления QA доступом"))
        return

    logging.info(f"PM {user_id} команды '{team['name']}' открыл меню управления QA")

    await send_or_edit_message(
        callback,
        f"🤖 <b>Управление QA доступом для команды «{team['name']}»</b>\n\n"
        "Выберите действие для управления доступом к функциям QA ассистента:",
        reply_markup=manager_qa_keyboard()
    )
    await callback.answer()


@router.callback_query(F.data == "pm_grant_qa_access")
async def pm_grant_qa_access(callback: CallbackQuery, state: FSMContext):
    """Выдача доступа QA сотруднику"""
    user_id = callback.from_user.id

    # Проверяем, является ли пользователь менеджером
    team = await db_get_team_by_manager(user_id)
    if not team:
        await callback.answer(get_access_error_message("выдачи QA доступа"))
        return

    # Получаем всех членов команды
    team_members = await db_get_team_members(team['id'])

    # Получаем список тех, у кого уже есть доступ QA
    qa_members = await get_team_qa_members(team['id'])
    qa_access_ids = {member['tg_id'] for member in qa_members}

    # Фильтруем: показываем только тех, у кого доступа ещё НЕТ
    members_without_access = [
        member for member in team_members
        if member['tg_id'] != user_id and member['tg_id'] not in qa_access_ids
    ]

    if not members_without_access:
        await send_or_edit_message(
            callback,
            "❌ <b>Нет доступных сотрудников для выдачи QA доступа</b>\n\n"
            "Все члены команды уже имеют доступ к QA функциям или вы являетесь единственным членом команды.",
            reply_markup=cancel_keyboard()
        )
        await callback.answer()
        return

    await state.update_data(team_id=team['id'], team_name=team['name'], action="grant")

    await send_or_edit_message(
        callback,
        f"✅ <b>Выдача QA доступа для команды «{team['name']}»</b>\n\n"
        "Выберите сотрудника, которому хотите выдать доступ к QA функциям:",
        reply_markup=qa_members_with_toggle_keyboard(team['id'], members_without_access, [])
    )

    await state.set_state(ManagerQASettings.choosing_member)
    await callback.answer()


@router.callback_query(F.data == "pm_revoke_qa_access")
async def pm_revoke_qa_access(callback: CallbackQuery, state: FSMContext):
    """Отзыв доступа QA у сотрудника"""
    user_id = callback.from_user.id

    # Проверяем, является ли пользователь менеджером
    team = await db_get_team_by_manager(user_id)
    if not team:
        await callback.answer(get_access_error_message("отзыва QA доступа"))
        return

    # Получаем членов команды с QA доступом
    qa_members = await get_team_qa_members(team['id'])

    if not qa_members:
        await send_or_edit_message(
            callback,
            "❌ <b>Нет сотрудников с QA доступом</b>\n\n"
            "В вашей команде пока никто не имеет доступа к QA функциям.",
            reply_markup=cancel_keyboard()
        )
        await callback.answer()
        return

    # Преобразуем данные для клавиатуры - меняем ключ 'tg_id' на 'employee_tg_id'
    formatted_qa_members = []
    for member in qa_members:
        formatted_member = member.copy()
        formatted_member['employee_tg_id'] = member['tg_id']
        formatted_qa_members.append(formatted_member)

    await state.update_data(team_id=team['id'], team_name=team['name'], action="revoke")

    await send_or_edit_message(
        callback,
        f"❌ <b>Отзыв QA доступа для команды «{team['name']}»</b>\n\n"
        "Выберите сотрудника, у которого хотите отозвать доступ к QA функциям:",
        reply_markup=qa_members_with_toggle_keyboard(team['id'], formatted_qa_members, formatted_qa_members)
    )

    await state.set_state(ManagerQASettings.choosing_member)
    await callback.answer()


@router.callback_query(F.data.startswith("pm_toggle_access_"))
async def pm_toggle_access(callback: CallbackQuery, state: FSMContext):
    """Обработка выбора сотрудника для выдачи/отзыва доступа"""
    user_id = callback.from_user.id
    target_tg_id = int(callback.data.split("_")[-1])

    # Получаем данные из состояния
    state_data = await state.get_data()
    team_id = state_data.get('team_id')
    team_name = state_data.get('team_name')
    action = state_data.get('action')  # "grant" или "revoke"

    if not team_id:
        await callback.answer("❌ Ошибка: не найдены данные команды")
        return

    # Проверяем, что пользователь всё ещё менеджер этой команды
    team = await db_get_team_by_manager(user_id)
    if not team or team['id'] != team_id:
        await callback.answer(get_access_error_message("управления QA доступом"))
        return

    # Получаем информацию о выбранном сотруднике
    team_members = await db_get_team_members(team_id)
    target_member = next((m for m in team_members if m['tg_id'] == target_tg_id), None)

    if not target_member:
        await callback.answer("❌ Сотрудник не найден в команде")
        return

    target_name = target_member.get('full_name', f"Сотрудник {target_tg_id}")

    # Сохраняем данные о выбранном сотруднике
    await state.update_data(
        target_tg_id=target_tg_id,
        target_name=target_name,
        action=action
    )

    if action == "grant":
        confirm_text = (
            f"⚠️ <b>Подтвердите выдачу QA доступа</b>\n\n"
            f"Вы уверены, что хотите выдать доступ к QA функциям сотруднику:\n"
            f"<b>{target_name}</b>\n\n"
            f"После этого он сможет:\n"
            f"• Отправлять отчёты об ошибках\n"
            f"• Просматривать историю своих отчётов\n"
            f"• Получать уведомления о новых ошибках"
        )
    else:  # revoke
        confirm_text = (
            f"⚠️ <b>Подтвердите отзыв QA доступа</b>\n\n"
            f"Вы уверены, что хотите отозвать доступ к QA функциям у сотрудника:\n"
            f"<b>{target_name}</b>\n\n"
            f"После этого он:\n"
            f"• Не сможет отправлять отчёты об ошибках\n"
            f"• Не будет видеть кнопку 🐛 в меню\n"
            f"• Перестанет получать уведомления о QA"
        )

    await send_or_edit_message(
        callback,
        confirm_text,
        reply_markup=yes_no_keyboard()
    )

    await state.set_state(ManagerQASettings.confirming_action)
    await callback.answer()


@router.callback_query(ManagerQASettings.confirming_action, F.data == "yes")
async def confirm_qa_action(callback: CallbackQuery, state: FSMContext):
    """Подтверждение действия с QA доступом"""
    user_id = callback.from_user.id

    # Получаем данные из состояния
    state_data = await state.get_data()
    team_id = state_data.get('team_id')
    target_tg_id = state_data.get('target_tg_id')
    target_name = state_data.get('target_name')
    action = state_data.get('action')

    if not all([team_id, target_tg_id, target_name, action]):
        await callback.answer("❌ Ошибка: не найдены данные для подтверждения")
        return

    # Проверяем, что пользователь всё ещё менеджер этой команды
    team = await db_get_team_by_manager(user_id)
    if not team or team['id'] != team_id:
        await callback.answer(get_access_error_message("управления QA доступом"))
        return

    success = False
    if action == "grant":
        # Выдаём доступ QA
        success = await grant_qa_access(team_id, target_tg_id)
        if success:
            # Отправляем уведомление сотруднику
            try:
                from bot.utils import send_message_with_retry
                await send_message_with_retry(
                    target_tg_id,
                    f"🎉 <b>Вам выдан доступ к QA ассистенту!</b>\n\n"
                    f"Теперь в главном меню (/start) вы видите кнопку 🐛 <b>«Отправить QA отчёт»</b>.\n\n"
                    f"С помощью QA ассистента вы можете:\n"
                    f"• Отправлять отчёты об ошибках разработчикам\n"
                    f"• Просматривать историю своих отчётов\n"
                    f"• Отслеживать статус исправления ошибок\n\n"
                    f"Команда: <b>{team['name']}</b>",
                    parse_mode="HTML"
                )
            except Exception as e:
                logging.error(f"Не удалось отправить уведомление о выдаче QA доступа {target_tg_id}: {e}")

            message = f"✅ <b>Доступ QA выдан</b>\n\nСотруднику <b>{target_name}</b> выдан доступ к QA функциям."
    else:  # revoke
        # Отзываем доступ QA
        success = await revoke_qa_access(team_id, target_tg_id)
        if success:
            # Отправляем уведомление сотруднику
            try:
                from bot.utils import send_message_with_retry
                await send_message_with_retry(
                    target_tg_id,
                    f"❌ <b>Доступ к QA ассистенту отозван</b>\n\n"
                    f"Менеджер команды <b>{team['name']}</b> отозвал ваш доступ к функциям QA ассистента.\n\n"
                    f"Теперь вы:\n"
                    f"• Не можете отправлять отчёты об ошибках\n"
                    f"• Не видите кнопку 🐛 в меню\n"
                    f"• Не получаете уведомления о QA",
                    parse_mode="HTML"
                )
            except Exception as e:
                logging.error(f"Не удалось отправить уведомление об отзыве QA доступа {target_tg_id}: {e}")

            message = f"❌ <b>Доступ QA отозван</b>\n\nУ сотрудника <b>{target_name}</b> отозван доступ к QA функциям."

    if success:
        logging.info(
            f"PM {user_id} команды '{team['name']}' выполнил действие '{action}' QA доступа для сотрудника {target_tg_id}")

        await send_or_edit_message(
            callback,
            message,
            reply_markup=cancel_keyboard()
        )
    else:
        await send_or_edit_message(
            callback,
            f"❌ <b>Ошибка при выполнении действия</b>\n\n"
            f"Не удалось {'выдать' if action == 'grant' else 'отозвать'} доступ QA для сотрудника {target_name}.",
            reply_markup=cancel_keyboard()
        )

    await state.clear()
    await callback.answer()


@router.callback_query(ManagerQASettings.confirming_action, F.data == "no")
async def cancel_qa_action(callback: CallbackQuery, state: FSMContext):
    """Отмена действия с QA доступом"""
    user_id = callback.from_user.id

    await send_or_edit_message(
        callback,
        "❌ Действие отменено.",
        reply_markup=cancel_keyboard()
    )

    await state.clear()
    await callback.answer()


@router.callback_query(F.data == "pm_view_qa_list")
async def pm_view_qa_list(callback: CallbackQuery):
    """Просмотр списка QA с доступом"""
    user_id = callback.from_user.id

    # Проверяем, является ли пользователь менеджером
    team = await db_get_team_by_manager(user_id)
    if not team:
        await callback.answer(get_access_error_message("просмотра списка QA"))
        return

    # Получаем список QA с доступом
    qa_members = await get_team_qa_members(team['id'])

    if not qa_members:
        await send_or_edit_message(
            callback,
            f"📋 <b>Список QA для команды «{team['name']}»</b>\n\n"
            "❌ В вашей команде пока никто не имеет доступа к QA функциям.",
            reply_markup=cancel_keyboard()
        )
        await callback.answer()
        return

    qa_list_text = f"📋 <b>Список QA для команды «{team['name']}»</b>\n\n"

    for i, member in enumerate(qa_members, 1):
        name = member.get('full_name', f"Сотрудник {member['tg_id']}")
        username = f"@{member['username']}" if member.get('username') else "без username"
        role = member.get('role', 'не указана')

        qa_list_text += (
            f"{i}. <b>{name}</b>\n"
            f"   👤 {username}\n"
            f"   🏷️ Роль: {role}\n"
            f"   🔢 ID: <code>{member['tg_id']}</code>\n\n"
        )

    qa_list_text += f"Всего сотрудников с QA доступом: <b>{len(qa_members)}</b>"

    await send_or_edit_message(
        callback,
        qa_list_text,
        reply_markup=cancel_keyboard()
    )

    logging.info(f"PM {user_id} команды '{team['name']}' просмотрел список QA с доступом ({len(qa_members)} человек)")
    await callback.answer()

@router.callback_query(F.data == "back_to_team_management")
async def back_to_team_management(callback: CallbackQuery, state: FSMContext):
    """Возврат к меню управления командой"""
    user_id = callback.from_user.id

    team = await db_get_team_by_manager(user_id)
    if not team:
        await callback.answer(get_access_error_message("возврата к управлению командой"))
        return

    # Очищаем FSM
    await state.clear()

    await send_or_edit_message(
        callback,
        f"👨‍💼 <b>Управление командой «{team['name']}»</b>\n\n"
        "Выберите действие:",
        reply_markup=manager_keyboard_with_invite()
    )

    await callback.answer()
