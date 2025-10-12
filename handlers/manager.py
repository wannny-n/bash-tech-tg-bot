import logging
import asyncio
from datetime import datetime
import re

from aiogram import Router, F, Bot
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import Message, CallbackQuery
from aiogram.utils.keyboard import InlineKeyboardBuilder
from aiogram.filters.callback_data import CallbackData

from filters.role_filter import RoleFilter
from utils.states import NewContractState, ManageObjectState, CorrectHoursState, EditContractState
from google_sheets import sheets_api
from db import database as db
from handlers.driver import VehicleTypeCallback, get_vehicle_types_keyboard, get_vehicles_keyboard

router = Router()
router.message.filter(RoleFilter(["Менеджер", "Бухгалтер", "Админ"]))
router.callback_query.filter(RoleFilter(["Менеджер", "Бухгалтер", "Админ"]))


# --- CallbackData для этого файла ---
class SelectObjectToClose(CallbackData, prefix="close_obj"):
    row_num: int


def get_objects_to_close_keyboard(objects: list[dict]):
    builder = InlineKeyboardBuilder()
    for obj in objects:
        text = f"{obj.get('Контрагент')} - {obj.get('Объект')} ({obj.get('Госномер техники')})"
        builder.button(text=text, callback_data=SelectObjectToClose(row_num=obj.get('row_num')))
    builder.adjust(1)
    return builder.as_markup()


# === БЛОК 1: ДИАЛОГ ДОБАВЛЕНИЯ НОВОГО ДОГОВОРА ===

@router.message(F.text == "➕ Новый договор")
async def start_new_contract(message: Message, state: FSMContext):
    await state.clear()
    await message.answer("<b>Шаг 1/8:</b> Введите название компании-контрагента:")
    await state.set_state(NewContractState.entering_contragent)


@router.message(NewContractState.entering_contragent)
async def enter_contragent(message: Message, state: FSMContext):
    await state.update_data(contragent_name=message.text.strip())
    await message.answer("<b>Шаг 2/8:</b> Введите название объекта или номер договора:")
    await state.set_state(NewContractState.entering_object)


@router.message(NewContractState.entering_object)
async def enter_object(message: Message, state: FSMContext):
    await state.update_data(object_name=message.text.strip())
    await message.answer("<b>Шаг 3/8:</b> Введите адрес объекта:")
    await state.set_state(NewContractState.entering_address)


@router.message(NewContractState.entering_address)
async def enter_address(message: Message, state: FSMContext):
    await state.update_data(address=message.text.strip())
    vehicle_types = sheets_api.get_vehicle_types()
    if not vehicle_types:
        await message.answer("В справочнике не найдены типы техники. Сначала добавьте их.")
        await state.clear()
        return
    await message.answer("<b>Шаг 4/8:</b> Выберите тип техники для этого объекта:",
                         reply_markup=get_vehicle_types_keyboard(vehicle_types))
    await state.set_state(NewContractState.choosing_vehicle)


@router.callback_query(NewContractState.choosing_vehicle, VehicleTypeCallback.filter())
async def choose_vehicle_type_for_contract(query: CallbackQuery, callback_data: VehicleTypeCallback, state: FSMContext):
    v_type = callback_data.v_type
    vehicles = sheets_api.get_vehicles_by_type(v_type)
    if not vehicles:
        await query.message.answer("Для этого типа не найдено машин. Добавьте их через меню Админа.")
        await state.clear()
        return

    builder = InlineKeyboardBuilder()
    for vehicle in vehicles:
        builder.button(text=vehicle, callback_data=f"select_vehicle:{vehicle}")
    builder.adjust(2)
    await query.message.edit_text(f"Выбран тип: <b>{v_type}</b>. Теперь выберите машину:",
                                  reply_markup=builder.as_markup())


@router.callback_query(NewContractState.choosing_vehicle, F.data.startswith("select_vehicle:"))
async def enter_vehicle_for_contract(query: CallbackQuery, state: FSMContext):
    gos_nomer = query.data.split(":")[1]
    await state.update_data(gos_nomer=gos_nomer)
    await query.message.edit_text(f"Выбрана машина: <b>{gos_nomer}</b>.")
    await query.message.answer("<b>Шаг 5/8:</b> Введите стоимость часа работы (только число, например, 2500):")
    await state.set_state(NewContractState.entering_rate)


