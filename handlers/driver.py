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
from keyboards.inline import (
    get_day_type_keyboard, DayTypeCallback,
    get_downtime_keyboard, DowntimeCallback,
    get_condition_keyboard, ConditionCallback
)

router = Router()
router.message.filter(RoleFilter(["Машинист", "Админ"]))
router.callback_query.filter(RoleFilter(["Машинист", "Админ"]))


# --- CallbackData и Клавиатуры, используемые в этом файле ---

class VehicleTypeCallback(CallbackData, prefix="v_type"):
    v_type: str


class VehicleCallback(CallbackData, prefix="vehicle"):
    gos_nomer: str


class ShiftCallback(CallbackData, prefix="shift"):
    type: str


class WaybillDecision(CallbackData, prefix="wb_decision"):
    action: str
    driver_id: int

class MileageCallback(CallbackData, prefix="mileage"):
    has_mileage: bool

def get_mileage_keyboard():
    builder = InlineKeyboardBuilder()
    builder.button(text="✅ Да, были", callback_data=MileageCallback(has_mileage=True))
    builder.button(text="❌ Нет, не было", callback_data=MileageCallback(has_mileage=False))
    return builder.as_markup()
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


# === БЛОК 1: ОСНОВНЫЕ КОМАНДЫ И КНОПКИ МЕНЮ ===

@router.message(Command("report"))
@router.message(F.text == "📝 Сдать отчет")
async def start_report(message: Message, state: FSMContext):
    await state.clear()
    today_str = datetime.now().strftime('%d.%m')
    await message.answer(
        "Введите дату отчета в формате <b>ДД.ММ</b>\n"
        f"(например, {today_str}):"
    )
    await state.set_state(ReportState.entering_report_date)


# === ИЗМЕНЕНИЕ 1: Старый хендлер становится "прослойкой" ===
@router.message(F.text == "📊 Итоги за месяц")
async def handle_show_monthly_summary_button(message: Message, bot: Bot):
    """Обрабатывает нажатие на кнопку 'Итоги за месяц'."""
    # Просто вызывает основную логику, передавая правильные ID
    await show_monthly_summary(
        chat_id=message.chat.id,
        user_id=message.from_user.id,
        bot=bot
    )


# === ИЗМЕНЕНИЕ 2: Новая универсальная функция для сводки ===
async def show_monthly_summary(chat_id: int, user_id: int, bot: Bot):
    """
    Формирует и отправляет сводку за месяц.
    Может вызываться откуда угодно, так как принимает ID напрямую.
    """
    user_phone = get_user_phone_by_id(user_id)
    if not user_phone:
        await bot.send_message(chat_id, "Не удалось определить ваш номер телефона для формирования отчета.")
        return

    await bot.send_message(chat_id, "Минутку, готовлю сводку...")
    # Эта функция теперь возвращает НОВЫЙ словарь с детализацией командировочных
    summary = sheets_api.get_driver_monthly_summary(user_phone)
    if summary is None:
        await bot.send_message(chat_id, "❗️ Произошла ошибка при получении данных.")
        return

    # <<< НОВЫЙ ФОРМАТ ВЫВОДА >>>
    summary_text = (
        f"<b>📊 Ваш итог за текущий месяц:</b>\n\n"
        f"<b><u>Зарплата (предварительно):</u></b>\n"
        f"  - Отработано часов: <b>{summary.get('worked_hours', 0)}</b>\n"
        f"  - Начислено: <b>{summary.get('earned_rub', 0):,}</b> руб.\n\n"
        f"<b><u>Командировочные:</u></b>\n"
        f"  - Всего начислено: <b>{summary.get('trip_total_accrued', 0):,}</b> руб.\n"
        f"  - Из них дорожные: <b>{summary.get('mileage',0):,}</b> руб.\n"
        f"  - Выплачено: <b>{summary.get('trip_total_paid', 0):,}</b> руб.\n"
        f"  - <b>Остаток к выплате: {summary.get('trip_balance', 0):,} руб.</b>"
    ).replace(',', ' ')

    await bot.send_message(chat_id, summary_text)


