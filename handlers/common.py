import logging
import json
from aiogram import Router, F
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import CommandStart, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import Message, CallbackQuery, ReplyKeyboardRemove
from aiogram.utils.markdown import hlink

from db.database import user_exists, add_user, get_user_role, get_user_ids_by_role, get_user_by_phone, \
    delete_user_by_id, get_user_phone_by_id
from keyboards.reply import (
    get_contact_keyboard, get_driver_main_keyboard,
    get_mechanic_main_keyboard, get_manager_main_keyboard,
    get_accountant_main_keyboard, get_admin_main_keyboard
)
from keyboards.inline import get_accept_policy_keyboard, DriverAvailabilityCallback
from utils.states import RegistrationState
from google_sheets import sheets_api


# --- Логика загрузки ролей ---
def load_roles():
    """Загружает роли из файла roles.json."""
    try:
        with open('roles.json', 'r', encoding='utf-8') as f:
            return json.load(f)
    except FileNotFoundError:
        logging.warning("Файл roles.json не найден. Используется пустой список ролей.")
        return {}
    except json.JSONDecodeError:
        logging.error("Ошибка декодирования файла roles.json. Файл может быть поврежден или пуст.")
        return {}


router = Router()


# === Вспомогательная функция для DRY (Don't Repeat Yourself) ===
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


# === БЛОК 1: ОСНОВНЫЕ КОМАНДЫ И НАВИГАЦИЯ ===

@router.message(CommandStart())
async def cmd_start(message: Message, state: FSMContext):
    """Обрабатывает команду /start: приветствует существующих или начинает регистрацию новых."""
    await state.clear()

    if user_exists(message.from_user.id):
        user_role = get_user_role(message.from_user.id)
        # Для существующих пользователей просто показываем их меню
        await finish_registration(message, user_role)
    else:
        # Для новых пользователей - начинаем процесс согласия с политикой
        policy_link = hlink(
            'политикой конфиденциальности (нажмите на этот текст)',
            'https://telegra.ph/SOGLASIE-NA-OBRABOTKU-PERSONALNYH-DANNYH-09-29-51'
        )
        await message.answer(
            "Добро пожаловать в систему учета!\n\n"
            "Для начала работы нам нужно убедиться, что вы — наш сотрудник. Для этого бот запросит ваш номер телефона.\n\n"
            f"Нажимая кнопку <b>«Принимаю»</b>, вы подтверждаете, что ознакомились с {policy_link} и даете согласие ООО «Башрент-Поволжье» на обработку вашего номера телефона и ФИО для рабочих целей.",
            reply_markup=get_accept_policy_keyboard(),  # <-- Наша кнопка "✅ Принимаю условия"
            disable_web_page_preview=True
        )




@router.message(F.text == "🏠 Главное меню")
async def back_to_main_menu(message: Message, state: FSMContext):
    """Обработчик кнопки "Главное меню". Сбрасывает состояние и вызывает /start."""
    await state.clear()
    await cmd_start(message, state)


# === БЛОК 2: ЛОГИКА РЕГИСТРАЦИИ ===