@router.message(NewContractState.entering_rate)
async def enter_rate_for_contract(message: Message, state: FSMContext):
    try:
        rate = sheets_api.to_float(message.text)
        await state.update_data(rate=rate)
        await message.answer("<b>Шаг 6/8:</b> Введите стоимость перебазировки (только число, если нет - введите 0):")
        await state.set_state(NewContractState.entering_relocation_cost)
    except ValueError:
        await message.answer("Пожалуйста, введите число.")


@router.message(NewContractState.entering_relocation_cost)
async def enter_relocation_for_contract(message: Message, state: FSMContext):
    try:
        cost = sheets_api.to_float(message.text)
        await state.update_data(relocation_cost=cost)
        builder = InlineKeyboardBuilder()
        builder.button(text="Только день (1 смена)", callback_data="set_shift:1")
        builder.button(text="День и Ночь (2 смены)", callback_data="set_shift:2")
        await message.answer("<b>Шаг 7/8:</b> Укажите сменность работы на объекте:", reply_markup=builder.as_markup())
        await state.set_state(NewContractState.entering_shift_type)
    except ValueError:
        await message.answer("Пожалуйста, введите число.")


from aiogram.exceptions import TelegramBadRequest


@router.callback_query(NewContractState.entering_shift_type, F.data.startswith("set_shift:"))
async def enter_shift_for_contract(query: CallbackQuery, state: FSMContext):
    shift_type = int(query.data.split(":")[1])
    await state.update_data(shift_type=shift_type)
    try:
        await query.message.edit_text(f"Выбрано: <b>{shift_type} смен{'а' if shift_type == 1 else 'ы'}</b>.")
    except TelegramBadRequest as e:
        if "message is not modified" not in e.message:
            # Если ошибка другая, ее лучше увидеть в логах
            raise e

    # Всегда отвечайте на callback, чтобы убрать "часики" с кнопки
    await query.answer()

    today_str = datetime.now().strftime('%d.%m.%Y')
    await query.message.answer(
        f"<b>Шаг 8/8:</b> Введите дату начала работ в формате <b>ДД.ММ.ГГГГ</b> (например, {today_str}):")
    await state.set_state(NewContractState.entering_start_date)
@router.message(NewContractState.entering_start_date)
async def enter_start_date_and_finish(message: Message, state: FSMContext):
    try:
        start_date = datetime.strptime(message.text.strip(), '%d.%m.%Y').strftime('%d.%m.%Y')
        await state.update_data(start_date=start_date)
        all_data = await state.get_data()
        await state.clear()

        result = sheets_api.add_contragent_object(all_data)

        if result == "success":
            await message.answer("✅ <b>Новый договор успешно создан!</b>")
        elif result == "duplicate":
            await message.answer("❗️ <b>Запись уже существует!</b>\n\nЭта техника уже привязана к этому объекту.")
        else:
            await message.answer("❗️ Произошла ошибка при сохранении данных.")
    except ValueError:
        await message.answer("<b>Неверный формат даты.</b> Пожалуйста, введите <b>ДД.ММ.ГГГГ</b>.")


# === БЛОК 2: ДИАЛОГ УПРАВЛЕНИЯ ОБЪЕКТАМИ ===

@router.message(F.text == "🗂️ Управление объектами")
async def start_manage_objects(message: Message, state: FSMContext):
    await state.clear()
    active_objects = sheets_api.get_active_objects()
    if not active_objects:
        await message.answer("В данный момент нет активных объектов для управления.")
        return
    await message.answer("Выберите объект, который хотите отметить как 'Завершен':",
                         reply_markup=get_objects_to_close_keyboard(active_objects))
    await state.set_state(ManageObjectState.choosing_object_to_close)