# === БЛОК 2: ДИАЛОГ СДАЧИ ЕЖЕДНЕВНОГО ОТЧЕТА (FSM) ===

async def go_to_condition_assessment(message: Union[Message, CallbackQuery], state: FSMContext, bot: Bot):
    target_message = message if isinstance(message, Message) else message.message
    user_data = await state.get_data()

    if user_data.get('gos_nomer'):
        await target_message.answer(
            "Спасибо. Последний шаг: оцените состояние техники:",
            reply_markup=get_condition_keyboard()
        )
        await state.set_state(ReportState.choosing_condition)
    else:
        # Эта ветка для случаев без техники (например, выходной)
        await process_final_data(target_message, state, bot)


@router.message(ReportState.entering_report_date)
async def handle_manual_date_input(message: Message, state: FSMContext):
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
        await state.set_state(ReportState.choosing_shift)
    except ValueError:
        await message.answer("<b>❗️ Неверный формат даты.</b>\nПожалуйста, введите дату в формате <b>ДД.ММ</b>.")


@router.callback_query(ReportState.choosing_shift, ShiftCallback.filter())
async def handle_shift_choice(query: CallbackQuery, callback_data: ShiftCallback, state: FSMContext):
    await state.update_data(shift=callback_data.type)
    vehicle_types = sheets_api.get_vehicle_types()
    if not vehicle_types:
        await query.message.answer("В справочнике не найдены типы техники.")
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
    await query.message.edit_text(f"Выбран тип: <b>{v_type}</b>\n\nТеперь выберите машину:",
                                  reply_markup=get_vehicles_keyboard(vehicles))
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
        for button in row:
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
        await state.update_data(status="В", mileage=0)  # У выходного нет пробега
        await process_final_data(query, state, bot=query.bot)  # Сразу завершаем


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
        await message.answer("Пожалуйста, введите число.")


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
            await message.answer(
                "Были ли у вас сегодня дорожные (поездка в сервис, домой/на базу)?",
                reply_markup=get_mileage_keyboard()
            )
            await state.set_state(ReportState.asking_about_mileage)
    except ValueError:
        await message.answer("Пожалуйста, введите число.")


@router.message(ReportState.entering_fuel, F.text)
async def handle_fuel(message: Message, state: FSMContext):
    try:
        fuel = sheets_api.to_float(message.text)
        await state.update_data(fuel=fuel)
        await message.answer(
            "Были ли у вас сегодня дорожные (пробег между объектами, поездка домой/на базу)?",
            reply_markup=get_mileage_keyboard()
        )
        await state.set_state(ReportState.asking_about_mileage)
    except ValueError:
        await message.answer("Пожалуйста, введите число.")


@router.callback_query(ReportState.asking_about_mileage, MileageCallback.filter(F.has_mileage == True))
async def ask_for_mileage(query: CallbackQuery, state: FSMContext):
    await query.message.edit_text("Введите общий пробег за сегодня в километрах (только число):")
    await state.set_state(ReportState.entering_mileage)


@router.callback_query(ReportState.asking_about_mileage, MileageCallback.filter(F.has_mileage == False))
async def no_mileage(query: CallbackQuery, state: FSMContext, bot: Bot):
    await state.update_data(mileage=0)
    await query.message.edit_text("Понятно, дорожных не было.")
    await go_to_condition_assessment(query, state, bot)


@router.message(ReportState.entering_mileage, F.text)
async def handle_mileage(message: Message, state: FSMContext, bot: Bot):
    try:
        mileage = sheets_api.to_float(message.text)
        await state.update_data(mileage=mileage)
        await message.answer(f"Принято: {mileage} км.")
        await go_to_condition_assessment(message, state, bot)
    except ValueError:
        await message.answer("Пожалуйста, введите число (например, 150).")


