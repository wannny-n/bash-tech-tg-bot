import logging
from typing import Union
from datetime import datetime, timedelta
import re

from aiogram import Router, F
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import Message, CallbackQuery

from filters.role_filter import RoleFilter
from utils.states import ReportState
from keyboards.inline import (
    get_day_type_keyboard, DayTypeCallback,
    get_downtime_keyboard, DowntimeCallback,
    get_shift_keyboard, ShiftCallback
)
from google_sheets import sheets_api
from db.database import get_user_phone_by_id

router = Router()
router.message.filter(RoleFilter(["Машинист", "Админ"]))
router.callback_query.filter(RoleFilter(["Машинист", "Админ"]))

VEHICLE_REGEX = r"^[АВЕКМНОРСТУХ]\d{3}[АВЕКМНОРСТУХ]{2}\d{2,3}$"


# === БЛОК 1: СТАРТОВЫЕ КОМАНДЫ И ОСНОВНЫЕ КНОПКИ ===

@router.message(Command("report"))
@router.message(F.text == "📝 Сдать отчет")
async def start_report(message: Message, state: FSMContext):
    await state.clear()
    today_str = datetime.now().strftime('%d.%m.%Y')
    await message.answer(
        "Введите дату, за которую вы хотите сдать отчет, в формате <b>ДД.ММ.ГГГГ</b>\n"
        f"(например, {today_str}):"
    )
    await state.set_state(ReportState.entering_report_date)


@router.message(F.text == "📊 Итоги за месяц")
async def show_monthly_summary(message: Message):
    user_phone = get_user_phone_by_id(message.from_user.id)
    if not user_phone:
        await message.answer("Не удалось определить ваш номер телефона для формирования отчета.")
        return

    await message.answer("Минутку, готовлю сводку...")
    summary = sheets_api.get_driver_monthly_summary(user_phone)
    if summary:
        summary_text = (
            f"<b>Ваш итог за текущий месяц:</b>\n\n"
            f"  - Отработано: <b>{summary['worked_hours']}</b> часов\n"
            f"  - Заработано (предварительно): <b>{summary['earned_rub']:,}</b> рублей\n"
            f"  - Командировочных дней: <b>{summary['trip_days']}</b>\n"
            f"  - К выплате за командировочные: <b>{summary['trip_payment']:,}</b> рублей"
        ).replace(',', ' ')
    else:
        summary_text = "Не удалось получить данные за текущий месяц.\nВозможно, вы еще не сдавали отчеты, или произошла ошибка."

    await message.answer(summary_text)


# === БЛОК 2: ХЕНДЛЕРЫ ДЛЯ ДИАЛОГА FSM (В ПРАВИЛЬНОМ ПОРЯДКЕ) ===

# --- Шаг 1: Ввод и проверка даты ---
@router.message(ReportState.entering_report_date)
async def handle_manual_date_input(message: Message, state: FSMContext):
    try:
        report_date_obj = datetime.strptime(message.text.strip(), '%d.%m.%Y')
        await state.update_data(report_date_obj=report_date_obj)

        await message.answer(
            f"Отчет за <b>{report_date_obj.strftime('%d.%m.%Y')}</b>. Укажите смену:",
            reply_markup=get_shift_keyboard()
        )
        await state.set_state(ReportState.choosing_shift)
    except ValueError:
        await message.answer(
            "<b>❗️ Неверный формат даты.</b>\n"
            "Пожалуйста, введите дату в формате <b>ДД.ММ.ГГГГ</b> (например, 01.09.2025)."
        )


# --- Шаг 2: Выбор смены (CallbackQuery) ---
@router.callback_query(ReportState.choosing_shift, ShiftCallback.filter())
async def handle_shift_choice(query: CallbackQuery, callback_data: ShiftCallback, state: FSMContext):
    shift_type = callback_data.type
    await state.update_data(shift=shift_type)

    user_data = await state.get_data()
    report_date_obj = user_data.get('report_date_obj')
    shift_text = "☀️ Дневная смена" if shift_type == 'day' else "🌙 Ночная смена"

    await query.message.edit_text(
        f"Принято: отчет за <b>{report_date_obj.strftime('%d.%m.%Y')}</b>, <b>{shift_text}</b>.\n\n"
        "Теперь выберите тип дня:",
        reply_markup=get_day_type_keyboard()
    )
    await state.set_state(ReportState.choosing_day_type)


# --- Шаг 3: Выбор типа дня (CallbackQuery) ---
@router.callback_query(ReportState.choosing_day_type, DayTypeCallback.filter())
async def handle_day_type(query: CallbackQuery, callback_data: DayTypeCallback, state: FSMContext):
    day_type_text = ""
    for row in query.message.reply_markup.inline_keyboard:
        button = row[0]
        if button.callback_data == callback_data.pack():
            day_type_text = button.text
            break

    await query.message.edit_text(f"Вы выбрали: {day_type_text}")
    day_type = callback_data.type
    await state.update_data(day_type=day_type)

    if day_type in ["work", "repair", "work_repair"]:
        await query.message.answer("Введите госномер техники в формате <b>А123АА102</b> (буквы русские).")
        await state.set_state(ReportState.entering_vehicle)
    elif day_type == "downtime":
        await query.message.answer("Вы остаетесь на объекте или уезжаете домой?", reply_markup=get_downtime_keyboard())
        await state.set_state(ReportState.choosing_downtime_type)
    elif day_type == "day_off":
        await state.update_data(status="В")
        await process_final_data(query, state)


