# Файл: /handlers/common.py (ПОЛНАЯ ВЕРСИЯ С ЛОГИРОВАНИЕМ)
import json
import logging
from aiogram import Router, F
from aiogram.filters import CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import Message, ReplyKeyboardRemove
from aiogram.utils.markdown import hlink

from db.database import user_exists, add_user, get_user_role
from keyboards.reply import (get_contact_keyboard, get_driver_main_keyboard, get_mechanic_main_keyboard,
                             get_manager_main_keyboard, get_accountant_main_keyboard, get_admin_main_keyboard)

def load_roles():
    try:
        with open('roles.json', 'r', encoding='utf-8') as f:
            return json.load(f)
    except FileNotFoundError:
        return {} # Если файла нет, возвращаем пустой словарь

KNOWN_USERS = load_roles()
DEFAULT_ROLE = "Машинист"

router = Router()


@router.message(CommandStart())
async def cmd_start(message: Message):
    if user_exists(message.from_user.id):
        user_role = get_user_role(message.from_user.id)

        reply_markup = None
        if user_role == "Машинист":
            reply_markup = get_driver_main_keyboard()
        elif user_role == "Механик":
            reply_markup = get_mechanic_main_keyboard()
        elif user_role == "Менеджер":
            reply_markup = get_manager_main_keyboard()
        elif user_role == "Бухгалтер":
            reply_markup = get_accountant_main_keyboard()
        elif user_role == "Админ":
            reply_markup = get_admin_main_keyboard()


        await message.answer(
            f"Здравствуйте, {message.from_user.full_name}!\n"
            f"Вы уже авторизованы в системе с ролью: <b>{user_role}</b>.",
            reply_markup=reply_markup
        )
    else:
        # === ГЛАВНОЕ ИЗМЕНЕНИЕ ЗДЕСЬ ===

        # 2. Создаем ссылку
        policy_link = hlink(
            'политикой конфиденциальности',
            'https://telegra.ph/Testovoe-prinyatie-politiki-09-15'
        )

        # 3. Формируем и отправляем новое сообщение
        await message.answer(
            "Добро пожаловать в систему учета парка спецтехники!\n\n"
            "Для начала работы, пожалуйста, пройдите авторизацию. "
            f"Нажимая на кнопку ниже, вы соглашаетесь с {policy_link}.",
            reply_markup=get_contact_keyboard(),
            disable_web_page_preview=True  # <-- 4. Отключаем предпросмотр, чтобы было красиво
        )

@router.message(F.contact)
async def handle_contact(message: Message):

    contact = message.contact
    phone_number = contact.phone_number

    if not phone_number.startswith('+'):
        phone_number = '+' + phone_number
    KNOWN_USERS = load_roles()
    role = KNOWN_USERS.get(phone_number, DEFAULT_ROLE)

    add_user(
        user_id=contact.user_id,
        phone_number=phone_number,
        full_name=message.from_user.full_name,
        role=role
    )
    logging.info(f"Пользователь зарегистрирован/обновлен. ID: {contact.user_id}, Телефон: {phone_number}, Роль: {role}")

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
        f"✅ Авторизация прошла успешно!\n\n"
        f"Ваш номер: {phone_number}\n"
        f"Вам присвоена роль: <b>{role}</b>.",
        reply_markup=reply_markup
    )

# Файл: /handlers/common.py

# ... (весь предыдущий код) ...

# === НАЧАЛО ВСТАВКИ ===

@router.message(F.text == "🏠 Главное меню")
async def back_to_main_menu(message: Message, state: FSMContext):
    """
    Обработчик кнопки "Главное меню".
    Сбрасывает состояние и вызывает /start.
    """
    await state.clear()
    await cmd_start(message)

# === КОНЕЦ ВСТАВКИ ===