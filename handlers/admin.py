# Файл: /handlers/admin.py (НОВЫЙ ФАЙЛ)
import json
import logging
from aiogram import Router, F
from aiogram.fsm.context import FSMContext
from aiogram.types import Message, CallbackQuery, InlineKeyboardButton
from aiogram.filters import StateFilter
from aiogram.utils.keyboard import InlineKeyboardBuilder
from aiogram.filters.callback_data import CallbackData
from filters.role_filter import RoleFilter
from google_sheets import sheets_api
from utils.states import AdminUserState, AddVehicleState, EditRateState, AddDriverState # <-- Обновляем импорт
from .driver import VEHICLE_REGEX # Импортируем регулярку для госномера
import re
from db.database import get_all_users, delete_user_by_id

from .driver import start_report as proxy_start_driver_report
from .mechanic import start_mark_to as proxy_start_mechanic_to
from .manager import start_add_contragent as proxy_start_manager_add
from .accountant import start_add_payment as proxy_start_accountant_payment

# --- Вспомогательные функции для работы с roles.json ---
def load_roles():
    try:
        with open('roles.json', 'r', encoding='utf-8') as f:
            return json.load(f)
    except FileNotFoundError:
        return {}


def save_roles(roles_data):
    with open('roles.json', 'w', encoding='utf-8') as f:
        json.dump(roles_data, f, ensure_ascii=False, indent=2)


# --- Инициализация роутера ---
router = Router()
router.message.filter(RoleFilter(["Админ"]))
router.callback_query.filter(RoleFilter(["Админ"]))


# --- CallbackData ---
class UserAction(CallbackData, prefix="user_action"):
    action: str


class SelectUserToDelete(CallbackData, prefix="del_user"):
    user_id: int


# --- Начало диалога ---
@router.message(F.text == "👥 Управление пользователями")
async def manage_users_start(message: Message, state: FSMContext):
    await state.clear()

    users = get_all_users()  # Нам нужна эта функция в database.py
    text = "<b>Список зарегистрированных пользователей:</b>\n\n"
    if not users:
        text += "Пока никто не зарегистрирован."
    else:
        for user in users:
            # user - это кортеж (user_id, phone_number, full_name, role)
            text += f"👤 <b>{user[2]}</b> ({user[3]})\n📞 <code>{user[1]}</code>\n\n"

    builder = InlineKeyboardBuilder()
    builder.button(text="➕ Добавить/Изменить пользователя", callback_data=UserAction(action="add"))
    builder.button(text="➖ Удалить пользователя", callback_data=UserAction(action="delete"))
    await message.answer(text, reply_markup=builder.as_markup())
    await state.set_state(AdminUserState.choosing_action)


# --- Выбор действия: Добавить или Удалить ---
@router.callback_query(AdminUserState.choosing_action, UserAction.filter(F.action == "add"))
async def add_user_start(query: CallbackQuery, state: FSMContext):
    await query.message.edit_text("Введите номер телефона нового пользователя в формате <b>+79991234567</b>:")
    await state.set_state(AdminUserState.entering_phone_to_add)


@router.callback_query(AdminUserState.choosing_action, UserAction.filter(F.action == "delete"))
async def delete_user_start(query: CallbackQuery, state: FSMContext):
    users = get_all_users()
    if not users:
        await query.message.edit_text("Некого удалять, список пользователей пуст.")
        await state.clear()
        return

    builder = InlineKeyboardBuilder()
    for user in users:
        builder.button(text=f"❌ {user[2]} ({user[1]})", callback_data=SelectUserToDelete(user_id=user[0]))
    builder.adjust(1)

    await query.message.edit_text("Выберите пользователя для удаления:", reply_markup=builder.as_markup())
    await state.set_state(AdminUserState.choosing_user_to_delete)


# --- Логика добавления пользователя ---
@router.message(AdminUserState.entering_phone_to_add)
async def add_user_phone(message: Message, state: FSMContext):
    phone = message.text.strip()
    # Простая валидация номера
    if not phone.startswith('+') or not phone[1:].isdigit() or len(phone) != 12:
        await message.answer(
            "<b>Неверный формат номера.</b> Введите в формате <b>+79991234567</b> или напишите 'отмена'.")
        return

    await state.update_data(phone=phone)

    builder = InlineKeyboardBuilder()
    roles = ["Машинист", "Механик", "Менеджер", "Бухгалтер", "Админ"]
    for role in roles:
        builder.button(text=role, callback_data=f"set_role:{role}")
    builder.adjust(2)

    await message.answer("Отлично. Теперь выберите роль для этого пользователя:", reply_markup=builder.as_markup())
    await state.set_state(AdminUserState.choosing_role_to_add)


