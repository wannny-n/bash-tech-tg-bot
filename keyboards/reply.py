from aiogram.types import ReplyKeyboardMarkup, KeyboardButton

def get_contact_keyboard() -> ReplyKeyboardMarkup:
    """Создает клавиатуру с кнопкой запроса контакта."""
    contact_button = KeyboardButton(
        text="📱 Отправить мой номер телефона",
        request_contact=True
    )
    # resize_keyboard=True делает кнопки компактнее
    # one_time_keyboard=True скрывает клавиатуру после нажатия
    return ReplyKeyboardMarkup(
        keyboard=[[contact_button]],
        resize_keyboard=True,
        one_time_keyboard=True
    )


# --- ОБЩАЯ КНОПКА ---
main_menu_button = KeyboardButton(text="🏠 Главное меню")


def get_driver_main_keyboard() -> ReplyKeyboardMarkup:
    report_button = KeyboardButton(text="📝 Сдать отчет")
    summary_button = KeyboardButton(text="📊 Итоги за месяц")
    waybill_button = KeyboardButton(text="📄 Сдать путевой лист")  # <-- НОВАЯ КНОПКА

    return ReplyKeyboardMarkup(
        keyboard=[
            [report_button, summary_button],
            [waybill_button],  # <-- ДОБАВЛЯЕМ
            [main_menu_button]
        ],
        resize_keyboard=True
    )

def get_trawl_driver_main_keyboard() -> ReplyKeyboardMarkup:
    report_button = KeyboardButton(text="📝 Сдать отчет")
    summary_button = KeyboardButton(text="📊 Итoги за месяц")
    waybill_button = KeyboardButton(text="📄 Сдать путевой лист")
    mark_to_button = KeyboardButton(text="✅ Отметить ТО")# <-- НОВАЯ КНОПКА

    return ReplyKeyboardMarkup(
        keyboard=[
            [report_button, summary_button],
            [waybill_button, mark_to_button],  # <-- ДОБАВЛЯЕМ
            [main_menu_button]
        ],
        resize_keyboard=True
    )

def get_mechanic_main_keyboard() -> ReplyKeyboardMarkup:
    check_to_button = KeyboardButton(text="🛠️ Статус ТО")
    mark_to_button = KeyboardButton(text="✅ Отметить ТО")

    return ReplyKeyboardMarkup(
        keyboard=[
            [check_to_button, mark_to_button],
            [main_menu_button]  # <-- ДОБАВЛЯЕМ
        ],
        resize_keyboard=True
    )


# Файл: /keyboards/reply.py
new_contract_button = KeyboardButton(text="➕ Новый договор")
def get_manager_main_keyboard() -> ReplyKeyboardMarkup:
    """Создает новую, мощную клавиатуру для Менеджера."""

    edit_contract_button = KeyboardButton(text="✏️ Изменить договор")
    add_payment_button = KeyboardButton(text="💸 Провести оплату")
    correct_hours_button = KeyboardButton(text="🔧 Скорректировать часы")  # <-- НОВАЯ

    return ReplyKeyboardMarkup(
        keyboard=[
            [new_contract_button],
            [edit_contract_button, add_payment_button],
            [correct_hours_button],  # <-- НОВАЯ
            [main_menu_button]
        ],
        resize_keyboard=True
    )
def get_accountant_main_keyboard() -> ReplyKeyboardMarkup:
    add_payment_button = KeyboardButton(text="💸 Внести оплату")
    pay_command=KeyboardButton(text="🧾 Закрыть командировочные")
    pay_oversized = KeyboardButton(text="💸 Оплатить негабарит")
    edit_contract_button = KeyboardButton(text="✏️ Изменить договор")
    correct_hours_button = KeyboardButton(text="🔧 Скорректировать часы")

    return ReplyKeyboardMarkup(
        keyboard=[
            [add_payment_button],
            [pay_command],
            [new_contract_button],
            [correct_hours_button],
            [edit_contract_button],
            [pay_oversized],
            [main_menu_button]
            # <-- ДОБАВЛЯЕМ
        ],
        resize_keyboard=True
    )


def get_admin_main_keyboard() -> ReplyKeyboardMarkup:
    manage_users_button = KeyboardButton(text="👥 Управление пользователями")
    manage_handbook_button = KeyboardButton(text="🚛 Управление справочниками")
    god_mode_button = KeyboardButton(text="🕹️ Режим Админа")
    broadcast = KeyboardButton(text="📢 Рассылка")

    return ReplyKeyboardMarkup(
        keyboard=[
            [manage_users_button],
            [manage_handbook_button],
            [god_mode_button],
            [main_menu_button],
            [broadcast]# <-- ДОБАВЛЯЕМ
        ],
        resize_keyboard=True
    )