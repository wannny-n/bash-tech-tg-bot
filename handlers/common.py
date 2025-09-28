import logging
import json
from aiogram import Router, F
from aiogram.filters import CommandStart, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import Message, ReplyKeyboardRemove, CallbackQuery
from aiogram.utils.markdown import hlink

from db.database import user_exists, add_user, get_user_role, get_user_ids_by_role
from keyboards.reply import (
    get_contact_keyboard, get_driver_main_keyboard,
    get_mechanic_main_keyboard, get_manager_main_keyboard,
    get_accountant_main_keyboard, get_admin_main_keyboard
)
from utils.states import RegistrationState
from google_sheets import sheets_api
from keyboards.inline import DriverAvailabilityCallback
from db.database import get_user_phone_by_id

# --- Логика загрузки ролей ---
def load_roles():
    """Загружает роли из файла roles.json."""
    try:
        with open('roles.json', 'r', encoding='utf--8') as f:
            return json.load(f)
    except FileNotFoundError:
        logging.warning("Файл roles.json не найден. Используется пустой список ролей.")
        return {}
    except json.JSONDecodeError:
        logging.error("Ошибка декодирования файла roles.json. Файл может быть поврежден или пуст.")
        return {}


KNOWN_USERS = load_roles()
DEFAULT_ROLE = "Машинист"

router = Router()


# --- Вспомогательная функция для DRY (Don't Repeat Yourself) ---
async def finish_registration(message: Message, role: str):
    """Отправляет финальное сообщение и показывает нужную клавиатуру."""
    reply_markup = ReplyKeyboardRemove()
    if role == "Машинист":
        reply_markup = get_driver_main_keyboard()
    elif role == "Механик":
        reply_markup = get_mechanic_main_keyboard()
    elif role == "Менеджер":
        reply_markup = get_manager_main_keyboard()
    elif role == "Бухгалтер":
        reply_markup = get_accountant_main_keyboard()
    elif role == "Админ":
        reply_markup = get_admin_main_keyboard()

    await message.answer(
        f"✅ <b>Регистрация завершена!</b>\n"
        f"Вам присвоена роль: <b>{role}</b>.",
        reply_markup=reply_markup
    )


# --- Хендлер команды /start ---
@router.message(CommandStart())
async def cmd_start(message: Message):
    """Обрабатывает команду /start, приветствует существующих или начинает регистрацию новых."""
    if user_exists(message.from_user.id):
        user_role = get_user_role(message.from_user.id)
        await finish_registration(message, user_role)  # Используем общую функцию
    else:
        policy_link = hlink(
            'политикой конфиденциальности',
            'https://telegra.ph/Testovoe-prinyatie-politiki-09-15'
        )
        await message.answer(
            "Добро пожаловать в систему учета парка спецтехники!\n\n"
            "Для начала работы, пожалуйста, пройдите авторизацию. "
            f"Нажимая на кнопку ниже, вы соглашаетесь с {policy_link}.",
            reply_markup=get_contact_keyboard(),
            disable_web_page_preview=True
        )


# --- Логика регистрации ---
@router.message(F.contact)
async def handle_contact(message: Message, state: FSMContext):
    """
    Обрабатывает полученный контакт. Если это новый машинист,
    запускает диалог запроса ФИО.
    """
    contact = message.contact
    phone_number = contact.phone_number
    if not phone_number.startswith('+'):
        phone_number = '+' + phone_number

    # Перезагружаем роли на случай, если админ их изменил
    KNOWN_USERS = load_roles()
    role = KNOWN_USERS.get(phone_number, DEFAULT_ROLE)

    # Добавляем пользователя в локальную базу в любом случае
    add_user(
        user_id=contact.user_id,
        phone_number=phone_number,
        full_name=message.from_user.full_name,  # Пока используем имя из Telegram, потом обновим
        role=role
    )
    logging.info(f"Пользователь сохранен в локальную БД. ID: {contact.user_id}, Телефон: {phone_number}, Роль: {role}")

    # Проверяем, является ли пользователь новым машинистом
    if role == "Машинист" and not sheets_api.is_driver_in_handbook(phone_number):
        await state.update_data(phone=phone_number)
        await message.answer(
            "Вы успешно прошли первичную регистрацию!\n\n"
            "Пожалуйста, введите ваши <b>Фамилию и Имя</b> для добавления в справочник.",
            reply_markup=ReplyKeyboardRemove()
        )
        await state.set_state(RegistrationState.entering_fio)
    else:
        # Для всех остальных ролей или уже существующих машинистов - стандартное завершение
        await finish_registration(message, role)