@router.callback_query(AdminUserState.choosing_role_to_add, F.data.startswith("set_role:"))
async def add_user_role(query: CallbackQuery, state: FSMContext):
    role = query.data.split(":")[1]
    user_data = await state.get_data()
    phone = user_data.get("phone")

    roles = load_roles()
    if role == "Машинист":
        # Если роль Машинист, удаляем его из "особого" списка, если он там был
        if phone in roles:
            del roles[phone]
    else:
        # Для остальных ролей - добавляем или обновляем
        roles[phone] = role

    save_roles(roles)
    await state.clear()
    await query.message.edit_text(
        f"✅ Готово! Пользователю с номером <b>{phone}</b> присвоена роль <b>{role}</b>.\n\nИзменения вступят в силу при следующей авторизации пользователя (команда /start).")


# --- Логика удаления пользователя ---
@router.callback_query(AdminUserState.choosing_user_to_delete, SelectUserToDelete.filter())
async def delete_user_confirm(query: CallbackQuery, callback_data: SelectUserToDelete, state: FSMContext):
    user_id_to_delete = callback_data.user_id
    await state.update_data(user_id_to_delete=user_id_to_delete)

    # ... (здесь можно было бы получить имя по ID для подтверждения, но для простоты опустим)

    builder = InlineKeyboardBuilder()
    builder.button(text="✅ Да, удалить", callback_data="confirm_delete")
    builder.button(text="❌ Нет, отмена", callback_data="cancel_delete")

    await query.message.edit_text("<b>Вы уверены, что хотите удалить этого пользователя?</b>\nЭто действие необратимо.",
                                  reply_markup=builder.as_markup())
    await state.set_state(AdminUserState.confirming_delete)


@router.callback_query(AdminUserState.confirming_delete, F.data == "confirm_delete")
async def delete_user_execute(query: CallbackQuery, state: FSMContext):
    user_data = await state.get_data()
    user_id = user_data.get("user_id_to_delete")

    # Сначала удаляем из sqlite
    deleted_count = delete_user_by_id(user_id)

    # Потом можно было бы почистить roles.json, но это усложнит логику.
    # Пользователь просто не сможет зайти, так как его нет в базе.

    await state.clear()
    if deleted_count > 0:
        await query.message.edit_text("✅ Пользователь успешно удален.")
    else:
        await query.message.edit_text("❗️ Ошибка: пользователь не найден в базе для удаления.")


@router.callback_query(AdminUserState.confirming_delete, F.data == "cancel_delete")
async def delete_user_cancel(query: CallbackQuery, state: FSMContext):
    await state.clear()
    await query.message.edit_text("Удаление отменено.")


# --- Новые CallbackData ---
class HandbookAction(CallbackData, prefix="hb_action"):
    action: str


class SelectDriverToEdit(CallbackData, prefix="edit_driver"):
    row_num: int


# === НАЧАЛО НОВОГО ДИАЛОГА УПРАВЛЕНИЯ СПРАВОЧНИКАМИ ===

# Файл: /handlers/admin.py

# ... (код до manage_handbook_start) ...

@router.message(F.text == "🚛 Управление справочниками")
async def manage_handbook_start(message: Message, state: FSMContext):
    await state.clear()

    text = "Выберите действие для управления справочниками:"
    builder = InlineKeyboardBuilder()
    builder.button(text="➕ Добавить технику", callback_data=HandbookAction(action="add_vehicle"))
    # === ИЗМЕНЕНИЕ: Добавляем новую кнопку ===
    builder.button(text="➕ Добавить машиниста", callback_data=HandbookAction(action="add_driver"))
    builder.button(text="✏️ Изменить ставку машиниста", callback_data=HandbookAction(action="edit_rate"))
    builder.adjust(1)  # Все кнопки в один столбец для наглядности

    await message.answer(text, reply_markup=builder.as_markup())
# --- Ветвь 1: Добавление техники ---

@router.callback_query(HandbookAction.filter(F.action == "add_vehicle"))
async def add_vehicle_start(query: CallbackQuery, state: FSMContext):
    await state.set_state(AddVehicleState.entering_gos_nomer)
    await query.message.edit_text("Введите госномер новой техники (например, А123АА102):")


@router.message(AddVehicleState.entering_gos_nomer)
async def add_vehicle_gosnomer(message: Message, state: FSMContext):
    gos_nomer = message.text.upper().strip()
    if not re.fullmatch(VEHICLE_REGEX, gos_nomer):
        await message.answer("<b>Неверный формат госномера.</b> Попробуйте еще раз.")
        return

    await state.update_data(gos_nomer=gos_nomer)
    await state.set_state(AddVehicleState.entering_model)
    await message.answer("Отлично. Теперь введите модель техники (например, Экскаватор JCB):")


