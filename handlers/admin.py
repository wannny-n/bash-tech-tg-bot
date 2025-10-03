import json
import logging
import re
from aiogram import Router, F, Bot
from aiogram.fsm.context import FSMContext
from aiogram.types import Message, CallbackQuery
from aiogram.filters import StateFilter
from aiogram.utils.keyboard import InlineKeyboardBuilder
from aiogram.filters.callback_data import CallbackData
from aiogram.utils.markdown import hlink

from filters.role_filter import RoleFilter
from google_sheets import sheets_api
from utils.states import AdminUserState, AddVehicleState, EditRateState, AddDriverState
from db.database import get_all_users, delete_user_by_id
from keyboards.reply import get_contact_keyboard

# Импортируем стартовые функции из других хендлеров для "Режима Админа"
from .driver import start_report as proxy_start_driver_report
from .mechanic import start_mark_to as proxy_start_mechanic_to
from .manager import (
    start_new_contract as proxy_start_manager_add,
    start_manage_objects as proxy_start_manager_manage,
    start_correct_hours as proxy_start_manager_correct,
    start_edit_contract as proxy_start_manager_edit
)
from .accountant import (
    start_add_payment as proxy_start_accountant_payment,
    start_close_trip_payment as proxy_start_accountant_close_trip # <-- НОВАЯ СТРОКА
)
from .driver import WaybillDecision

# --- Вспомогательные функции для работы с roles.json ---
def load_roles():
    """Загружает роли из файла roles.json."""
    try:
        with open('roles.json', 'r', encoding='utf-8') as f:
            return json.load(f)
    except FileNotFoundError:
        return {}


def save_roles(roles_data):
    """Сохраняет роли в файл roles.json."""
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


class HandbookAction(CallbackData, prefix="hb_action"):
    action: str


class SelectVehicleTypeToEdit(CallbackData, prefix="edit_v_type"):
    v_type: str


# === БЛОК 1: УПРАВЛЕНИЕ ПОЛЬЗОВАТЕЛЯМИ ===

@router.message(F.text == "👥 Управление пользователями")
async def manage_users_start(message: Message, state: FSMContext):
    await state.clear()

    users = get_all_users()
    text = "<b>Список зарегистрированных пользователей:</b>\n\n"
    if not users:
        text += "Пока никто не зарегистрирован."
    else:
        for user in users:
            text += f"👤 <b>{user[2]}</b> ({user[3]})\n📞 <code>{user[1]}</code>\n\n"

    builder = InlineKeyboardBuilder()
    builder.button(text="➕ Добавить/Изменить пользователя", callback_data=UserAction(action="add"))
    builder.button(text="➖ Удалить пользователя", callback_data=UserAction(action="delete"))
    builder.button(text="👁️ Показать приветствие для новых", callback_data=UserAction(action="show_welcome"))
    builder.adjust(1)

    await message.answer(text, reply_markup=builder.as_markup())
    await state.set_state(AdminUserState.choosing_action)


@router.callback_query(AdminUserState.choosing_action, UserAction.filter(F.action == "show_welcome"))
async def show_welcome_message(query: CallbackQuery, state: FSMContext):
    policy_link = hlink('политикой конфиденциальности', 'https://telegra.ph/Testovoe-prinyatie-politiki-09-15')
    welcome_text = (
        "--- (Это предпросмотр для Админа) ---\n\n"
        "Добро пожаловать в систему учета парка спецтехники!\n\n"
        "Для начала работы, пожалуйста, пройдите авторизацию. "
        f"Нажимая на кнопку ниже, вы соглашаетесь с {policy_link}."
    )
    await query.message.answer(
        welcome_text,
        reply_markup=get_contact_keyboard(),
        disable_web_page_preview=True
    )
    await query.answer()


@router.callback_query(AdminUserState.choosing_action, UserAction.filter(F.action == "add"))
async def add_user_start(query: CallbackQuery, state: FSMContext):
    await query.message.edit_text("Введите номер телефона нового пользователя в формате <b>+79991234567</b>:")
    await state.set_state(AdminUserState.entering_phone_to_add)