@router.message(RegistrationState.entering_fio)
async def handle_new_driver_fio(message: Message, state: FSMContext):
    """
    Обрабатывает ФИО нового машиниста, добавляет его в handbook
    и завершает регистрацию.
    """
    fio = message.text.strip()
    user_data = await state.get_data()
    phone = user_data.get("phone")
    await state.clear()

    # Обновляем ФИО пользователя в нашей локальной базе
    add_user(
        user_id=message.from_user.id,
        phone_number=phone,
        full_name=fio,  # Обновляем на правильное ФИО
        role="Машинист"
    )

    # Готовим данные для добавления в handbook (без ставки)
    driver_data = {
        'phone': phone,
        'fio': fio,
    }

    result = sheets_api.add_new_driver(driver_data)

    if result == "success":
        logging.info(f"Новый машинист {fio} ({phone}) автоматически добавлен в handbook.")
        await message.answer(f"Спасибо, {fio}! Ваши данные добавлены в справочник.")
    elif result == "duplicate":
        logging.warning(f"Попытка повторного авто-добавления машиниста {phone}")
        await message.answer("Ваш номер телефона уже есть в справочнике.")
    else:
        logging.error(f"Не удалось автоматически добавить нового машиниста {fio} в handbook.")
        await message.answer("Произошла ошибка при добавлении в справочник. Пожалуйста, обратитесь к администратору.")

    await finish_registration(message, "Машинист")


@router.message(F.text == "🏠 Главное меню")
async def back_to_main_menu(message: Message, state: FSMContext):
    """
    Обработчик кнопки "Главное меню". Сбрасывает состояние и вызывает /start.
    """
    await state.clear()
    await cmd_start(message)


# Файл: /handlers/common.py



# Добавляем в конец файла
@router.callback_query(DriverAvailabilityCallback.filter())
async def handle_driver_availability(query: CallbackQuery, callback_data: DriverAvailabilityCallback):
    is_ready = callback_data.is_ready == "yes"

    # Обновляем статус в handbook
    user_phone = get_user_phone_by_id(query.from_user.id)
    if user_phone:
        sheets_api.update_driver_availability(user_phone, is_ready)

    # Отвечаем пользователю
    if is_ready:
        await query.message.edit_text(
            "Отлично! Ваш статус обновлен на 'Готов к работе'. Будем иметь вас в виду при распределении новых объектов.")
    else:
        await query.message.edit_text("Понятно. Ваш статус обновлен. Как будете готовы — сообщите главному механику.")

    # Уведомляем руководство об ответе
    admin_ids = get_user_ids_by_role('Админ')
    mechanic_ids = get_user_ids_by_role('Механик')
    recipients = set(admin_ids + mechanic_ids)

    answer_text = "✅ Готов к работе" if is_ready else "❌ Пока не готов"
    notification_text = (
        f"<b>🔔 Ответ от машиниста:</b>\n\n"
        f"<b>{query.from_user.full_name}</b> ({user_phone})\n"
        f"на запрос о готовности ответил: <b>{answer_text}</b>"
    )

    for user_id in recipients:
        try:
            await query.bot.send_message(user_id, notification_text)
        except Exception:
            pass

    await query.answer()