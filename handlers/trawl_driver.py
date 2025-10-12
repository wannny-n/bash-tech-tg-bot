# handlers/trawl_driver.py

import logging
from datetime import datetime
from aiogram import Router, F, Bot
from aiogram.fsm.context import FSMContext
from aiogram.types import Message, CallbackQuery
from aiogram.utils.keyboard import InlineKeyboardBuilder
from aiogram.filters.callback_data import CallbackData

from keyboards.reply import get_trawl_driver_main_keyboard
# Импортируем состояния из правильного места
from utils.states import TrawlState
from filters.role_filter import RoleFilter
from .driver import VehicleTypeCallback, get_shift_keyboard, ShiftCallback
from google_sheets import trawl_sheets_api, sheets_api
# Добавляем все нужные функции из БД
from db.database import get_user_phone_by_id, get_user_ids_by_role, add_trawl_driver


# --- CallbackData ---
class TruckModelCallback(CallbackData, prefix="truck_model"):
    model: str
    context: str  # 'report' или 'to'


class TrawlConfirmCallback(CallbackData, prefix="trawl_confirm"):
    confirm: bool


# --- РОУТЕР ---
router = Router()
# Роутер работает для всех трех ролей
router.message.filter(RoleFilter(["Машинист", "Админ", "Механик"]))
router.callback_query.filter(RoleFilter(["Машинист", "Админ", "Механик"]))

# handlers/trawl_driver.py
# ... (все ваши импорты) ...

# === НОВЫЙ БЛОК: ЛОКАЛЬНЫЙ КАЛЬКУЛЯТОР ЗП ===
RATES = {
    'total_mileage': 12, 'oversized_mileage': 80, 'city_trips': 3000,
    'double_trips': 5000, 'loadings': 2000, 'unloadings': 2000, 'repair_hours': 350
}

def calculate_payment_for_summary(data: dict) -> tuple[float, float]:
    """
    Локальная функция для расчета ЗП, используется ТОЛЬКО для сводки в конце отчета.
    Возвращает кортеж: (сумма_без_негабарита, сумма_только_негабарит).
    """
    # Используем to_float для безопасного преобразования, на случай если данные придут как строки
    from google_sheets.sheets_api import to_float

    payment_main = (
        to_float(data.get('total_mileage', 0)) * RATES['total_mileage'] +
        to_float(data.get('city_trips', 0)) * RATES['city_trips'] +
        to_float(data.get('double_trips', 0)) * RATES['double_trips'] +
        to_float(data.get('loadings', 0)) * RATES['loadings'] +
        to_float(data.get('unloadings', 0)) * RATES['unloadings'] +
        to_float(data.get('repair_hours', 0)) * RATES['repair_hours']
    )
    payment_oversized = to_float(data.get('oversized_mileage', 0)) * RATES['oversized_mileage']
    return payment_main, payment_oversized
# === КОНЕЦ НОВОГО БЛОКА ===

# ... (остальной код вашего файла) ...
# ######################################################################
# ### БЛОК 1: СЦЕНАРИЙ СДАЧИ ЕЖЕДНЕВНОГО ОТЧЕТА (ДЛЯ ВОДИТЕЛЕЙ) ###
# ######################################################################

# Этот хендлер доступен только Машинистам и Админам, чтобы Механики случайно не запустили его
@router.callback_query(VehicleTypeCallback.filter(F.v_type == "Трал"), RoleFilter(["Машинист", "Админ"]))
async def start_trawl_report_date(query: CallbackQuery, state: FSMContext):
    """Начало диалога для отчета водителя трала - теперь с запроса даты."""
    # Важно: здесь мы не делаем state.clear(), так как дата уже может быть введена
    # из общего сценария. Мы просто перенаправляем на нужный шаг.
    # await query.message.edit_text("Выбран тип: Трал.")

    # Получаем дату из состояния, если она там уже есть (из driver.py)
    user_data = await state.get_data()
    report_date_obj = user_data.get('report_date_obj')

    if report_date_obj:
        await query.message.edit_text(
            f"Отчет за <b>{report_date_obj.strftime('%d.%m.%Y')}</b>. Укажите смену:",
            reply_markup=get_shift_keyboard()
        )
        await state.set_state(TrawlState.choosing_shift)
    else:
        # Если вдруг сценарий начался не со сдачи отчета, а как-то иначе
        # (маловероятно, но для надежности), запрашиваем дату.
        today_str = datetime.now().strftime('%d.%m')
        await query.message.edit_text(
            "Введите дату отчета для трала в формате <b>ДД.ММ</b>\n"
            f"(например, {today_str}):"
        )
        await state.set_state(TrawlState.entering_report_date)