@router.message(AdminUserState.entering_phone_to_add)
async def add_user_phone(message: Message, state: FSMContext):
    phone = message.text.strip()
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
        if phone in roles: del roles[phone]
    else:
        roles[phone] = role

    save_roles(roles)
    await state.clear()
    await query.message.edit_text(
        f"✅ Готово! Пользователю с номером <b>{phone}</b> присвоена роль <b>{role}</b>.\n\n"
        "Изменения вступят в силу при следующей авторизации пользователя (команда /start)."
    )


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


@router.callback_query(AdminUserState.choosing_user_to_delete, SelectUserToDelete.filter())
async def delete_user_confirm(query: CallbackQuery, callback_data: SelectUserToDelete, state: FSMContext):
    user_id_to_delete = callback_data.user_id
    await state.update_data(user_id_to_delete=user_id_to_delete)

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
    deleted_count = delete_user_by_id(user_id)
    await state.clear()
    if deleted_count > 0:
        await query.message.edit_text("✅ Пользователь успешно удален.")
    else:
        await query.message.edit_text("❗️ Ошибка: пользователь не найден в базе для удаления.")


@router.callback_query(AdminUserState.confirming_delete, F.data == "cancel_delete")
async def delete_user_cancel(query: CallbackQuery, state: FSMContext):
    await state.clear()
    await query.message.edit_text("Удаление отменено.")


# === БЛОК 2: УПРАВЛЕНИЕ СПРАВОЧНИКАМИ ===

@router.message(F.text == "🚛 Управление справочниками")
async def manage_handbook_start(message: Message, state: FSMContext):
    await state.clear()

    text = "Выберите действие для управления справочниками:"
    builder = InlineKeyboardBuilder()
    builder.button(text="➕ Добавить технику", callback_data=HandbookAction(action="add_vehicle"))
    builder.button(text="➕ Добавить машиниста", callback_data=HandbookAction(action="add_driver"))
    builder.button(text="✏️ Изменить ставку типа техники", callback_data=HandbookAction(action="edit_rate"))
    builder.adjust(1)

    await message.answer(text, reply_markup=builder.as_markup())


# --- Ветвь 2.1: Добавление техники ---
@router.callback_query(HandbookAction.filter(F.action == "add_vehicle"))
async def add_vehicle_start(query: CallbackQuery, state: FSMContext):
    await state.set_state(AddVehicleState.entering_gos_nomer)
    await query.message.edit_text("Введите госномер новой техники (например, К8506):")


@router.message(AddVehicleState.entering_gos_nomer)
async def add_vehicle_gosnomer(message: Message, state: FSMContext):
    gos_nomer = message.text.upper().strip()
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
        fuel_norm = sheets_api.to_float(message.text)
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


# --- Ветвь 2.2: Добавление машиниста ---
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
        rate = sheets_api.to_float(message.text)
        await state.update_data(rate=rate)

        all_data = await state.get_data()
        await state.clear()
        result = sheets_api.add_driver_to_handbook(all_data)

        if result == "success":
            await message.answer(f"✅ Машинист <b>{all_data.get('fio')}</b> успешно добавлен в справочник.")
        elif result == "duplicate":
            await message.answer(f"❗️ Машинист с номером <b>{all_data.get('phone')}</b> уже существует в справочнике.")
        else:
            await message.answer("❗️ Произошла ошибка при добавлении машиниста.")
    except (ValueError, TypeError):
        await message.answer("<b>Неверный формат.</b> Введите число, например, 500.")