@router.callback_query(ManageObjectState.choosing_object_to_close, SelectObjectToClose.filter())
async def handle_object_to_close(query: CallbackQuery, callback_data: SelectObjectToClose, state: FSMContext):
    row_num = callback_data.row_num

    # Сохраняем номер строки для следующего шага
    await state.update_data(row_num_for_close=row_num)

    # Находим текст кнопки для красивого отображения
    object_text = ""
    for row in query.message.reply_markup.inline_keyboard:
        button = row[0]
        if button.callback_data == callback_data.pack():
            object_text = button.text
            break

    today_str = datetime.now().strftime('%d.%m')
    await query.message.edit_text(
        f"Объект:\n<b>{object_text}</b>\n\n"
        f"Введите дату завершения в формате <b>ДД.ММ</b>\n"
        f"Например: <code>{today_str}</code>"
    )
    await state.set_state(ManageObjectState.entering_close_date)


@router.message(ManageObjectState.entering_close_date)
async def confirm_close_object(message: Message, state: FSMContext):
    """Обрабатываем введенную дату и закрываем объект"""
    try:
        # Парсим дату в формате ДД.ММ
        date_input = message.text.strip()

        # Добавляем текущий год
        current_year = datetime.now().year
        close_date = datetime.strptime(f"{date_input}.{current_year}", '%d.%m.%Y')

        # Получаем сохраненный номер строки
        user_data = await state.get_data()
        row_num = user_data.get('row_num_for_close')

        if not row_num:
            await message.answer("❗️ Ошибка: не найден номер строки. Попробуйте начать заново.")
            await state.clear()
            return

        # Вызываем функцию API с датой
        success = sheets_api.close_object(row_num, close_date)

        if success:
            await message.answer(
                f"✅ Объект успешно переведен в статус 'Завершен' с <b>{close_date.strftime('%d.%m.%Y')}</b>."
            )
        else:
            await message.answer("❗️ Произошла ошибка при обновлении статуса.")

        await state.clear()

    except ValueError:
        await message.answer(
            "❌ <b>Неверный формат даты!</b>\n\n"
            "Пожалуйста, введите дату в формате <b>ДД.ММ</b>\n"
            "Например: <code>15.12</code> или <code>01.05</code>"
        )


@router.callback_query(ManageObjectState.confirming_close, F.data == "cancel_close")
async def cancel_close_object(query: CallbackQuery, state: FSMContext):
    await query.message.edit_text("Действие отменено.")
    await state.clear()

# === БЛОК 3: ДИАЛОГ КОРРЕКТИРОВКИ ЧАСОВ ===

@router.message(F.text == "🔧 Скорректировать часы")
async def start_correct_hours(message: Message, state: FSMContext):
    await state.clear()
    await message.answer(
        "Пришлите госномер и дату отчета в формате: <b>К1234 ДД.ММ</b>\n(Например: <code>Б8820 26.09</code>)")
    await state.set_state(CorrectHoursState.entering_vehicle_and_date)


@router.message(CorrectHoursState.entering_vehicle_and_date)
async def find_entry_to_correct(message: Message, state: FSMContext):
    try:
        parts = message.text.strip().split()
        if len(parts) != 2: raise ValueError("Неверный формат")
        gos_nomer = parts[0].upper()
        date_str = parts[1]
        report_date = datetime.strptime(f"{date_str}.{datetime.now().year}", '%d.%m.%Y')
        found_entries = sheets_api.find_raw_data_entry(gos_nomer, report_date)
        if not found_entries:
            await message.answer("❌ Запись не найдена. Проверьте госномер и дату и попробуйте еще раз.")
            return

        entry = found_entries[0]
        await state.update_data(
            row_num=entry['row_num'],
            gos_nomer=gos_nomer,
            date_str=report_date.strftime('%d.%m.%Y'),
            driver_phone=entry.get('Телефон машиниста')
        )
        await message.answer(
            f"✅ Найдена запись:\n"
            f"<b>Машина:</b> {gos_nomer}\n"
            f"<b>Дата:</b> {report_date.strftime('%d.%m.%Y')}\n"
            f"<b>Текущие часы:</b> {entry.get('Часы работы', 0)} (работа), {entry.get('Часы ремонта', 0)} (ремонт)\n\n"
            "Введите <b>новое</b> количество <b>рабочих</b> часов:"
        )
        await state.set_state(CorrectHoursState.entering_correct_work_hours)
    except Exception as e:
        logging.warning(f"Ошибка парсинга строки для корректировки: {e}")
        await message.answer("Неверный формат. Пожалуйста, введите данные в формате <b>К1234 ДД.ММ</b>.")


