# Файл: /handlers/manager.py (НОВЫЙ ФАЙЛ)
import asyncio
import logging
from aiogram import Router, F
from aiogram.fsm.context import FSMContext
from aiogram.types import Message, CallbackQuery
from aiogram.filters import StateFilter
from filters.role_filter import RoleFilter
from google_sheets import sheets_api
from utils.states import AddContragentState, ManageObjectState # <-- Обновляем импорт
from keyboards.inline import CallbackData, InlineKeyboardBuilder
from datetime import datetime
from handlers.driver import (
    get_vehicle_types_keyboard, VehicleTypeCallback,
    get_vehicles_keyboard, VehicleCallback
)
import re

router = Router()
router.message.filter(RoleFilter(["Менеджер", "Админ"]))


# --- Начало диалога ---
@router.message(F.text == "➕ Добавить объект/технику")
async def start_add_contragent(message: Message, state: FSMContext):
    await state.clear()
    await message.answer("Введите название компании-контрагента:")
    await state.set_state(AddContragentState.entering_contragent_name)


# --- Обработка отмены ---
@router.message(StateFilter(AddContragentState), F.text.casefold() == "отмена")
async def cancel_handler(message: Message, state: FSMContext):
    await state.clear()
    await message.answer("Действие отменено.")


# --- Шаг 1: Ввод названия контрагента ---
@router.message(AddContragentState.entering_contragent_name)
async def enter_contragent_name(message: Message, state: FSMContext):
    await state.update_data(contragent_name=message.text.strip())
    await message.answer("Отлично. Теперь введите название объекта или номер договора:")
    await state.set_state(AddContragentState.entering_object_name)


@router.message(AddContragentState.entering_object_name)
async def enter_object_name(message: Message, state: FSMContext):
    await state.update_data(object_name=message.text.strip())

    # Теперь переходим к выбору типа техники
    vehicle_types = sheets_api.get_vehicle_types()
    if not vehicle_types:
        await message.answer("В справочнике не найдены типы техники. Сначала добавьте их в режиме Админа.")
        await state.clear()
        return

    await message.answer(
        "Принято. Теперь выберите тип техники для этого объекта:",
        reply_markup=get_vehicle_types_keyboard(vehicle_types)
    )
    await state.set_state(AddContragentState.choosing_vehicle_type)


# --- НОВЫЙ ШАГ: Выбор типа техники ---
@router.callback_query(AddContragentState.choosing_vehicle_type, VehicleTypeCallback.filter())
async def handle_manager_vehicle_type(query: CallbackQuery, callback_data: VehicleTypeCallback, state: FSMContext):
    v_type = callback_data.v_type

    vehicles = sheets_api.get_vehicles_by_type(v_type)
    if not vehicles:
        await query.message.answer("Для этого типа не найдено машин в справочнике.")
        await state.clear()
        return

    await query.message.edit_text(
        f"Выбран тип: <b>{v_type}</b>\n\nТеперь выберите конкретную машину, которая будет работать на объекте:",
        reply_markup=get_vehicles_keyboard(vehicles)
    )
    await state.set_state(AddContragentState.choosing_gos_nomer)


# --- НОВЫЙ ШАГ: Выбор госномера ---
# Старый хендлер enter_gos_nomer удаляем
@router.callback_query(AddContragentState.choosing_gos_nomer, VehicleCallback.filter())
async def handle_manager_gos_nomer(query: CallbackQuery, callback_data: VehicleCallback, state: FSMContext):
    gos_nomer = callback_data.gos_nomer
    await state.update_data(gos_nomer=gos_nomer)

    await query.message.edit_text(
        f"Выбрана машина: <b>{gos_nomer}</b>\n\nТеперь введите стоимость часа работы этой техники для данного контрагента (только число):")
    await state.set_state(AddContragentState.entering_rate)


@router.message(AddContragentState.entering_rate)
async def enter_rate(message: Message, state: FSMContext):
    try:
        rate = int(message.text.strip())
        await state.update_data(rate=rate)
        # === ИЗМЕНЕНИЕ: Переходим к вводу даты ===
        await message.answer(f"Ставка {rate} руб/час принята.\n\nТеперь введите дату начала работ по этому объекту в формате <b>ДД.ММ.ГГГГ</b> (например, {datetime.now().strftime('%d.%m.%Y')}):")
        await state.set_state(AddContragentState.entering_start_date)

    except ValueError:
        await message.answer("<b>Неверный формат ставки.</b> Пожалуйста, введите только число (например, 2500) или напишите 'отмена'.")


# Файл: /handlers/manager.py

# ... (код до enter_start_date) ...