# --- Ветвь 2.3: Изменение ставки типа техники ---
@router.callback_query(HandbookAction.filter(F.action == "edit_rate"))
async def edit_type_rate_start(query: CallbackQuery, state: FSMContext):
    vehicle_types = sheets_api.get_vehicle_types()
    if not vehicle_types:
        await query.message.edit_text("В справочнике не найдены типы техники.")
        return

    builder = InlineKeyboardBuilder()
    for v_type in vehicle_types:
        builder.button(
            text=v_type['type'],
            callback_data=SelectVehicleTypeToEdit(v_type=v_type['type'])
        )
    builder.adjust(1)

    await query.message.edit_text("Выберите тип техники, чтобы изменить его зарплатную ставку:",
                                  reply_markup=builder.as_markup())
    await state.set_state(EditRateState.choosing_driver)


@router.callback_query(EditRateState.choosing_driver, SelectVehicleTypeToEdit.filter())
async def edit_type_rate_choose_type(query: CallbackQuery, callback_data: SelectVehicleTypeToEdit, state: FSMContext):
    v_type = callback_data.v_type
    await state.update_data(vehicle_type=v_type)

    await query.message.edit_text(
        f"Выбран тип: <b>{v_type}</b>.\nВведите новую часовую ставку для этого типа (только число):")
    await state.set_state(EditRateState.entering_new_rate)


@router.message(EditRateState.entering_new_rate)
async def edit_type_rate_enter_new_rate(message: Message, state: FSMContext):
    try:
        new_rate = sheets_api.to_float(message.text)
        user_data = await state.get_data()
        vehicle_type = user_data['vehicle_type']

        success = sheets_api.update_vehicle_type_rate(vehicle_type, new_rate)

        if success:
            await message.answer(
                f"✅ Ставка для типа <b>{vehicle_type}</b> успешно обновлена на <b>{new_rate}</b> руб/час.")
        else:
            await message.answer("❗️ Произошла ошибка при обновлении ставки.")

        await state.clear()
    except (ValueError, TypeError):
        await message.answer("<b>Неверный формат.</b> Введите число, например, 500.")


# === БЛОК 3: РЕЖИМ АДМИНА ("РЕЖИМ БОГА") ===

@router.message(F.text == "🕹️ Режим Админа")
async def admin_god_mode_start(message: Message):
    builder = InlineKeyboardBuilder()
    builder.button(text="📝 Сдать отчет (Машинист)", callback_data="proxy:driver_report")
    builder.button(text="✅ Отметить ТО (Механик)", callback_data="proxy:mechanic_to")

    # Функции менеджера
    builder.button(text="➕ Новый договор (Менеджер)", callback_data="proxy:manager_add")
    builder.button(text="🗂️ Управление объектами (Менеджер)", callback_data="proxy:manager_manage")
    builder.button(text="🔧 Скорректировать часы (Менеджер)", callback_data="proxy:manager_correct")
    builder.button(text="✏️ Изменить договор (Менеджер)", callback_data="proxy:manager_edit")


    builder.button(text="💸 Внести оплату (Бухгалтер)", callback_data="proxy:accountant_pay")
    builder.button(text="🧾 Закрыть командировочные (Бухгалтер)", callback_data="proxy:accountant_close_trip")

    builder.adjust(1)

    await message.answer(
        "<b>🕹️ Режим Админа</b>\n\n"
        "Выберите действие, которое хотите выполнить.",
        reply_markup=builder.as_markup()
    )


@router.callback_query(F.data == "proxy:driver_report")
async def proxy_driver_report(query: CallbackQuery, state: FSMContext):
    await query.message.answer("Вы перешли в режим Машиниста для сдачи отчета.")
    await query.answer()
    await proxy_start_driver_report(query.message, state)


@router.callback_query(F.data == "proxy:mechanic_to")
async def proxy_mechanic_to(query: CallbackQuery, state: FSMContext):
    await query.message.answer("Вы перешли в режим Механика для отметки ТО.")
    await query.answer()
    await proxy_start_mechanic_to(query.message, state)


@router.callback_query(F.data == "proxy:manager_add")
async def proxy_manager_add(query: CallbackQuery, state: FSMContext):
    await query.message.answer("Вы перешли в режим Менеджера для добавления объекта.")
    await query.answer()
    await proxy_start_manager_add(query.message, state)