@router.message(CorrectHoursState.entering_correct_work_hours)
async def enter_correct_work_hours(message: Message, state: FSMContext):
    try:
        work_hours = sheets_api.to_float(message.text)
        await state.update_data(work_hours=work_hours)
        await message.answer("Отлично. Теперь введите <b>новое</b> количество <b>ремонтных</b> часов:")
        await state.set_state(CorrectHoursState.entering_correct_repair_hours)
    except ValueError:
        await message.answer("Пожалуйста, введите число.")


@router.message(CorrectHoursState.entering_correct_repair_hours)
async def enter_correct_repair_hours(message: Message, state: FSMContext, bot: Bot):
    try:
        repair_hours = sheets_api.to_float(message.text)
        user_data = await state.get_data()
        work_hours = user_data.get('work_hours')
        row_num = user_data.get('row_num')

        success = sheets_api.correct_hours_in_raw_data(row_num, work_hours, repair_hours)

        if success:
            sheets_api.recalculate_realization_for_row(row_num)

            await message.answer("✅ Часы успешно скорректированы в таблице `raw_data`!")
            driver_phone = user_data.get('driver_phone')
            driver = db.get_user_by_phone(driver_phone)
            if driver:
                driver_id = driver[0]
                summary = sheets_api.get_driver_monthly_summary(driver_phone)
                if summary:
                    notification_text = (
                        f"🔧 <b>Внимание!</b>\n"
                        f"Менеджер скорректировал ваши часы за <b>{user_data.get('date_str')}</b>.\n"
                        f"Новые данные: {work_hours} ч. работы, {repair_hours} ч. ремонта.\n\n"
                        f"Ваша предварительная зарплата за текущий месяц обновлена и теперь составляет: "
                        f"<b>{summary['earned_rub']:,}</b> рублей.".replace(',', ' ')
                    )
                    try:
                        await bot.send_message(driver_id, notification_text)
                    except Exception as e:
                        logging.warning(f"Не удалось отправить уведомление о корректировке машинисту {driver_id}: {e}")
            else:
                logging.warning(f"Не найден user_id для машиниста {driver_phone} для отправки уведомления.")
        else:
            await message.answer("❗️ Произошла ошибка при обновлении данных в таблице.")
        await state.clear()
    except ValueError:
        await message.answer("Пожалуйста, введите число.")


# Файл: /handlers/manager.py

class SelectContractToEdit(CallbackData, prefix="edit_cont"):
    # Кодируем имя контрагента и объекта, чтобы передать в callback
    contragent: str # <<< ЭТОТ КЛАСС БОЛЬШЕ НЕ ИСПОЛЬЗУЕТСЯ В ЛОГИКЕ НИЖЕ, НО МОЖЕШЬ ОСТАВИТЬ
    object: str


class ContractAction(CallbackData, prefix="cont_action"):
    action: str

# === НАЧАЛО ДИАЛОГА "ИЗМЕНИТЬ ДОГОВОР" ===

@router.message(F.text == "✏️ Изменить договор")
async def start_edit_contract(message: Message, state: FSMContext):
    await state.clear()
    active_contracts = sheets_api.get_active_contracts_for_editing()
    if not active_contracts:
        await message.answer("Активных договоров/объектов для редактирования не найдено.")
        return

    # <<< ИЗМЕНЕНИЕ 1: Сохраняем весь список в FSM состояние >>>
    # Это ключевой момент. Теперь данные хранятся на нашей стороне, а не в кнопке.
    await state.update_data(contracts_for_edit=active_contracts)

    builder = InlineKeyboardBuilder()
    # <<< ИЗМЕНЕНИЕ 2: Используем enumerate для получения индекса >>>
    for i, contract in enumerate(active_contracts):
        vehicles_str = ", ".join([v['gos_nomer'] for v in contract['vehicles']])
        text = f"{contract['contragent']} - {contract['object']} ({vehicles_str})"

        # <<< ИЗМЕНЕНИЕ 3: В callback_data передаем ТОЛЬКО индекс >>>
        # Вместо длинного JSON теперь короткая и безопасная строка.
        builder.button(text=text, callback_data=f"edit_contract_idx:{i}")

    builder.adjust(1)
    await message.answer("Выберите договор/объект для редактирования:", reply_markup=builder.as_markup())
    await state.set_state(EditContractState.choosing_contract)