@router.callback_query(ReportState.choosing_downtime_type, DowntimeCallback.filter())
async def handle_downtime(query: CallbackQuery, callback_data: DowntimeCallback, state: FSMContext):
    status = "ПО" if callback_data.type == "on_site" else "П"
    await state.update_data(status=status)
    await query.message.edit_text(f"Понятно, статус: {'Простой на Объекте' if status == 'ПО' else 'Простой'}")
    await query.message.answer(
        "Были ли у вас сегодня дорожные (поездка домой/на базу)?",
        reply_markup=get_mileage_keyboard()
    )
    await state.set_state(ReportState.asking_about_mileage)


@router.callback_query(ReportState.choosing_condition, ConditionCallback.filter())
async def handle_condition_assessment(query: CallbackQuery, callback_data: ConditionCallback, state: FSMContext,
                                      bot: Bot):
    rating = callback_data.rating
    condition_text = ""
    for row in query.message.reply_markup.inline_keyboard:
        for button in row:
            if button.callback_data == callback_data.pack():
                condition_text = button.text.strip()
                break
    await state.update_data(condition_rating=rating, condition_text=condition_text)
    await query.message.edit_text(f"Ваша оценка: <b>{condition_text}</b>")
    await process_final_data(query, state, bot)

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
        result = image_processor.process_image(photo_path, processed_path)
        if result == "success":
            await state.update_data(photo1_processed_path=processed_path, photo1_original_path=photo_path)
            await message.answer(
                "✅ Отлично! Первое фото обработано.\n\n<b>Шаг 2 из 2: Оборотная сторона</b>\n\nТеперь сфотографируйте оборотную сторону листа по тем же правилам.")
            await state.set_state(WaybillState.waiting_for_photo2)
        else:
            await message.answer(
                "❌ <b>Не удалось обработать фото.</b>\n\n"
                "Похоже, на снимке не удалось найти контуры документа. Пожалуйста, попробуйте еще раз, соблюдая правила съемки.",
            )
    except Exception as e:
        logging.error(f"Ошибка при скачивании или обработке первого фото: {e}", exc_info=True)
        await message.answer("Произошла непредвиденная ошибка. Попробуйте еще раз.")


@router.message(WaybillState.waiting_for_photo1)
async def incorrect_photo1(message: Message):
    await message.answer("Это не похоже на фото. Пожалуйста, отправьте именно фотографию.")


@router.message(WaybillState.waiting_for_photo2, F.photo)
async def handle_waybill_photo2(message: Message, state: FSMContext, bot: Bot):
    photo2 = message.photo[-1]
    photo2_path = f"temp_files/uploads/{photo2.file_id}_2.jpg"
    processed_path2 = photo2_path.replace('uploads', 'processed')
    try:
        await bot.download(photo2, destination=photo2_path)
        result = image_processor.process_image(photo2_path, processed_path2)
        if result != "success":
            await message.answer(
                "❌ <b>Не удалось обработать второе фото.</b>\n\n"
                "Пожалуйста, попробуйте отправить его еще раз, соблюдая правила съемки.",
            )
            return

        await message.answer("✅ Второе фото обработано. Отправляю на проверку...")
        user_data = await state.get_data()
        processed_path1 = user_data.get("photo1_processed_path")
        photo1_original_path = user_data.get("photo1_original_path")
        await state.clear()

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
        accountant_ids = get_user_ids_by_role('Бухгалтер')
        goals = admin_ids + accountant_ids
        if not goals:
            logging.error("Не найдено бухгалтеров для отправки путевого листа на проверку.")
            await message.answer("Отчет создан, но не найдены администраторы для проверки.")
            return

        builder = InlineKeyboardBuilder()
        builder.button(text="✅ Принять", callback_data=WaybillDecision(action="approve", driver_id=driver_id))
        builder.button(text="❌ Отклонить", callback_data=WaybillDecision(action="reject", driver_id=driver_id))
        caption_for_admin = (f"📄 <b>Новый путевой лист на проверку</b>\n\n"
                             f"<b>От:</b> {fio}\n"
                             f"<b>Телефон:</b> <code>{user_phone}</code>")

        sent_to_admins = 0
        for ids in goals:
            try:
                await bot.send_document(chat_id=ids, document=FSInputFile(pdf_path, filename=pdf_filename),
                                        caption=caption_for_admin, reply_markup=builder.as_markup())
                sent_to_admins += 1
            except Exception as e:
                logging.warning(f"Не удалось отправить путевой лист {ids}: {e}")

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