# --- Следующие шаги диалога (message) ---
@router.message(ReportState.entering_vehicle, F.text)
async def handle_vehicle_manual(message: Message, state: FSMContext):
    gos_nomer = message.text.upper().strip()
    if re.fullmatch(VEHICLE_REGEX, gos_nomer):
        await message.answer(f"Принят госномер: <b>{gos_nomer}</b>")
        await state.update_data(gos_nomer=gos_nomer)
        data = await state.get_data()
        day_type = data.get("day_type")

        if day_type == "work":
            await message.answer("Сколько всего часов отработали по путевому листу?")
            await state.set_state(ReportState.entering_work_hours)
        elif day_type == "repair":
            await message.answer("Сколько всего часов ремонтировали?")
            await state.set_state(ReportState.entering_repair_hours)
        elif day_type == "work_repair":
            await message.answer("Сколько часов отработали по путевому листу?")
            await state.set_state(ReportState.entering_work_hours)
    else:
        await message.answer(
            "❗️ <b>Неверный формат госномера.</b>\nПожалуйста, введите в формате <b>А123АА102</b> (буквы русские, без пробелов).")


@router.message(ReportState.entering_work_hours, F.text)
async def handle_work_hours(message: Message, state: FSMContext):
    try:
        hours = float(message.text.replace(',', '.'))
        await state.update_data(work_hours=hours)
        data = await state.get_data()
        if data.get("day_type") == "work_repair":
            await message.answer("Сколько часов ремонтировали?")
            await state.set_state(ReportState.entering_repair_hours)
        else:
            await message.answer("Сколько топлива заправили (л)? Если не заправляли, введите 0.")
            await state.set_state(ReportState.entering_fuel)
    except ValueError:
        await message.answer("Пожалуйста, введите число (например, 8 или 8.5).")


@router.message(ReportState.entering_repair_hours, F.text)
async def handle_repair_hours(message: Message, state: FSMContext):
    try:
        hours = float(message.text.replace(',', '.'))
        await state.update_data(repair_hours=hours)
        data = await state.get_data()
        total_hours = data.get("work_hours", 0) + hours
        if total_hours > 12:
            await message.answer(
                "❗️ Внимание! Сумма часов за день превышает 12. Пожалуйста, проверьте данные. (Данные приняты)")
        if data.get("day_type") == "work_repair":
            await message.answer("Сколько топлива заправили (л)? Если не заправляли, введите 0.")
            await state.set_state(ReportState.entering_fuel)
        else:
            await state.update_data(fuel=0)
            await process_final_data(message, state)
    except ValueError:
        await message.answer("Пожалуйста, введите число (например, 4).")


@router.message(ReportState.entering_fuel, F.text)
async def handle_fuel(message: Message, state: FSMContext):
    try:
        fuel = float(message.text.replace(',', '.'))
        await state.update_data(fuel=fuel)
        data = await state.get_data()
        work_hours = data.get("work_hours", 0)
        if data.get("day_type") == "work" and work_hours > 12:
            await message.answer(
                "❗️ Внимание! Сумма часов за день превышает 12. Пожалуйста, проверьте данные. (Данные приняты)")
        await process_final_data(message, state)
    except ValueError:
        await message.answer("Пожалуйста, введите число (например, 150.5 или 0).")


# --- Обработка простоя (CallbackQuery) ---
@router.callback_query(ReportState.choosing_downtime_type, DowntimeCallback.filter())
async def handle_downtime(query: CallbackQuery, callback_data: DowntimeCallback, state: FSMContext):
    status = "ПО" if callback_data.type == "on_site" else "П"
    await state.update_data(status=status)
    await query.message.edit_text(f"Понятно, статус: {'Простой на Объекте' if status == 'ПО' else 'Простой'}")
    await process_final_data(query, state)


# === БЛОК 3: ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ ===

async def process_final_data(event: Union[Message, CallbackQuery], state: FSMContext):
    data = await state.get_data()
    if isinstance(event, Message):
        user_id, target_chat = event.from_user.id, event
    else:  # CallbackQuery
        user_id, target_chat = event.from_user.id, event.message

    logging.info(f"Завершение сбора отчета для user_id={user_id}. Данные: {data}")
    user_phone = get_user_phone_by_id(user_id)
    if user_phone:
        is_saved = sheets_api.add_raw_data_row(
            user_phone=user_phone,
            report_data=data,
            report_date_obj=data.get('report_date_obj'),
            shift=data.get('shift')
        )
        if not is_saved:
            await target_chat.answer("❗️ Произошла ошибка при сохранении данных. Пожалуйста, сообщите администратору.")
    else:
        logging.critical(f"Критическая ошибка: не удалось найти телефон для user_id {user_id}")
        await target_chat.answer(
            "❗️ Произошла критическая ошибка (не найден телефон). Пожалуйста, сообщите администратору.")

    await target_chat.answer("Отлично, данные приняты!")
    await state.clear()
    await show_monthly_summary(target_chat)