# <<< ИЗМЕНЕНИЕ 4: Полностью переписанный хендлер >>>
@router.callback_query(EditContractState.choosing_contract, F.data.startswith("edit_contract_idx:"))
async def choose_contract_action(query: CallbackQuery, state: FSMContext):
    # Получаем индекс из callback_data
    try:
        contract_index = int(query.data.split(":")[1])
    except (ValueError, IndexError):
        await query.message.edit_text("Ошибка! Некорректные данные. Попробуйте снова.")
        await state.clear()
        return

    user_data = await state.get_data()
    # Достаем наш список договоров из состояния
    contracts_list = user_data.get('contracts_for_edit')

    if not contracts_list or contract_index >= len(contracts_list):
        await query.message.edit_text("Данные устарели. Пожалуйста, начните заново, нажав '✏️ Изменить договор'.")
        await state.clear()
        return

    # Получаем конкретный договор по индексу
    selected_contract = contracts_list[contract_index]
    all_row_nums = [v['row_num'] for v in selected_contract['vehicles']]

    # <<< ГЛАВНОЕ ИСПРАВЛЕНИЕ ЗДЕСЬ >>>
    # Сохраняем информацию о выбранном договоре в state,
    # используя ключи, которые ожидает диалог "Новый договор".
    await state.update_data(
        contragent_name=selected_contract['contragent'],  # БЫЛО: contragent
        object_name=selected_contract['object'],        # БЫЛО: object
        row_nums=all_row_nums
    )
    # Удаляем большой список из стейта, он нам больше не нужен
    await state.update_data(contracts_for_edit=None)

    builder = InlineKeyboardBuilder()
    builder.button(text="➡️ Остановить технику", callback_data=ContractAction(action="stop_vehicle").pack())
    builder.button(text="➕ Добавить технику", callback_data=ContractAction(action="add_vehicle").pack())
    builder.button(text="🔄 Изменить сменность", callback_data=ContractAction(action="edit_shift").pack())
    builder.button(text="💰 Изменить ставку", callback_data=ContractAction(action="edit_rate").pack())
    builder.adjust(1)

    await query.message.edit_text(
        f"Выбран объект: <b>{selected_contract['contragent']} - {selected_contract['object']}</b>\n\n"
        "Что вы хотите сделать?",
        reply_markup=builder.as_markup()
    )
    await state.set_state(EditContractState.choosing_action)

# Файл: /handlers/manager.py

# ... (код до этого места) ...

# === ВЕТКА 1: ОСТАНОВКА ТЕХНИКИ ===

@router.callback_query(EditContractState.choosing_action, ContractAction.filter(F.action == "stop_vehicle"))
async def stop_vehicle_start(query: CallbackQuery, state: FSMContext):
    user_data = await state.get_data()
    active_contracts = sheets_api.get_active_contracts_for_editing()
    target_contract = None
    for contract in active_contracts:
        if contract['contragent'] == user_data.get('contragent_name') and \
                contract['object'] == user_data.get('object_name'):
            target_contract = contract
            break

    if not target_contract:
        await query.message.edit_text("Не удалось найти данные по этому объекту. Возможно, он уже закрыт.")
        await state.clear()
        return

    builder = InlineKeyboardBuilder()
    for vehicle in target_contract['vehicles']:
        builder.button(
            text=f"Остановить {vehicle['gos_nomer']}",
            callback_data=f"stop_vehicle_row:{vehicle['row_num']}"
        )
    builder.adjust(1)

    await query.message.edit_text("Какую машину остановить на этом объекте?", reply_markup=builder.as_markup())
    await state.set_state(EditContractState.entering_stop_date)


@router.callback_query(EditContractState.entering_stop_date, F.data.startswith("stop_vehicle_row:"))
async def stop_vehicle_ask_date(query: CallbackQuery, state: FSMContext):
    """Запрашиваем дату остановки у пользователя"""
    row_num = int(query.data.split(":")[1])

    # Сохраняем номер строки для следующего шага
    await state.update_data(row_num_for_stop=row_num)

    # Получаем госномер для красивого сообщения
    gos_nomer = ""
    for row in query.message.reply_markup.inline_keyboard:
        button = row[0]
        if button.callback_data == query.data:
            gos_nomer = button.text.replace("Остановить ", "")
            break

    today_str = datetime.now().strftime('%d.%m')
    await query.message.edit_text(
        f"Выбрана машина: <b>{gos_nomer}</b>\n\n"
        f"Введите дату остановки в формате <b>ДД.ММ</b>\n"
        f"Например: <code>{today_str}</code>"
    )
    await state.set_state(EditContractState.entering_stop_date_manual)