# Новый хендлер для ручного ввода даты (если вдруг понадобится)
@router.message(TrawlState.entering_report_date)
async def handle_trawl_manual_date(message: Message, state: FSMContext):
    try:
        date_str = message.text.strip()
        current_year = datetime.now().year
        full_date_str = f"{date_str}.{current_year}"
        report_date_obj = datetime.strptime(full_date_str, '%d.%m.%Y')
        await state.update_data(report_date_obj=report_date_obj)
        await message.answer(
            f"Отчет за <b>{report_date_obj.strftime('%d.%m.%Y')}</b>. Укажите смену:",
            reply_markup=get_shift_keyboard()
        )
        await state.set_state(TrawlState.choosing_shift)
    except ValueError:
        await message.answer("<b>❗️ Неверный формат даты.</b>\nПожалуйста, введите дату в формате <b>ДД.ММ</b>.")


# Новый хендлер для выбора смены
@router.callback_query(TrawlState.choosing_shift, ShiftCallback.filter())
async def handle_trawl_shift(query: CallbackQuery, callback_data: ShiftCallback, state: FSMContext):
    await state.update_data(shift=callback_data.type)

    # После выбора смены переходим к выбору модели трала
    builder = InlineKeyboardBuilder()
    builder.button(text="DAF", callback_data=TruckModelCallback(model="DAF", context="report"))
    builder.button(text="Shacman", callback_data=TruckModelCallback(model="Shacman", context="report"))
    await query.message.edit_text("Укажите модель грузовика:", reply_markup=builder.as_markup())
    await state.set_state(TrawlState.report_choosing_model)
async def process_numeric_input(message: Message):
    """Универсальная функция для обработки числового ввода."""
    try:
        value = int(message.text.strip())
        if value < 0:
            await message.answer("❗️Значение не может быть отрицательным. Попробуйте еще раз.")
            return None
        return value
    except ValueError:
        await message.answer("❗️Пожалуйста, введите целое число.")
        return None


@router.callback_query(TrawlState.report_choosing_model, TruckModelCallback.filter(F.context == "report"))
async def handle_report_truck_model(query: CallbackQuery, callback_data: TruckModelCallback, state: FSMContext):
    await state.update_data(truck_model=callback_data.model)
    await query.message.edit_text(f"Выбран грузовик: <b>{callback_data.model}</b>")
    await query.message.answer("Введите общий пробег за сегодня (км):")
    await state.set_state(TrawlState.report_entering_total_mileage)


@router.message(TrawlState.report_entering_total_mileage)
async def handle_total_mileage(message: Message, state: FSMContext):
    value = await process_numeric_input(message)
    if value is not None:
        await state.update_data(total_mileage=value)
        await message.answer("Теперь введите пробег с негабаритом (км, если не было - введите 0):")
        await state.set_state(TrawlState.report_entering_oversized_mileage)


@router.message(TrawlState.report_entering_oversized_mileage)
async def handle_oversized_mileage(message: Message, state: FSMContext):
    value = await process_numeric_input(message)
    if value is not None:
        user_data = await state.get_data()
        total_mileage = user_data.get('total_mileage', 0)
        if value > total_mileage:
            await message.answer(
                f"❗️ Пробег с негабаритом ({value} км) не может быть больше общего пробега ({total_mileage} км).\n\nПожалуйста, введите корректное значение:")
            return
        await state.update_data(oversized_mileage=value)
        await message.answer("Введите количество городских рейсов (если не было - введите 0):")
        await state.set_state(TrawlState.report_entering_city_trips)


@router.message(TrawlState.report_entering_city_trips)
async def handle_city_trips(message: Message, state: FSMContext):
    value = await process_numeric_input(message)
    if value is not None:
        await state.update_data(city_trips=value)
        await message.answer("Введите количество рейсов по две единицы (если не было - введите 0):")
        await state.set_state(TrawlState.report_entering_double_trips)


@router.message(TrawlState.report_entering_double_trips)
async def handle_double_trips(message: Message, state: FSMContext):
    value = await process_numeric_input(message)
    if value is not None:
        await state.update_data(double_trips=value)
        await message.answer("Введите количество погрузок:")
        await state.set_state(TrawlState.report_entering_loadings)


@router.message(TrawlState.report_entering_loadings)
async def handle_loadings(message: Message, state: FSMContext):
    value = await process_numeric_input(message)
    if value is not None:
        await state.update_data(loadings=value)
        await message.answer("Введите количество разгрузок:")
        await state.set_state(TrawlState.report_entering_unloadings)