@router.message(AddVehicleState.entering_model)
async def add_vehicle_model(message: Message, state: FSMContext):
    await state.update_data(model=message.text.strip())
    await state.set_state(AddVehicleState.entering_fuel_norm)
    await message.answer("Принято. Теперь введите норму расхода топлива (л/час), например, 8.5:")


@router.message(AddVehicleState.entering_fuel_norm)
async def add_vehicle_fuel_norm(message: Message, state: FSMContext):
    try:
        fuel_norm = float(message.text.strip().replace(',', '.'))
        await state.update_data(fuel_norm=fuel_norm)

        all_data = await state.get_data()
        await state.clear()

        result = sheets_api.add_vehicle_to_handbook(all_data)

        if result == "success":
            await message.answer(
                f"✅ Техника <b>{all_data.get('gos_nomer')}</b> успешно добавлена в справочник и трекер ТО.")
        elif result == "duplicate":
            await message.answer(
                f"❗️ Техника с госномером <b>{all_data.get('gos_nomer')}</b> уже существует в справочнике.")
        else:
            await message.answer("❗️ Произошла ошибка при добавлении техники.")

    except (ValueError, TypeError):
        await message.answer("<b>Неверный формат.</b> Введите число, например, 8.5")


# --- Ветвь 2: Изменение ставки машиниста ---

@router.callback_query(HandbookAction.filter(F.action == "edit_rate"))
async def edit_rate_start(query: CallbackQuery, state: FSMContext):
    drivers = sheets_api.get_all_drivers_from_handbook()
    if not drivers:
        await query.message.edit_text("В справочнике не найдено машинистов.")
        return

    builder = InlineKeyboardBuilder()
    for driver in drivers:
        # === ГЛАВНОЕ ИСПРАВЛЕНИЕ ЗДЕСЬ ===
        # Теперь мы обращаемся к данным по индексам, а не по ключам
        # И добавляем проверку, что в строке достаточно элементов

        # 'name' находится по индексу 1, 'rate' по индексу 2
        driver_name = driver.get('name', 'Имя не найдено')
        driver_rate = driver.get('rate', 0)
        row_num = driver.get('row_num')

        # Пропускаем, если нет номера строки (на всякий случай)
        if not row_num:
            continue

        builder.button(
            text=f"{driver_name} (текущая: {driver_rate} руб/ч)",
            callback_data=SelectDriverToEdit(row_num=row_num)
        )
    builder.adjust(1)

    await query.message.edit_text("Выберите машиниста, чтобы изменить его ставку:", reply_markup=builder.as_markup())
    await state.set_state(EditRateState.choosing_driver)


@router.callback_query(EditRateState.choosing_driver, SelectDriverToEdit.filter())
async def edit_rate_choose_driver(query: CallbackQuery, callback_data: SelectDriverToEdit, state: FSMContext):
    await state.update_data(row_num=callback_data.row_num)

    # Получаем имя из текста кнопки для красивого ответа
    driver_name = ""
    for row in query.message.reply_markup.inline_keyboard:
        button = row[0]
        if button.callback_data == callback_data.pack():
            driver_name = button.text.split(' (')[0]
            break

    await state.update_data(driver_name=driver_name)
    await query.message.edit_text(f"Выбран: <b>{driver_name}</b>.\nВведите новую часовую ставку (только число):")
    await state.set_state(EditRateState.entering_new_rate)


@router.message(EditRateState.entering_new_rate)
async def edit_rate_enter_new_rate(message: Message, state: FSMContext):
    try:
        new_rate = float(message.text.strip().replace(',', '.'))
        user_data = await state.get_data()

        success = sheets_api.update_driver_rate(user_data['row_num'], new_rate)

        if success:
            await message.answer(
                f"✅ Ставка для <b>{user_data['driver_name']}</b> успешно обновлена на <b>{new_rate}</b> руб/час.")
        else:
            await message.answer("❗️ Произошла ошибка при обновлении ставки.")

        await state.clear()

    except (ValueError, TypeError):
        await message.answer("<b>Неверный формат.</b> Введите число, например, 500.")


# === НАЧАЛО НОВОЙ ВЕТКИ ДИАЛОГА: Добавление машиниста ===

@router.callback_query(HandbookAction.filter(F.action == "add_driver"))
async def add_driver_start(query: CallbackQuery, state: FSMContext):
    await state.set_state(AddDriverState.entering_phone)
    await query.message.edit_text("Введите номер телефона нового машиниста в формате <b>+79991234567</b>:")