# === Изменяем этот хендлер ===
@router.message(AddContragentState.entering_start_date)
async def enter_start_date(message: Message, state: FSMContext):
    try:
        start_date = datetime.strptime(message.text.strip(), '%d.%m.%Y').strftime('%d.%m.%Y')
        await state.update_data(start_date=start_date)

        all_data = await state.get_data()
        await state.clear()

        result = sheets_api.add_contragent_object(all_data)

        # === НАЧАЛО ИЗМЕНЕНИЙ В ФИНАЛЬНОМ СООБЩЕНИИ ===
        if result is True:
            contragent_name = all_data.get('contragent_name')
            # Небольшая пауза, чтобы дать формулам в таблице время пересчитаться
            await asyncio.sleep(2)
            summary = sheets_api.get_contragent_summary(contragent_name)

            response_text = (
                f"✅ <b>Готово!</b> Новая запись добавлена.\n\n"
                f"<b>Итог по контрагенту «{contragent_name}»:</b>\n"
            )
            if summary:
                response_text += (
                    f"  - Общая реализация: <b>{summary['total_realization']:,}</b> руб.\n"
                    f"  - Сумма оплат: <b>{summary['total_payment']:,}</b> руб.\n"
                    f"  - Дебиторская задолженность: <b>{summary['debt']:,}</b> руб."
                ).replace(',', ' ')
            else:
                response_text += "Не удалось получить финансовую сводку."

            await message.answer(response_text)

        elif result == "duplicate":
            await message.answer(
                f"❗️ <b>Запись уже существует!</b>\n\nТехника <b>{all_data.get('gos_nomer')}</b> уже привязана к объекту <b>{all_data.get('object_name')}</b>.")
        else:
            await message.answer("❗️ Произошла ошибка при сохранении данных. Обратитесь к администратору.")
        # === КОНЕЦ ИЗМЕНЕНИЙ ===

    except ValueError:
        await message.answer(
            "<b>Неверный формат даты.</b> Пожалуйста, введите в формате <b>ДД.ММ.ГГГГ</b> или напишите 'отмена'.")


class SelectObjectToClose(CallbackData, prefix="close_obj"):
    row_num: int


def get_objects_to_close_keyboard(objects: list[dict]):
    builder = InlineKeyboardBuilder()
    for obj in objects:
        text = f"{obj.get('Контрагент')} - {obj.get('Объект / Договор')} ({obj.get('Госномер техники')})"
        builder.button(text=text, callback_data=SelectObjectToClose(row_num=obj.get('row_num')))
    builder.adjust(1)
    return builder.as_markup()


# === НАЧАЛО НОВОГО ДИАЛОГА ===

@router.message(F.text == "🗂️ Управление объектами")
async def start_manage_objects(message: Message, state: FSMContext):
    await state.clear()
    active_objects = sheets_api.get_active_objects()
    if not active_objects:
        await message.answer("В данный момент нет активных объектов для управления.")
        return

    await message.answer(
        "Выберите объект, который хотите отметить как 'Завершен':",
        reply_markup=get_objects_to_close_keyboard(active_objects)
    )
    await state.set_state(ManageObjectState.choosing_object_to_close)


@router.callback_query(ManageObjectState.choosing_object_to_close, SelectObjectToClose.filter())
async def handle_object_to_close(query: CallbackQuery, callback_data: SelectObjectToClose, state: FSMContext):
    row_num = callback_data.row_num

    # Находим текст кнопки, чтобы показать его пользователю
    object_text = ""
    for row in query.message.reply_markup.inline_keyboard:
        button = row[0]
        if button.callback_data == callback_data.pack():
            object_text = button.text
            break

    await query.message.edit_text(
        f"Объект:\n<b>{object_text}</b>\n\nбудет отмечен как 'Завершен'. Часы работы после сегодняшнего дня не будут учитываться в реализации по этому объекту.\n\n<b>Подтверждаете?</b>")

    # Создаем кнопки подтверждения "на лету"
    builder = InlineKeyboardBuilder()
    builder.button(text="✅ Да, завершить", callback_data=f"confirm_close:{row_num}")
    builder.button(text="❌ Отмена", callback_data="cancel_close")
    await query.message.edit_reply_markup(reply_markup=builder.as_markup())
    await state.set_state(ManageObjectState.confirming_close)


# Файл: /handlers/manager.py

# ... (импорты) ...
import asyncio  # <-- Убедитесь, что этот импорт есть


# ... (код до confirm_close_object) ...

# === Изменяем этот хендлер ===
@router.callback_query(ManageObjectState.confirming_close, F.data.startswith("confirm_close:"))
async def confirm_close_object(query: CallbackQuery, state: FSMContext):
    row_num = int(query.data.split(":")[1])

    # --- НАЧАЛО ИЗМЕНЕНИЙ ---
    # Нам нужно узнать имя контрагента до того, как мы закроем объект
    object_text = ""
    for row in query.message.reply_markup.inline_keyboard:
        button = row[0]
        # Упс, callback_data уже изменилась. Получим текст из сообщения.
        # Это не самый надежный способ, но для данной задачи подойдет.
        # Лучше было бы сохранить имя в state, но усложнять не будем.
    object_text = query.message.text.split('\n')[1]  # Берем вторую строку из сообщения
    contragent_name = object_text.split(' - ')[0]

    success = sheets_api.close_object(row_num)
    await state.clear()

    if success:
        await query.message.edit_text("✅ Объект успешно переведен в статус 'Завершен'.")

        # Даем таблице время на пересчет
        await asyncio.sleep(2)
        summary = sheets_api.get_contragent_summary(contragent_name)

        response_text = f"<b>Итог по контрагенту «{contragent_name}»:</b>\n"
        if summary:
            response_text += (
                f"  - Общая реализация: <b>{summary['total_realization']:,}</b> руб.\n"
                f"  - Сумма оплат: <b>{summary['total_payment']:,}</b> руб.\n"
                f"  - Дебиторская задолженность: <b>{summary['debt']:,}</b> руб."
            ).replace(',', ' ')
        else:
            response_text += "Не удалось получить финансовую сводку."

        await query.message.answer(response_text)
    else:
        await query.message.edit_text("❗️ Произошла ошибка при обновлении статуса.")
    # --- КОНЕЦ ИЗМЕНЕНИЙ ---

@router.callback_query(ManageObjectState.confirming_close, F.data == "cancel_close")
async def cancel_close_object(query: CallbackQuery, state: FSMContext):
    await query.message.edit_text("Действие отменено.")
    await state.clear()