@router.message(TrawlState.report_entering_unloadings)
async def handle_unloadings(message: Message, state: FSMContext):
    value = await process_numeric_input(message)
    if value is not None:
        await state.update_data(unloadings=value)
        await message.answer("Введите количество ремонтных часов (если не было - введите 0):")
        await state.set_state(TrawlState.report_entering_repair_hours)


@router.message(TrawlState.report_entering_repair_hours)
async def handle_repair_hours(message: Message, state: FSMContext):
    value = await process_numeric_input(message)
    if value is not None:
        await state.update_data(repair_hours=value)
        data = await state.get_data()
        summary_text = (
            f"<b>📊 Проверьте ваш отчет по тралу:</b>\n\n"
            f"- Грузовик: <b>{data.get('truck_model')}</b>\n"
            f"- Общий пробег: <b>{data.get('total_mileage', 0)} км</b>\n"
            f"- Пробег с негабаритом: <b>{data.get('oversized_mileage', 0)} км</b>\n"
            f"- Городские рейсы: <b>{data.get('city_trips', 0)} шт.</b>\n"
            f"- Рейсы по 2 ед.: <b>{data.get('double_trips', 0)} шт.</b>\n"
            f"- Погрузки: <b>{data.get('loadings', 0)} шт.</b>\n"
            f"- Разгрузки: <b>{data.get('unloadings', 0)} шт.</b>\n"
            f"- Ремонтные часы: <b>{data.get('repair_hours', 0)} ч.</b>\n\n"
            f"Всё верно?"
        )
        builder = InlineKeyboardBuilder()
        builder.button(text="✅ Да, сохранить", callback_data=TrawlConfirmCallback(confirm=True))
        builder.button(text="❌ Нет, начать заново", callback_data=TrawlConfirmCallback(confirm=False))
        await message.answer(summary_text, reply_markup=builder.as_markup())
        await state.set_state(TrawlState.report_confirming)


# handlers/trawl_driver.py
# ...

# handlers/trawl_driver.py

# ... (весь код до этой функции остается без изменений) ...

# handlers/trawl_driver.py

# ... (импорты и другие функции, включая calculate_payment_for_summary) ...

@router.callback_query(TrawlState.report_confirming, TrawlConfirmCallback.filter())
async def confirm_trawl_report(query: CallbackQuery, callback_data: TrawlConfirmCallback, state: FSMContext, bot: Bot):
    if not callback_data.confirm:
        await query.message.edit_text("❌ Отчет отменен. Нажмите '📝 Сдать отчет', чтобы начать сначала.")
        await state.clear()
        return

    await query.message.edit_text("✅ Отлично! Сохраняю/перезаписываю ваш отчет...")

    user_id = query.from_user.id
    user_phone = get_user_phone_by_id(user_id)
    report_data = await state.get_data()  # Получаем все данные из FSM

    if not user_phone:
        await query.message.answer("❗️ Не удалось определить ваш номер телефона.")
        await state.clear()
        return

    is_saved, notification_data = await trawl_sheets_api.save_trawl_daily_report(user_phone, report_data)

    if not is_saved:
        error_message = notification_data.get('message', 'Неизвестная ошибка')
        await query.message.answer(f"❗️ Произошла ошибка: {error_message}")
        await state.clear()
        return

    # Запоминаем, что этот пользователь - водитель трала
    add_trawl_driver(user_id)
    logging.info(
        f"Пользователь {user_id} успешно сдал/перезаписал отчет по тралу и был добавлен/подтвержден в БД trawl_drivers.")

    # --- ФОРМИРОВАНИЕ СВОДКИ ПОСЛЕ ОТЧЕТА ---

    # 1. Вызываем наш локальный калькулятор для расчета ЗП за этот отчет
    payment_main, payment_oversized = calculate_payment_for_summary(report_data)
    total_for_day = payment_main + payment_oversized

    # 2. Получаем остаток до ТО из данных, возвращенных функцией сохранения
    remaining_km_message = notification_data.get('message', 'Не удалось получить данные о ТО.')

    # 3. Собираем итоговое сообщение с разбивкой по ЗП и статусом ТО
    final_summary_text = (
        f"✅ <b>Отчет успешно сохранен/перезаписан!</b>\n\n"
        f"<b><u>Сводка за этот отчет:</u></b>\n"
        f"  - Основная оплата: <b>{payment_main:,.2f}</b> руб.\n"
        f"  - За негабарит: <b>{payment_oversized:,.2f}</b> руб.\n"
        f"  - <b>Итого за смену: {total_for_day:,.2f} руб.</b>\n\n"
        f"<b><u>Статус ТО:</u></b>\n"
        f"  - {remaining_km_message}"
    ).replace(',', ' ')

    await query.message.answer(final_summary_text)

    # --- КОНЕЦ БЛОКА СВОДКИ ---

    # Рассылка уведомлений механикам/админам о статусе ТО
    status = notification_data.get('status')
    if status not in ['ok', 'error']:
        model = notification_data.get('model')
        message_text = ""

        if status == 'warning':
            remaining = int(notification_data.get('remaining', 0))
            message_text = f"🟡 <b>Скоро ТО для {model}!</b> 🟡\n\nОсталось: <b>{remaining}</b> км."
        elif status == 'overdue':
            overdue = int(notification_data.get('overdue_by', 0))
            message_text = f"🔴 <b>ПРОСРОЧЕНО ТО для {model}!</b> 🔴\n\nПерепробег: <b>{overdue}</b> км."
        elif status == 'critical':
            overdue = int(notification_data.get('overdue_by', 0))
            message_text = f"🚨 <b>КРИТИЧЕСКАЯ ПРОСРОЧКА ТО для {model}!</b> 🚨\n\nПерепробег: <b>{overdue}</b> км. Требуется срочное вмешательство!"

        if message_text:
            mechanic_ids = get_user_ids_by_role("Механик")
            for mech_id in mechanic_ids:
                try:
                    await bot.send_message(mech_id, message_text)
                except Exception as e:
                    logging.warning(f"Не удалось уведомить механика {mech_id}: {e}")

            if status == 'critical':
                admin_ids = get_user_ids_by_role("Админ")
                for admin_id in admin_ids:
                    try:
                        await bot.send_message(admin_id, message_text)
                    except Exception as e:
                        logging.warning(f"Не удалось уведомить админа {admin_id}: {e}")

    await state.clear()