@router.message(EditContractState.entering_stop_date_manual)
async def stop_vehicle_confirm(message: Message, state: FSMContext):
    """Обрабатываем введенную дату и останавливаем технику"""
    try:
        # Парсим дату в формате ДД.ММ
        date_input = message.text.strip()

        # Добавляем текущий год
        current_year = datetime.now().year
        stop_date = datetime.strptime(f"{date_input}.{current_year}", '%d.%m.%Y')

        # Получаем сохраненный номер строки
        user_data = await state.get_data()
        row_num = user_data.get('row_num_for_stop')

        if not row_num:
            await message.answer("❗️ Ошибка: не найден номер строки. Попробуйте начать заново.")
            await state.clear()
            return

        # Вызываем функцию API
        success = sheets_api.stop_vehicle_on_object(row_num, stop_date)

        if success:
            await message.answer(
                f"✅ Готово! Работа техники на объекте остановлена с <b>{stop_date.strftime('%d.%m.%Y')}</b>."
            )
        else:
            await message.answer("❗️ Произошла ошибка при обновлении данных.")

        await state.clear()

    except ValueError:
        await message.answer(
            "❌ <b>Неверный формат даты!</b>\n\n"
            "Пожалуйста, введите дату в формате <b>ДД.ММ</b>\n"
            "Например: <code>15.12</code> или <code>01.05</code>"
        )

# === ВЕТКА 2: ДОБАВЛЕНИЕ ТЕХНИКИ К СУЩЕСТВУЮЩЕМУ ОБЪЕКТУ ===

@router.callback_query(EditContractState.choosing_action, ContractAction.filter(F.action == "add_vehicle"))
async def add_vehicle_to_object_start(query: CallbackQuery, state: FSMContext):
    # Данные о контрагенте и объекте у нас уже есть в state
    vehicle_types = sheets_api.get_vehicle_types()
    if not vehicle_types:
        await query.message.edit_text("В справочнике не найдены типы техники.")
        await state.clear()
        return

    await query.message.edit_text(
        "<b>Добавление техники на объект:</b>\n\n"
        "Шаг 1: Выберите тип техники:",
        reply_markup=get_vehicle_types_keyboard(vehicle_types)
    )
    # Переводим в состояние из ДРУГОГО диалога. FSM это позволяет.
    await state.set_state(NewContractState.choosing_vehicle)


# Файл: /handlers/manager.py

# ...

# === ВЕТКА 3: ИЗМЕНЕНИЕ СМЕННОСТИ ===

@router.callback_query(EditContractState.choosing_action, ContractAction.filter(F.action == "edit_shift"))
async def edit_shift_start(query: CallbackQuery, state: FSMContext):
    builder = InlineKeyboardBuilder()
    builder.button(text="Только день (1 смена)", callback_data="set_shift_edit:1")
    builder.button(text="День и Ночь (2 смены)", callback_data="set_shift_edit:2")

    await query.message.edit_text("Выберите новую сменность для <b>всех</b> машин на этом объекте:",
                                  reply_markup=builder.as_markup())
    await state.set_state(EditContractState.entering_shift_type_for_edit)


@router.callback_query(EditContractState.entering_shift_type_for_edit, F.data.startswith("set_shift_edit:"))
async def edit_shift_confirm(query: CallbackQuery, state: FSMContext):
    new_shift_type = int(query.data.split(":")[1])
    user_data = await state.get_data()
    row_nums = user_data.get('row_nums', [])

    if not row_nums:
        await query.message.edit_text("Не найдены машины для обновления. Ошибка.")
        await state.clear()
        return

    success = sheets_api.update_shift_type(row_nums, new_shift_type)

    if success:
        await query.message.edit_text(
            f"✅ Сменность для всех машин на объекте успешно изменена на <b>{new_shift_type}</b>.")
    else:
        await query.message.edit_text("❗️ Произошла ошибка при обновлении данных.")

    await state.clear()



