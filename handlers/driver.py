import logging
from typing import Union
from datetime import datetime, timedelta
import re
import os

from aiogram import Router, F, Bot
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import Message, CallbackQuery, FSInputFile
from aiogram.utils.keyboard import InlineKeyboardBuilder
from aiogram.filters.callback_data import CallbackData

from filters.role_filter import RoleFilter
from utils.states import ReportState, WaybillState
from google_sheets import sheets_api
from db.database import get_user_phone_by_id, get_user_ids_by_role
from utils import image_processor

router = Router()
# Админ тоже может выполнять действия от лица Машиниста
router.message.filter(RoleFilter(["Машинист", "Админ"]))
router.callback_query.filter(RoleFilter(["Машинист", "Админ"]))


# --- CallbackData и Клавиатуры для диалога отчета ---
class VehicleTypeCallback(CallbackData, prefix="v_type"):
    v_type: str


class VehicleCallback(CallbackData, prefix="vehicle"):
    gos_nomer: str


class ShiftCallback(CallbackData, prefix="shift"):
    type: str


def get_shift_keyboard():
    builder = InlineKeyboardBuilder()
    builder.button(text="☀️ День", callback_data=ShiftCallback(type="day"))
    builder.button(text="🌙 Ночь", callback_data=ShiftCallback(type="night"))
    return builder.as_markup()


def get_vehicle_types_keyboard(types: list[dict]):
    builder = InlineKeyboardBuilder()
    for v_type in types:
        builder.button(text=f"{v_type['code']} - {v_type['type']}",
                       callback_data=VehicleTypeCallback(v_type=v_type['type']))
    builder.adjust(2)
    return builder.as_markup()


def get_vehicles_keyboard(vehicles: list[str]):
    builder = InlineKeyboardBuilder()
    for vehicle in vehicles:
        builder.button(text=vehicle, callback_data=VehicleCallback(gos_nomer=vehicle))
    builder.adjust(1)
    return builder.as_markup()


from keyboards.inline import get_day_type_keyboard, DayTypeCallback, get_downtime_keyboard, DowntimeCallback


# === БЛОК 1: ОСНОВНЫЕ КОМАНДЫ И КНОПКИ МЕНЮ ===