@router.message(AddDriverState.entering_phone)
async def add_driver_phone(message: Message, state: FSMContext):
    phone = message.text.strip()
    if not phone.startswith('+') or not phone[1:].isdigit() or len(phone) != 12:
        await message.answer("<b>Неверный формат номера.</b> Введите в формате <b>+79991234567</b>.")
        return

    await state.update_data(phone=phone)
    await state.set_state(AddDriverState.entering_fio)
    await message.answer("Отлично. Теперь введите ФИО машиниста (например, Иванов Иван Иванович):")


@router.message(AddDriverState.entering_fio)
async def add_driver_fio(message: Message, state: FSMContext):
    await state.update_data(fio=message.text.strip())
    await state.set_state(AddDriverState.entering_rate)
    await message.answer("Принято. Теперь введите часовую ставку машиниста (только число):")


@router.message(AddDriverState.entering_rate)
async def add_driver_rate(message: Message, state: FSMContext):
    try:
        rate = float(message.text.strip().replace(',', '.'))
        await state.update_data(rate=rate)

        all_data = await state.get_data()
        await state.clear()

        result = sheets_api.add_driver_to_handbook(all_data)

        if result == "success":
            await message.answer(
                f"✅ Машинист <b>{all_data.get('fio')}</b> успешно добавлен в справочник.\n\n"
                f"Теперь ему нужно запустить бота и пройти авторизацию по номеру <code>{all_data.get('phone')}</code>, чтобы система его зарегистрировала."
            )
        elif result == "duplicate":
            await message.answer(
                f"❗️ Машинист с номером телефона <b>{all_data.get('phone')}</b> уже существует в справочнике.")
        else:
            await message.answer("❗️ Произошла ошибка при добавлении машиниста.")

    except (ValueError, TypeError):
        await message.answer("<b>Неверный формат.</b> Введите число, например, 500.")


@router.message(F.text == "🕹️ Режим Админа")
async def admin_god_mode_start(message: Message):
    """
    Показывает Админу инлайн-клавиатуру с выбором действий от лица других ролей.
    """
    builder = InlineKeyboardBuilder()
    builder.button(text="📝 Сдать отчет (от лица Машиниста)", callback_data="proxy:driver_report")
    builder.button(text="✅ Отметить ТО (от лица Механика)", callback_data="proxy:mechanic_to")
    builder.button(text="➕ Добавить объект (от лица Менеджера)", callback_data="proxy:manager_add")
    builder.button(text="💸 Внести оплату (от лица Бухгалтера)", callback_data="proxy:accountant_pay")
    builder.adjust(1)

    await message.answer(
        "<b>🕹️ Режим Админа</b>\n\n"
        "Выберите действие, которое хотите выполнить. "
        "Все фильтры ролей для вас будут отключены.",
        reply_markup=builder.as_markup()
    )


# --- "Прокси"-хендлеры, которые перенаправляют на нужные диалоги ---

@router.callback_query(F.data == "proxy:driver_report")
async def proxy_driver_report(query: CallbackQuery, state: FSMContext):
    """Вызывает стартовый хендлер для отчета машиниста."""
    # query.message - это сообщение, где была кнопка. Оно идеально подходит.
    # state - контекст FSM, который просто передается дальше.
    await query.message.answer("Вы перешли в режим Машиниста для сдачи отчета.")
    await query.answer()  # Закрываем "часики" на кнопке
    await proxy_start_driver_report(query.message, state)


@router.callback_query(F.data == "proxy:mechanic_to")
async def proxy_mechanic_to(query: CallbackQuery, state: FSMContext):
    """Вызывает стартовый хендлер для отметки ТО механика."""
    await query.message.answer("Вы перешли в режим Механика для отметки ТО.")
    await query.answer()
    await proxy_start_mechanic_to(query.message, state)


@router.callback_query(F.data == "proxy:manager_add")
async def proxy_manager_add(query: CallbackQuery, state: FSMContext):
    """Вызывает стартовый хендлер для добавления объекта менеджера."""
    await query.message.answer("Вы перешли в режим Менеджера для добавления объекта.")
    await query.answer()
    await proxy_start_manager_add(query.message, state)


@router.callback_query(F.data == "proxy:accountant_pay")
async def proxy_accountant_pay(query: CallbackQuery, state: FSMContext):
    """Вызывает стартовый хендлер для внесения оплаты бухгалтера."""
    await query.message.answer("Вы перешли в режим Бухгалтера для внесения оплаты.")
    await query.answer()
    await proxy_start_accountant_payment(query.message, state)