@router.callback_query(F.data == "accept_policy")
async def handle_accept_policy(query: CallbackQuery):
    """
    Срабатывает после нажатия на "Принимаю условия". Запрашивает номер телефона.
    """
    await query.message.edit_text("Спасибо! Теперь, пожалуйста, поделитесь вашим контактом для авторизации в системе.")
    # Отправляем новое сообщение с кнопкой запроса контакта
    await query.message.answer(
        "Нажмите на кнопку ниже, чтобы отправить свой номер.",
        reply_markup=get_contact_keyboard()
    )
    await query.answer()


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

    KNOWN_USERS = load_roles()
    role = KNOWN_USERS.get(phone_number, "Машинист")

    # Добавляем пользователя в локальную базу
    add_user(
        user_id=contact.user_id,
        phone_number=phone_number,
        full_name=message.from_user.full_name,
        role=role
    )
    logging.info(f"Пользователь сохранен в локальную БД. ID: {contact.user_id}, Телефон: {phone_number}, Роль: {role}")

    # Проверяем, является ли пользователь новым машинистом, которого нет в справочнике
    if role == "Машинист" and not sheets_api.is_driver_in_handbook(phone_number):
        await state.update_data(phone=phone_number)
        await message.answer(
            "Вы успешно прошли первичную регистрацию!\n\n"
            "Пожалуйста, введите ваши <b>Фамилию и Имя</b> для добавления в справочник.",
            reply_markup=ReplyKeyboardRemove()
        )
        await state.set_state(RegistrationState.entering_fio)
    else:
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
    add_user(user_id=message.from_user.id, phone_number=phone, full_name=fio, role="Машинист")

    driver_data = {'phone': phone, 'fio': fio}
    result = sheets_api.add_new_driver(driver_data)

    if result == "success":
        logging.info(f"Новый машинист {fio} ({phone}) автоматически добавлен в handbook.")
        await message.answer(f"Спасибо, {fio}! Ваши данные добавлены в справочник.")
    elif result == "duplicate":
        logging.warning(f"Попытка повторного авто-добавления машиниста {phone}")
        await message.answer("Ваш номер телефона уже есть в справочнике.")
    else:
        logging.error(f"Не удалось автоматически добавить нового машиниста {fio} в handbook.")
        await message.answer("Произошла ошибка при добавлении в справочник.")

    await finish_registration(message, "Машинист")


# === БЛОК 3: ОБРАБОТКА ОТВЕТОВ НА ЗАПРОСЫ (ДЛЯ МАШИНИСТОВ) ===
# Файл: handlers/common.py

# ... (импорты и роутер)

@router.callback_query(DriverAvailabilityCallback.filter())
async def handle_driver_availability(query: CallbackQuery, callback_data: DriverAvailabilityCallback):
    """Обрабатывает ответ машиниста о готовности к работе с защитой от двойных нажатий."""
    try:
        is_ready = callback_data.is_ready == "yes"

        # --- Эта логика остается без изменений ---
        user_phone = get_user_phone_by_id(query.from_user.id)
        if user_phone:
            # Обновляем статус в таблице
            sheets_api.update_driver_availability(user_phone, is_ready)

        # === НАЧАЛО ИЗМЕНЕНИЙ ===

        # 1. Оборачиваем весь блок if/else, который редактирует сообщение, в try...except
        try:
            if is_ready:
                await query.message.edit_text("Отлично! Ваш статус обновлен на 'Готов к работе'. Руководство уведомлено.")
            else:
                await query.message.edit_text("Понятно. Ваш статус обновлен. Как будете готовы — сообщите главному механику.")

        except TelegramBadRequest as e:
            # 2. Ловим ошибку и проверяем ее текст.
            # Если это ошибка "сообщение не изменено", просто игнорируем ее.
            if "message is not modified" in str(e):
                logging.info("Ignoring 'message is not modified' error, likely a double-click.")
                pass
            else:
                # Если это какая-то другая ошибка BadRequest, ее стоит залогировать
                logging.error(f"An unexpected TelegramBadRequest occurred: {e}")

        # === КОНЕЦ ИЗМЕНЕНИЙ ===

        # --- Логика уведомления руководства остается без изменений ---
        admin_ids = get_user_ids_by_role('Админ')
        mechanic_ids = get_user_ids_by_role('Механик')
        recipients = set(admin_ids + mechanic_ids)

        answer_text = "✅ Готов к работе" if is_ready else "❌ Пока не готов"
        notification_text = (f"<b>🔔 Ответ от машиниста:</b>\n\n"
                             f"<b>{query.from_user.full_name}</b> ({user_phone})\n"
                             f"на запрос о готовности ответил: <b>{answer_text}</b>")

        for user_id in recipients:
            try:
                await query.bot.send_message(user_id, notification_text)
            except Exception as e:
                # Логируем ошибку отправки, но не останавливаем процесс
                logging.warning(f"Failed to send availability notification to user {user_id}: {e}")

    except Exception as e:
        # Общий обработчик на случай других, более серьезных ошибок
        logging.error(f"An error occurred in handle_driver_availability: {e}", exc_info=True)
        # Сообщаем пользователю, что что-то пошло не так
        await query.answer("Произошла ошибка, попробуйте еще раз", show_alert=True)
    finally:
        # 3. Отвечаем на callback в любом случае, чтобы убрать "часики" с кнопки
        await query.answer()