# === БЛОК 4: ВСПОМОГАТЕЛЬНАЯ ФУНКЦИЯ ЗАВЕРШЕНИЯ ДИАЛОГА ===
# === ПОЛНЫЙ КОД ФУНКЦИИ process_final_data ДЛЯ ЗАМЕНЫ ===

async def process_final_data(event: Union[Message, CallbackQuery], state: FSMContext, bot: Bot):
    """
    Финальная функция, которая обрабатывает собранные данные,
    сохраняет их, создает заявку на ремонт (если нужно) и вызывает сводку.
    """
    data = await state.get_data()

    # Правильно извлекаем ID и чат из любого типа события (сообщение или нажатие кнопки)
    if isinstance(event, Message):
        user_id = event.from_user.id
        chat_id = event.chat.id
        target_chat = event
    else:  # Это CallbackQuery
        user_id = event.from_user.id
        chat_id = event.message.chat.id
        target_chat = event.message

    logging.info(f"Завершение сбора отчета для user_id={user_id}. Данные: {data}")

    # Получаем номер телефона из нашей локальной базы
    user_phone = get_user_phone_by_id(user_id)
    if user_phone:
        # 1. Сохраняем основной отчет в raw_data
        is_saved = sheets_api.add_raw_data_row(
            user_phone=user_phone,
            report_data=data,
            report_date_obj=data.get('report_date_obj'),
            shift=data.get('shift')
        )
        if not is_saved:
            await target_chat.answer("❗️ Произошла ошибка при сохранении данных в raw_data.")

        # 2. Проверяем оценку и создаем заявку на ремонт, если нужно
        rating = data.get('condition_rating')
        if rating and rating <= 3:
            driver_info = sheets_api.get_driver_info_by_phone(user_phone)
            driver_fio = driver_info.get('name', user_phone) if driver_info else user_phone

            request_id = sheets_api.create_repair_request(data, driver_fio)

            if request_id:
                mechanic_ids = get_user_ids_by_role("Механик")
                notification_text = (
                    f"⚠️ <b>Новая заявка на ремонт: {request_id}</b> ⚠️\n\n"
                    f"<b>Техника:</b> {data.get('gos_nomer')}\n"
                    f"<b>Инициатор:</b> {driver_fio}\n"
                    f"<b>Оценка:</b> {data.get('condition_text')}"
                )

                # Рассылаем уведомление всем механикам
                for mech_id in mechanic_ids:
                    try:
                        await bot.send_message(mech_id, notification_text)
                    except Exception as e:
                        logging.warning(f"Не удалось уведомить механика {mech_id} о новой заявке: {e}")
    else:
        logging.critical(f"Критическая ошибка: не удалось найти телефон для user_id {user_id} в локальной БД.")
        await target_chat.answer(
            "❗️ Критическая ошибка (не найден телефон). Пожалуйста, пройдите регистрацию заново, отправив команду /reset, а затем /start.")

    await target_chat.answer("Отлично, данные приняты!")
    await state.clear()

    # 3. Вызываем нашу новую универсальную функцию для показа сводки
    await show_monthly_summary(chat_id=chat_id, user_id=user_id, bot=bot)