@router.callback_query(F.data == "proxy:accountant_pay")
async def proxy_accountant_pay(query: CallbackQuery, state: FSMContext):
    await query.message.answer("Вы перешли в режим Бухгалтера для внесения оплаты.")
    await query.answer()
    await proxy_start_accountant_payment(query.message, state)


@router.callback_query(WaybillDecision.filter(F.action == "approve"))
async def approve_waybill(query: CallbackQuery, callback_data: WaybillDecision, bot: Bot):
    """Обрабатывает принятие путевого листа."""
    driver_id = callback_data.driver_id

    # Редактируем сообщение у админа, убирая кнопки
    await query.message.edit_caption(caption=query.message.caption + "\n\n<b>✅ ПРИНЯТО</b> (администратором)")

    # Опционально: можно отправить уведомление машинисту, что его лист принят
    try:
        await bot.send_message(driver_id, "👍 Ваш путевой лист был принят администратором.")
    except Exception as e:
        logging.warning(f"Не удалось отправить уведомление о принятии путевого листа машинисту {driver_id}: {e}")

    await query.answer("Статус обновлен: ПРИНЯТО")


@router.callback_query(WaybillDecision.filter(F.action == "reject"))
async def reject_waybill(query: CallbackQuery, callback_data: WaybillDecision, bot: Bot):
    """Обрабатывает отклонение путевого листа."""
    driver_id = callback_data.driver_id

    # Редактируем сообщение у админа
    await query.message.edit_caption(caption=query.message.caption + "\n\n<b>❌ ОТКЛОНЕНО</b> (администратором)")

    # Формируем и отправляем сообщение машинисту
    rejection_text = (
        "❗️ <b>Ваш путевой лист был отклонен.</b>\n\n"
        "<u>Возможные причины:</u>\n"
        "- Фотографии нечеткие, данные не читаются.\n"
        "- Документ сфотографирован не полностью.\n"
        "- Не соблюдены условия съемки (темный фон, ровное освещение).\n\n"
        "Пожалуйста, сделайте новые, более качественные фотографии и сдайте путевой лист заново."
    )

    try:
        await bot.send_message(driver_id, rejection_text)
    except Exception as e:
        logging.warning(f"Не удалось отправить уведомление об отклонении путевого листа машинисту {driver_id}: {e}")

    await query.answer("Статус обновлен: ОТКЛОНЕНО. Уведомление отправлено машинисту.")

@router.callback_query(F.data == "proxy:manager_add")
async def proxy_manager_add(query: CallbackQuery, state: FSMContext):
    await query.message.answer("Вы перешли в режим Менеджера для добавления нового договора.")
    await query.answer()
    await proxy_start_manager_add(query.message, state)

@router.callback_query(F.data == "proxy:manager_manage")
async def proxy_manager_manage(query: CallbackQuery, state: FSMContext):
    await query.message.answer("Вы перешли в режим Менеджера для управления объектами.")
    await query.answer()
    await proxy_start_manager_manage(query.message, state)

@router.callback_query(F.data == "proxy:manager_correct")
async def proxy_manager_correct(query: CallbackQuery, state: FSMContext):
    await query.message.answer("Вы перешли в режим Менеджера для корректировки часов.")
    await query.answer()
    await proxy_start_manager_correct(query.message, state)

@router.callback_query(F.data == "proxy:manager_edit")
async def proxy_manager_edit(query: CallbackQuery, state: FSMContext):
    await query.message.answer("Вы перешли в режим Менеджера для изменения договора.")
    await query.answer()
    await proxy_start_manager_edit(query.message, state)

@router.callback_query(F.data == "proxy:accountant_close_trip")
async def proxy_accountant_close_trip(query: CallbackQuery, state: FSMContext):
    await query.message.answer("Вы перешли в режим Бухгалтера для закрытия командировочных.")
    await query.answer()
    await proxy_start_accountant_close_trip(query.message, state)