@router.message(Command("report"))
@router.message(F.text == "📝 Сдать отчет")
async def start_report(message: Message, state: FSMContext):
    await state.clear()

    # === ИЗМЕНЕНИЕ: Обновляем текст и пример ===
    today_str = datetime.now().strftime('%d.%m')  # Показываем пример в новом формате
    await message.answer(
        "Введите дату отчета в формате <b>ДД.ММ</b>\n"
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
    if summary is None:
        await message.answer("❗️ Произошла ошибка при получении данных. Обратитесь к администратору.")
        return

    summary_text = (
        f"<b>Ваш итог за текущий месяц:</b>\n\n"
        f"  - Отработано: <b>{summary['worked_hours']}</b> часов\n"
        f"  - Заработано (предварительно): <b>{summary['earned_rub']:,}</b> рублей\n"
        f"  - Командировочных дней: <b>{summary['trip_days']}</b>\n"
        f"  - К выплате за командировочные: <b>{summary['trip_payment']:,}</b> рублей"
    ).replace(',', ' ')
    await message.answer(summary_text)


# === БЛОК 2: ДИАЛОГ СДАЧИ ЕЖЕДНЕВНОГО ОТЧЕТА (FSM) ===

@router.message(ReportState.entering_report_date)
async def handle_manual_date_input(message: Message, state: FSMContext):
    try:
        # === ИЗМЕНЕНИЕ: Логика обработки даты "ДД.ММ" ===
        date_str = message.text.strip()
        current_year = datetime.now().year

        # Добавляем текущий год к введенной дате
        full_date_str = f"{date_str}.{current_year}"

        # Пытаемся преобразовать в дату
        report_date_obj = datetime.strptime(full_date_str, '%d.%m.%Y')

        await state.update_data(report_date_obj=report_date_obj)

        await message.answer(
            f"Отчет за <b>{report_date_obj.strftime('%d.%m.%Y')}</b>. Укажите смену:",
            reply_markup=get_shift_keyboard()
        )
        await state.set_state(ReportState.choosing_shift)

    except ValueError:
        await message.answer(
            "<b>❗️ Неверный формат даты.</b>\n"
            "Пожалуйста, введите дату в формате <b>ДД.ММ</b> (например, 15.09)."
        )

@router.callback_query(ReportState.choosing_shift, ShiftCallback.filter())
async def handle_shift_choice(query: CallbackQuery, callback_data: ShiftCallback, state: FSMContext):
    await state.update_data(shift=callback_data.type)

    vehicle_types = sheets_api.get_vehicle_types()
    if not vehicle_types:
        await query.message.answer("В справочнике не найдены типы техники. Обратитесь к администратору.")
        await state.clear()
        return

    await query.message.edit_text("Выберите тип техники:", reply_markup=get_vehicle_types_keyboard(vehicle_types))
    await state.set_state(ReportState.choosing_vehicle_type)


@router.callback_query(ReportState.choosing_vehicle_type, VehicleTypeCallback.filter())
async def handle_vehicle_type(query: CallbackQuery, callback_data: VehicleTypeCallback, state: FSMContext):
    v_type = callback_data.v_type

    vehicles = sheets_api.get_vehicles_by_type(v_type)
    if not vehicles:
        await query.message.answer("Для этого типа не найдено машин в справочнике.")
        await state.clear()
        return

    await query.message.edit_text(
        f"Выбран тип: <b>{v_type}</b>\n\nТеперь выберите машину:",
        reply_markup=get_vehicles_keyboard(vehicles)
    )
    await state.set_state(ReportState.choosing_vehicle)


@router.callback_query(ReportState.choosing_vehicle, VehicleCallback.filter())
async def handle_vehicle_choice(query: CallbackQuery, callback_data: VehicleCallback, state: FSMContext):
    await state.update_data(gos_nomer=callback_data.gos_nomer)

    await query.message.edit_text(f"Выбрана машина: <b>{callback_data.gos_nomer}</b>.\n\nТеперь выберите тип дня:",
                                  reply_markup=get_day_type_keyboard())
    await state.set_state(ReportState.choosing_day_type)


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

    if day_type == "work":
        await query.message.answer("Сколько всего часов отработали?")
        await state.set_state(ReportState.entering_work_hours)
    elif day_type == "repair":
        await query.message.answer("Сколько всего часов ремонтировали?")
        await state.set_state(ReportState.entering_repair_hours)
    elif day_type == "work_repair":
        await query.message.answer("Сколько часов отработали по путевому листу?")
        await state.set_state(ReportState.entering_work_hours)
    elif day_type == "downtime":
        await query.message.answer("Вы остаетесь на объекте или уезжаете домой?", reply_markup=get_downtime_keyboard())
        await state.set_state(ReportState.choosing_downtime_type)
    elif day_type == "day_off":
        await state.update_data(status="В")
        await process_final_data(query, state)


@router.message(ReportState.entering_work_hours, F.text)
async def handle_work_hours(message: Message, state: FSMContext):
    try:
        hours = sheets_api.to_float(message.text)
        await state.update_data(work_hours=hours)
        data = await state.get_data()

        if hours > 12:
            await message.answer("❗️ Внимание! Количество часов превышает 12. (Данные приняты)")

        if data.get("day_type") == "work_repair":
            await message.answer("Сколько часов ремонтировали?")
            await state.set_state(ReportState.entering_repair_hours)
        else:
            await state.update_data(repair_hours=0)
            await message.answer("Сколько топлива заправили (л)? Если не заправляли, введите 0.")
            await state.set_state(ReportState.entering_fuel)
    except ValueError:
        await message.answer("Пожалуйста, введите число (например, 8.5).")


@router.message(ReportState.entering_repair_hours, F.text)
async def handle_repair_hours(message: Message, state: FSMContext):
    try:
        hours = sheets_api.to_float(message.text)
        await state.update_data(repair_hours=hours)
        data = await state.get_data()

        total_hours = data.get("work_hours", 0) + hours
        if total_hours > 12:
            await message.answer("❗️ Внимание! Сумма часов за день превышает 12. (Данные приняты)")

        if data.get("day_type") == "work_repair":
            await message.answer("Сколько топлива заправили (л)? Если не заправляли, введите 0.")
            await state.set_state(ReportState.entering_fuel)
        else:
            await state.update_data(work_hours=0, fuel=0)
            await process_final_data(message, state)
    except ValueError:
        await message.answer("Пожалуйста, введите число (например, 4).")


@router.message(ReportState.entering_fuel, F.text)
async def handle_fuel(message: Message, state: FSMContext):
    try:
        fuel = sheets_api.to_float(message.text)
        await state.update_data(fuel=fuel)
        await process_final_data(message, state)
    except ValueError:
        await message.answer("Пожалуйста, введите число (например, 150.5).")


@router.callback_query(ReportState.choosing_downtime_type, DowntimeCallback.filter())
async def handle_downtime(query: CallbackQuery, callback_data: DowntimeCallback, state: FSMContext):
    status = "ПО" if callback_data.type == "on_site" else "П"
    await state.update_data(status=status)
    await query.message.edit_text(f"Понятно, статус: {'Простой на Объекте' if status == 'ПО' else 'Простой'}")
    await process_final_data(query, state)


async def process_final_data(event: Union[Message, CallbackQuery], state: FSMContext):
    data = await state.get_data()
    if isinstance(event, Message):
        user_id, target_chat = event.from_user.id, event
    else:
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
            await target_chat.answer("❗️ Произошла ошибка при сохранении данных.")
    else:
        logging.critical(f"Критическая ошибка: не найден телефон для user_id {user_id}")
        await target_chat.answer("❗️ Критическая ошибка (не найден телефон).")

    await target_chat.answer("Отлично, данные приняты!")
    await state.clear()
    await show_monthly_summary(target_chat)


# === БЛОК 3: ДИАЛОГ СДАЧИ ПУТЕВОГО ЛИСТА (FSM) ===

@router.message(F.text == "📄 Сдать путевой лист")
async def start_waybill(message: Message, state: FSMContext):
    await state.clear()
    await message.answer(
        "<b>Шаг 1 из 2: Лицевая сторона</b>\n\n"
        "Пожалуйста, сфотографируйте лицевую сторону путевого листа.\n\n"
        "<b>⚠️ Важные правила для фото:</b>\n"
        "1. Положите лист на <b>темный, однотонный фон</b> (стол, пол).\n"
        "2. Убедитесь, что <b>весь документ</b> попадает в кадр.\n"
        "3. Фотографируйте при <b>хорошем, ровном освещении</b>, без резких теней.",
    )
    await state.set_state(WaybillState.waiting_for_photo1)

@router.message(WaybillState.waiting_for_photo1, F.photo)
async def handle_waybill_photo1(message: Message, state: FSMContext, bot: Bot):
    photo = message.photo[-1]
    photo_path = f"temp_files/uploads/{photo.file_id}_1.jpg"
    processed_path = photo_path.replace('uploads', 'processed')

    try:
        await bot.download(photo, destination=photo_path)

        # Сразу пытаемся обработать первое фото
        result = image_processor.process_image(photo_path, processed_path)

        if result == "success":
            await state.update_data(photo1_processed_path=processed_path, photo1_original_path=photo_path)
            await message.answer("✅ Отлично! Первое фото обработано.\n\n<b>Шаг 2 из 2: Оборотная сторона</b>\n\nТеперь сфотографируйте оборотную сторону листа по тем же правилам.")
            await state.set_state(WaybillState.waiting_for_photo2)
        else: # 'fallback' или 'error'
            # Если не получилось, просим переделать
            await message.answer(
                "❌ <b>Не удалось обработать фото.</b>\n\n"
                "Похоже, на снимке не удалось найти контуры документа. Пожалуйста, попробуйте еще раз, соблюдая правила съемки.",
            )
            # Состояние не меняем, остаемся в ожидании первого фото
    except Exception as e:
        logging.error(f"Ошибка при скачивании или обработке первого фото: {e}", exc_info=True)
        await message.answer("Произошла непредвиденная ошибка. Попробуйте еще раз.")

@router.message(WaybillState.waiting_for_photo1)
async def incorrect_photo1(message: Message):
    await message.answer("Это не похоже на фото. Пожалуйста, отправьте именно фотографию.")

class WaybillDecision(CallbackData, prefix="wb_decision"):
    action: str  # 'approve' или 'reject'
    driver_id: int # ID машиниста, который сдал лист


@router.message(WaybillState.waiting_for_photo2, F.photo)
async def handle_waybill_photo2(message: Message, state: FSMContext, bot: Bot):
    photo2 = message.photo[-1]
    photo2_path = f"temp_files/uploads/{photo2.file_id}_2.jpg"
    processed_path2 = photo2_path.replace('uploads', 'processed')

    try:
        await bot.download(photo2, destination=photo2_path)

        # Пытаемся обработать второе фото
        result = image_processor.process_image(photo2_path, processed_path2)

        if result != "success":
            await message.answer(
                "❌ <b>Не удалось обработать второе фото.</b>\n\n"
                "Пожалуйста, попробуйте отправить его еще раз, соблюдая правила съемки.",
            )
            return  # Остаемся в ожидании второго фото

        await message.answer("✅ Второе фото обработано. Отправляю на проверку...")

        user_data = await state.get_data()
        processed_path1 = user_data.get("photo1_processed_path")
        photo1_original_path = user_data.get("photo1_original_path")  # Берем путь к оригиналу
        await state.clear()

        # --- Дальше идет логика создания PDF и отправки админу ---
        driver_id = message.from_user.id
        user_phone = get_user_phone_by_id(driver_id)
        driver_info = sheets_api.get_driver_info_by_phone(user_phone)
        fio = driver_info.get('name', 'unknown_driver') if driver_info else user_phone
        month_year = datetime.now().strftime("%B_%Y")
        phone_digits = "".join(filter(str.isdigit, user_phone)) if user_phone else "unknown_phone"
        pdf_filename = f"Путевой_лист_{phone_digits}_{fio.replace(' ', '_')}_{month_year}.pdf"
        pdf_path = f"temp_files/processed/{pdf_filename}"

        image_processor.create_pdf_from_images([processed_path1, processed_path2], pdf_path)

        admin_ids = get_user_ids_by_role('Админ')
        if not admin_ids:
            logging.error("Не найдено админов для отправки путевого листа на проверку.")
            await message.answer("Отчет создан, но не найдены администраторы для проверки.")
            await message.answer_document(
                FSInputFile(pdf_path, filename=pdf_filename),
                caption=f"Тестовый PDF путевого листа за {month_year} готов. Проверьте результат обработки."
            )
            logging.info(f"Тестовый PDF путевого листа отправлен машинисту {message.from_user.id}")

            return

        builder = InlineKeyboardBuilder()
        builder.button(text="✅ Принять", callback_data=WaybillDecision(action="approve", driver_id=driver_id))
        builder.button(text="❌ Отклонить", callback_data=WaybillDecision(action="reject", driver_id=driver_id))
        caption_for_admin = (f"📄 <b>Новый путевой лист на проверку</b>\n\n"
                             f"<b>От:</b> {fio}\n"
                             f"<b>Телефон:</b> <code>{user_phone}</code>")

        sent_to_admins = 0
        for admin_id in admin_ids:
            try:
                await bot.send_document(
                    chat_id=admin_id,
                    document=FSInputFile(pdf_path, filename=pdf_filename),
                    caption=caption_for_admin,
                    reply_markup=builder.as_markup()
                )
                sent_to_admins += 1
            except Exception as e:
                logging.warning(f"Не удалось отправить путевой лист админу {admin_id}: {e}")

        if sent_to_admins > 0:
            await message.answer("✅ Ваш путевой лист успешно сформирован и отправлен на проверку.")
        else:
            await message.answer("❗️ Не удалось отправить путевой лист на проверку.")

        try:
            os.remove(photo1_original_path)
            os.remove(photo2_path)
            os.remove(processed_path1)
            os.remove(processed_path2)
        except (OSError, TypeError) as e:
            logging.error(f"Ошибка при очистке временных файлов: {e}")

    except Exception as e:
        logging.error(f"Критическая ошибка на шаге второго фото: {e}", exc_info=True)
        await message.answer("Произошла критическая ошибка. Сообщите администратору.")
        await state.clear()


@router.message(WaybillState.waiting_for_photo2)
async def incorrect_photo2(message: Message):
    await message.answer("Это не похоже на фото. Пожалуйста, отправьте именно фотографию.")