# handlers/trawl_driver.py

@router.message(F.text == "📊 Итoги за месяц", RoleFilter(["Машинист", "Водитель трала", "Админ"]))
async def show_trawl_monthly_summary(message: Message, bot: Bot):
    user_id = message.from_user.id

    # --- ПРОВЕРКА, ЯВЛЯЕТСЯ ЛИ ПОЛЬЗОВАТЕЛЬ ВОДИТЕЛЕМ ТРАЛА ---
    # Это нужно, чтобы машинист спецтехники случайно не вызвал эту сводку
    from db.database import is_trawl_driver
    if not is_trawl_driver(user_id):
        # Если это обычный машинист, передаем управление старому хендлеру
        # Убедитесь, что эта функция импортирована
        from handlers.driver import show_monthly_summary
        await show_monthly_summary(chat_id=message.chat.id, user_id=user_id, bot=bot)
        return
    # -----------------------------------------------------------

    user_phone = get_user_phone_by_id(user_id)
    if not user_phone:
        await message.answer("Не удалось определить ваш номер телефона.")
        return

    # Нам нужно ФИО для поиска в таблицах
    driver_info = sheets_api.get_driver_info_by_phone(user_phone)
    if not driver_info or not driver_info.get('name'):
        await message.answer("Не удалось найти ваше ФИО в справочнике.")
        return
    driver_fio = driver_info['name']

    await message.answer("Минутку, готовлю вашу сводку по тралу...")

    summary = trawl_sheets_api.get_trawl_driver_monthly_summary(driver_fio)

    if summary is None:
        await message.answer("❗️ Произошла ошибка при получении данных по тралу.")
        return

    summary_text = (
        f"<b>📊 Ваш итог по тралу за текущий месяц:</b>\n\n"
        f"<b><u>Основная зарплата:</u></b>\n"
        f"  - Начислено: <b>{summary.get('main_payment', 0):,.2f}</b> руб.\n\n"
        f"<b><u>Оплата за негабарит:</u></b>\n"
        f"  - Начислено за месяц: <b>{summary.get('oversized_accrued', 0):,.2f}</b> руб.\n"
        f"  - Выплачено в этом месяце: <b>{summary.get('oversized_paid', 0):,.2f}</b> руб.\n"
        f"  - <b>Остаток к выплате: {summary.get('oversized_balance', 0):,.2f} руб.</b>\n\n"
        f"<b>Итого начислено (основа + негабарит): {summary.get('total_earned', 0):,.2f} руб.</b>"
    ).replace(',', ' ')

    await message.answer(summary_text)
