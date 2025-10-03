# Файл: /keyboards/inline.py (ПОЛНАЯ ВЕРСИЯ)

from aiogram.filters.callback_data import CallbackData
from aiogram.utils.keyboard import InlineKeyboardBuilder


# --- Фабрики CallbackData для машиниста ---
class DayTypeCallback(CallbackData, prefix="day_type"):
    type: str  # work, repair, work_repair, downtime, day_off


class DowntimeCallback(CallbackData, prefix="downtime"):
    type: str  # on_site, go_home


# --- Функции для создания клавиатур для машиниста ---
def get_day_type_keyboard():
    builder = InlineKeyboardBuilder()
    builder.button(text="1. Работа", callback_data=DayTypeCallback(type="work"))
    builder.button(text="2. Ремонт", callback_data=DayTypeCallback(type="repair"))
    builder.button(text="3. Работа + Ремонт", callback_data=DayTypeCallback(type="work_repair"))
    builder.button(text="4. Простой", callback_data=DayTypeCallback(type="downtime"))
    builder.button(text="5. Выходной", callback_data=DayTypeCallback(type="day_off"))
    builder.adjust(1)
    return builder.as_markup()


def get_downtime_keyboard():
    builder = InlineKeyboardBuilder()
    builder.button(text="На объекте", callback_data=DowntimeCallback(type="on_site"))
    builder.button(text="Уехал домой", callback_data=DowntimeCallback(type="go_home"))
    builder.adjust(1)
    return builder.as_markup()


# --- Фабрики CallbackData для механика ---
class SelectVehicleForTO(CallbackData, prefix="select_to_vehicle"):
    gos_nomer: str


class SelectTOType(CallbackData, prefix="select_to_type"):
    to_type: str  # Например "ТО-250", "ТО-500", "ТО-2000"


# --- Функции для создания клавиатур для механика ---
def get_vehicles_for_to_keyboard(vehicles: list[dict]):
    """Создает клавиатуру для выбора техники, которой требуется ТО."""
    builder = InlineKeyboardBuilder()
    for vehicle in vehicles:
        hours_left_str = str(vehicle.get('hours_left', 'N/A')).replace(',', '.')
        try:
            hours_left = float(hours_left_str)
            status_text = f" (осталось {hours_left} ч.)"
            if hours_left < 0:
                status_text = f" (ПРОСРОЧКА {-hours_left} ч!)"
        except (ValueError, TypeError):
            status_text = " (ошибка данных)"

        gos_nomer = vehicle.get('gos_nomer')
        builder.button(
            text=f"{gos_nomer}{status_text}",
            callback_data=SelectVehicleForTO(gos_nomer=gos_nomer)
        )
    builder.adjust(1)
    return builder.as_markup()


# Файл: /keyboards/inline.py

def get_to_types_keyboard():
    """Создает клавиатуру для выбора типа проведенного ТО."""
    builder = InlineKeyboardBuilder()
    # === ИЗМЕНЕНИЕ: Используем формат "250 ч" в тексте и просто "250" в данных ===
    to_types = [
        "250", "500", "750", "1000", "1250",
        "1500", "1750", "2000"
    ]
    for to_type_value in to_types:
        builder.button(
            text=f"ТО-{to_type_value} ч", # Текст для пользователя
            callback_data=SelectTOType(to_type=to_type_value) # Данные для кода
        )
    builder.adjust(2)
    return builder.as_markup()
# Файл: /keyboards/inline.py
# ...

class ShiftCallback(CallbackData, prefix="shift"):
    type: str # 'day' или 'night'

def get_shift_keyboard():
    """Создает клавиатуру для выбора смены."""
    builder = InlineKeyboardBuilder()
    builder.button(text="☀️ День", callback_data=ShiftCallback(type="day"))
    builder.button(text="🌙 Ночь", callback_data=ShiftCallback(type="night"))
    return builder.as_markup()


# Файл: /keyboards/inline.py
# ... (код других CallbackData) ...

class ConditionCallback(CallbackData, prefix="cond"):
    rating: int  # Оценка от 1 до 5


# ... (код других функций для клавиатур) ...

def get_condition_keyboard():
    """Создает клавиатуру для оценки состояния техники."""
    builder = InlineKeyboardBuilder()
    # Тексты берем прямо из ТЗ
    conditions = {
        5: "✅ Состояние отличное",
        4: "🔄 На ходу, требует обслуживания",
        3: "🔧 На ходу, но требует ремонта",
        2: "⚠️ Не на ходу, требует ремонта",
        1: "❌ Не на ходу, требует капитального ремонта"
    }
    # Добавляем кнопки в порядке от 5 до 1
    for rating, text in sorted(conditions.items(), reverse=True):
        builder.button(text=text, callback_data=ConditionCallback(rating=rating))

    builder.adjust(1)  # Все кнопки в один столбец
    return builder.as_markup()

# Файл: /keyboards/inline.py
# ... (код других CallbackData)

class DriverAvailabilityCallback(CallbackData, prefix="driver_avail"):
    is_ready: str # "yes" или "no"

def get_driver_availability_keyboard():
    """Клавиатура для ответа машиниста, готов ли он работать."""
    builder = InlineKeyboardBuilder()
    builder.button(text="✅ Да, готов выйти", callback_data=DriverAvailabilityCallback(is_ready="yes"))
    builder.button(text="❌ Нет, пока не могу", callback_data=DriverAvailabilityCallback(is_ready="no"))
    return builder.as_markup()

# Файл: /keyboards/inline.py
# ... (код других клавиатур) ...

def get_accept_policy_keyboard():
    """Создает инлайн-кнопку для принятия политики."""
    builder = InlineKeyboardBuilder()
    builder.button(text="✅ Принимаю условия", callback_data="accept_policy")
    return builder.as_markup()