# === ВЕТКА 4: ИЗМЕНЕНИЕ СТАВКИ В ДОГОВОРЕ ===

@router.callback_query(EditContractState.choosing_action, ContractAction.filter(F.action == "edit_rate"))
async def edit_rate_start(query: CallbackQuery, state: FSMContext):
    user_data = await state.get_data()
    active_contracts = sheets_api.get_active_contracts_for_editing()
    target_contract = None
    for contract in active_contracts:
        if contract['contragent'] == user_data.get('contragent_name') and \
                contract['object'] == user_data.get('object_name'):
            target_contract = contract
            break

    if not target_contract:
        await query.message.edit_text("Не удалось найти данные по этому объекту. Возможно, он уже закрыт.")
        await state.clear()
        return

    builder = InlineKeyboardBuilder()
    for vehicle in target_contract['vehicles']:
        builder.button(
            text=f"Изменить для {vehicle['gos_nomer']}",
            callback_data=f"change_rate_for_row:{vehicle['row_num']}"
        )
    builder.adjust(1)

    await query.message.edit_text("Для какой машины вы хотите изменить ставку?", reply_markup=builder.as_markup())
    await state.set_state(EditContractState.choosing_vehicle_for_rate_change)


@router.callback_query(EditContractState.choosing_vehicle_for_rate_change, F.data.startswith("change_rate_for_row:"))
async def enter_new_rate(query: CallbackQuery, state: FSMContext):
    row_num = int(query.data.split(":")[1])
    await state.update_data(row_num_for_rate_change=row_num)

    # Получаем госномер для красивого ответа
    gos_nomer = ""
    for row in query.message.reply_markup.inline_keyboard:
        button_data = row[0].callback_data
        if button_data == query.data:
            gos_nomer = row[0].text.replace("Изменить для ", "")
            break

    await query.message.edit_text(f"Выбрана машина: <b>{gos_nomer}</b>.")
    await query.message.answer("Введите <b>новую</b> стоимость часа работы (только число, например, 3500):")
    await state.set_state(EditContractState.entering_new_rate)


@router.message(EditContractState.entering_new_rate)
async def enter_change_date(message: Message, state: FSMContext):
    try:
        new_rate = sheets_api.to_float(message.text)
        await state.update_data(new_rate=new_rate)
        today_str = datetime.now().strftime('%d.%m.%Y')
        await message.answer(
            f"Новая ставка: <b>{new_rate}</b>.\n\n"
            f"Теперь введите дату, <b>С</b> которой эта ставка начинает действовать.\n"
            f"Формат: <b>ДД.ММ.ГГГГ</b> (например, {today_str})"
        )
        await state.set_state(EditContractState.entering_change_date)
    except ValueError:
        await message.answer("Пожалуйста, введите число.")


@router.message(EditContractState.entering_change_date)
async def process_rate_change(message: Message, state: FSMContext):
    try:
        change_date = datetime.strptime(message.text.strip(), '%d.%m.%Y')
        user_data = await state.get_data()

        row_num = user_data.get('row_num_for_rate_change')
        new_rate = user_data.get('new_rate')

        contract_details = sheets_api.get_contract_details_for_recalculation(row_num)

        success = sheets_api.change_contract_rate(row_num, new_rate, change_date)

        if success:
            await message.answer(
                "✅ <b>Ставка успешно изменена!</b>\n\n"
                "Старый договор закрыт, создан новый с актуальной ценой."
            )
            # 3. Если все прошло успешно, запускаем массовый пересчет в фоне
            if contract_details:
                asyncio.create_task(
                    asyncio.to_thread(
                        sheets_api.recalculate_realization_for_vehicle,
                        contract_details['gos_nomer'],
                        contract_details['start_date']
                    )
                )
            else:
                logging.warning(f"Не удалось получить детали контракта из строки {row_num} для пересчета.")
        else:
            await message.answer("❗️ Произошла ошибка при изменении ставки. Обратитесь к администратору.")

        await state.clear()
    except ValueError:
        await message.answer("<b>Неверный формат даты.</b> Пожалуйста, введите <b>ДД.ММ.ГГГГ</b>.")