# ######################################################################
# ### БЛОК 2: СЦЕНАРИЙ ОТМЕТКИ ТО (ДЛЯ МЕХАНИКОВ/АДМИНОВ/ВОДИТЕЛЕЙ ТРАЛА) ###
# ######################################################################

async def start_trawl_to_scenario(query: CallbackQuery, state: FSMContext):
    """
    ЭТУ ФУНКЦИЮ ВЫЗЫВАЕТ mechanic.py.
    Она запускает сценарий отметки ТО для трала.
    """
    await state.clear()
    builder = InlineKeyboardBuilder()
    builder.button(text="DAF", callback_data=TruckModelCallback(model="DAF", context="to"))
    builder.button(text="Shacman", callback_data=TruckModelCallback(model="Shacman", context="to"))
    await query.message.edit_text(
        "Выбран тип: <b>Трал</b>\n\nТеперь выберите модель для отметки ТО:",
        reply_markup=builder.as_markup()
    )
    await state.set_state(TrawlState.to_choosing_model)


@router.callback_query(TrawlState.to_choosing_model, TruckModelCallback.filter(F.context == "to"))
async def handle_to_model_choice(query: CallbackQuery, callback_data: TruckModelCallback, state: FSMContext):
    """Шаг 1: Выбрана модель, запрашиваем дату."""
    await state.update_data(model=callback_data.model)
    today_str = datetime.now().strftime('%d.%m.%Y')
    await query.message.edit_text(
        f"Выбран грузовик: <b>{callback_data.model}</b>\n\n"
        f"Введите <b>дату проведения ТО</b> в формате ДД.ММ.ГГГГ\n(например, {today_str}):"
    )
    await state.set_state(TrawlState.to_entering_date)


@router.message(TrawlState.to_entering_date)
async def handle_to_date_input(message: Message, state: FSMContext):
    """Шаг 2: Получили дату, запрашиваем пробег."""
    try:
        datetime.strptime(message.text.strip(), '%d.%m.%Y')
        await state.update_data(to_date=message.text.strip())
        await message.answer(
            f"Дата принята: <b>{message.text.strip()}</b>\n\n"
            "Теперь введите <b>пробег на момент ТО</b> (только число):"
        )
        await state.set_state(TrawlState.to_entering_mileage)
    except ValueError:
        await message.answer("❗️Неверный формат даты. Пожалуйста, введите дату в формате <b>ДД.ММ.ГГГГ</b>.")


@router.message(TrawlState.to_entering_mileage)
async def handle_to_mileage_input(message: Message, state: FSMContext, bot: Bot):
    """Шаг 3: Получили пробег, подтверждаем и сохраняем."""
    try:
        mileage = int(message.text.strip())
        user_data = await state.get_data()
        model = user_data.get("model")
        to_date = user_data.get("to_date")

        success = await trawl_sheets_api.mark_trawl_to_as_done_manual(model, to_date, mileage)

        if success:
            await message.answer(
                f"✅ ТО для <b>{model}</b> успешно отмечено!\nДата: <b>{to_date}</b>\nПробег: <b>{mileage}</b> км.")

            user = message.from_user
            user_phone = get_user_phone_by_id(user.id)
            driver_info = sheets_api.get_driver_info_by_phone(user_phone)
            fio = driver_info.get('name', user_phone) if driver_info else user_phone
            username_str = f"@{user.username}" if user.username else f"ID {user.id}"
            notification_text = (
                f"ℹ️ <b>Контроль проведения ТО (Трал)</b> ℹ️\n\n"
                f"Пользователь: <b>{fio}</b> ({username_str})\n"
                f"Отметил проведение ТО для: <b>{model}</b>\n"
                f"Дата ТО: <b>{to_date}</b>\n"
                f"Пробег на момент ТО: <b>{mileage}</b> км"
            )
            target_ids = set(get_user_ids_by_role("Админ") + get_user_ids_by_role("Механик"))
            for user_id in target_ids:
                if user_id == user.id: continue
                try:
                    await bot.send_message(user_id, notification_text)
                except Exception as e:
                    logging.warning(f"Не удалось отправить уведомление о ТО трала пользователю {user_id}: {e}")
        else:
            await message.answer(f"❌ Ошибка: не удалось сохранить данные для {model}.")
        await state.clear()
    except ValueError:
        await message.answer("❗️Пожалуйста, введите пробег в виде целого числа (например, 150000).")
    except Exception as e:
        await message.answer(f"❌ Произошла критическая ошибка: {e}")
        logging.error(f"Ошибка при отметке ТО трала: {e}", exc_info=True)
        await state.clear()
