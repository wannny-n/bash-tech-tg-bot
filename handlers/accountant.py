# Файл: /handlers/accountant.py (НОВЫЙ ФАЙЛ)

import logging
import asyncio
from aiogram import Router, F, Bot
from aiogram.fsm.context import FSMContext
from aiogram.types import Message, CallbackQuery, InlineKeyboardButton
from aiogram.filters import StateFilter
from aiogram.utils.keyboard import InlineKeyboardBuilder
from aiogram.filters.callback_data import CallbackData

from filters.role_filter import RoleFilter
from handlers import manager
from handlers.driver import WaybillDecision
from utils.states import AddPaymentState, CloseTripPaymentState, CloseOversizedPaymentState
from google_sheets import sheets_api, trawl_sheets_api
from db.database import get_user_role  # <-- Убедись, что этот импорт есть в начале файла

router = Router()
router.message.filter(RoleFilter(["Бухгалтер", "Админ"]))
router.callback_query.filter(RoleFilter(["Бухгалтер", "Админ"]))


# --- CallbackData и клавиатура ---
class SelectContragentForPayment(CallbackData, prefix="pay_contr"):
    row_num: int
    name: str


# handlers/accountant_trawl.py



router = Router()
router.message.filter(RoleFilter(["Бухгалтер", "Админ"]))
router.callback_query.filter(RoleFilter(["Бухгалтер", "Админ"]))


# --- CallbackData для диалога ---
class SelectOversizedPeriod(CallbackData, prefix="sel_ov_period"):
    period: str


class SelectOversizedDriver(CallbackData, prefix="sel_ov_driver"):
    row_num: int


class ConfirmOversizedPayment(CallbackData, prefix="conf_ov_pay"):
    row_num: int


# --- Запуск диалога ---
@router.message(F.text == "💸 Оплатить негабарит")
async def start_close_oversized_payment(message: Message, state: FSMContext):
    await state.clear()
    periods = trawl_sheets_api.get_unpaid_oversized_periods()
    if not periods:
        await message.answer("На данный момент нет неоплаченных периодов по негабариту.")
        return

    builder = InlineKeyboardBuilder()
    for p in periods:
        builder.button(text=p['period'], callback_data=SelectOversizedPeriod(period=p['period']))
    builder.adjust(1)

    await message.answer("<b>Шаг 1/2:</b> Выберите период для выплаты за негабарит:", reply_markup=builder.as_markup())
    await state.set_state(CloseOversizedPaymentState.choosing_period)


# --- Шаг 1: Выбор периода ---
@router.callback_query(CloseOversizedPaymentState.choosing_period, SelectOversizedPeriod.filter())
async def handle_oversized_period(query: CallbackQuery, callback_data: SelectOversizedPeriod, state: FSMContext):
    period = callback_data.period
    await state.update_data(period=period)

    drivers = trawl_sheets_api.get_unpaid_drivers_for_oversized_period(period)
    if not drivers:
        await query.message.edit_text(f"В периоде <b>{period}</b> не найдено водителей с неоплаченным негабаритом.")
        await state.clear()
        return

    builder = InlineKeyboardBuilder()
    for driver in drivers:
        payment_str = f"{trawl_sheets_api.to_float(driver.get('payment', 0)):,.2f} руб.".replace(',', ' ')
        text = f"{driver.get('fio')} ({payment_str})"
        builder.button(text=text, callback_data=SelectOversizedDriver(row_num=driver.get('row_num')))
    builder.button(text="« Назад к выбору периода", callback_data="back_to_ov_periods")
    builder.adjust(1)

    await query.message.edit_text(f"<b>Шаг 2/2:</b> Выбран период <b>{period}</b>.\n\nВыберите водителя для оплаты:",
                                  reply_markup=builder.as_markup())
    await state.set_state(CloseOversizedPaymentState.choosing_driver)


# --- Шаг 2: Выбор водителя ---
@router.callback_query(CloseOversizedPaymentState.choosing_driver, SelectOversizedDriver.filter())
async def handle_oversized_driver(query: CallbackQuery, callback_data: SelectOversizedDriver, state: FSMContext):
    row_num = callback_data.row_num

    driver_info_text = ""
    for row in query.message.reply_markup.inline_keyboard:
        for button in row:
            if button.callback_data == callback_data.pack():
                driver_info_text = button.text
                break

    fio = driver_info_text.split(' (')[0]
    payment = driver_info_text.split(' (')[1].replace(')', '')

    builder = InlineKeyboardBuilder()
    builder.button(text="✅ Подтвердить выплату", callback_data=ConfirmOversizedPayment(row_num=row_num))
    builder.button(text="« Назад к списку", callback_data="back_to_ov_drivers")
    builder.adjust(1)

    await query.message.edit_text(
        f"<b>Подтверждение выплаты за негабарит:</b>\n\n"
        f"<b>Водитель:</b> {fio}\n"
        f"<b>Сумма к выплате:</b> {payment}\n\n"
        f"Отметить эту выплату как <b>'Выплачено'</b>?",
        reply_markup=builder.as_markup()
    )
    await state.set_state(CloseOversizedPaymentState.confirming_payment)


# --- Шаг 3: Подтверждение и оплата ---
@router.callback_query(CloseOversizedPaymentState.confirming_payment, ConfirmOversizedPayment.filter())
async def process_oversized_payment(query: CallbackQuery, callback_data: ConfirmOversizedPayment, state: FSMContext):
    row_num = callback_data.row_num
    success = trawl_sheets_api.mark_oversized_payment_as_paid(row_num)

    if success:
        await query.answer("✅ Статус изменен на 'Выплачено'", show_alert=True)
        # Обновляем список водителей в текущем периоде
        user_data = await state.get_data()
        await handle_oversized_period(query, SelectOversizedPeriod(period=user_data.get("period")), state)
    else:
        await query.answer("❗️ Ошибка при обновлении статуса", show_alert=True)
        await query.message.edit_text("Произошла ошибка. Попробуйте снова.")
        await state.clear()


# --- Навигация "Назад" ---
@router.callback_query(StateFilter(CloseOversizedPaymentState), F.data == "back_to_ov_drivers")
async def back_to_ov_driver_list(query: CallbackQuery, state: FSMContext):
    user_data = await state.get_data()
    await handle_oversized_period(query, SelectOversizedPeriod(period=user_data.get("period")), state)


@router.callback_query(StateFilter(CloseOversizedPaymentState), F.data == "back_to_ov_periods")
async def back_to_ov_period_list(query: CallbackQuery, state: FSMContext):
    await query.message.delete()  # Удаляем текущее сообщение с кнопками
    await start_close_oversized_payment(query.message, state)
def get_contragents_for_payment_keyboard(contragents: list[dict]):
    builder = InlineKeyboardBuilder()
    for contr in contragents:
        builder.button(
            text=contr.get('name'),
            callback_data=SelectContragentForPayment(row_num=contr.get('row_num'), name=contr.get('name'))
        )
    builder.adjust(1)
    return builder.as_markup()

# Файл: /handlers/accountant.py

# ...

# === ЗАМЕНИТЕ СТАРЫЙ КЛАСС AccountantActions НА ЭТОТ ===
class AccountantActions(CallbackData, prefix="acc_action"):
    action: str
    # Добавляем необязательные поля для передачи данных
    row_num: int | None = None
    name: str | None = None

# ...
# --- Начало диалога ---
@router.message(F.text == "💸 Внести оплату")
async def start_add_payment(message: Message, state: FSMContext):
    await state.clear()
    contragents = sheets_api.get_all_contragents()
    if not contragents:
        await message.answer("В системе пока нет контрагентов для внесения оплат.")
        return

    await message.answer(
        "Выберите контрагента, от которого поступила оплата:",
        reply_markup=get_contragents_for_payment_keyboard(contragents)
    )
    await state.set_state(AddPaymentState.choosing_contragent)


# --- Обработка отмены ---
@router.message(StateFilter(AddPaymentState), F.text.casefold() == "отмена")
async def cancel_handler(message: Message, state: FSMContext):
    await state.clear()
    await message.answer("Действие отменено.")


# --- Шаг 1: Выбор контрагента ---
# Файл: /handlers/accountant.py

# ... (импорты и другие функции файла)

# === ЗАМЕНИТЬ СТАРУЮ ФУНКЦИЮ handle_contragent_for_payment НА ЭТУ ===
# Файл: /handlers/accountant.py

# ... (импорты и другие функции файла)

# === ЗАМЕНИТЬ СТАРУЮ ФУНКЦИЮ handle_contragent_for_payment НА ЭТУ ===
@router.callback_query(AddPaymentState.choosing_contragent, SelectContragentForPayment.filter())
async def handle_contragent_for_payment(query: CallbackQuery, callback_data: SelectContragentForPayment,
                                        state: FSMContext):
    await state.update_data(row_num=callback_data.row_num, name=callback_data.name)

    contragent_name = callback_data.name
    summary = sheets_api.get_contragent_summary(contragent_name)

    summary_text = ""
    if summary:
        realization = summary.get('total_realization', 0)
        payment = summary.get('total_payment', 0)
        debt = summary.get('debt', 0)

        # --- ИСПРАВЛЕНИЕ ЗДЕСЬ ---
        # Используем только ',', а потом заменяем запятую на пробел для красоты.
        summary_text = (
            "<b>Текущие данные:</b>\n"
            f"  - Реализация: <b>{realization:,.2f}</b> руб.\n"
            f"  - Оплаты: <b>{payment:,.2f}</b> руб.\n"
            f"  - Долг: <b>{debt:,.2f}</b> руб.\n\n"
        ).replace(',', ' ')
    else:
        summary_text = "Не удалось загрузить текущую сводку.\n\n"

    final_text = (
        f"Выбран контрагент: <b>{contragent_name}</b>\n\n"
        f"{summary_text}"
        f"Введите сумму поступившей оплаты (можно отрицательную, например, для возврата):"
    )

    await query.message.edit_text(final_text)
    await state.set_state(AddPaymentState.entering_payment_amount)


# Файл: /handlers/accountant.py

# ... (импорты и другие функции)

# === ЗАМЕНИТЬ СТАРУЮ ФУНКЦИЮ enter_payment_amount НА ЭТУ ===
# Файл: /handlers/accountant.py

# ...

@router.message(AddPaymentState.entering_payment_amount)
async def enter_payment_amount(message: Message, state: FSMContext):
    user_data = await state.get_data()
    row_num = user_data.get("row_num")
    contragent_name = user_data.get("name")

    await state.clear()

    if not row_num or not contragent_name:
        logging.warning("enter_payment_amount вызван без данных в состоянии FSM.")
        return

    try:
        amount = float(message.text.strip().replace(',', '.').replace(' ', ''))

        logging.info("Обновляем соединение перед операцией внесения оплаты...")
        sheets_api.refresh_spreadsheet_connection()

        old_summary = sheets_api.get_contragent_summary(contragent_name)
        if old_summary is None:
            await message.answer("❗️ Не удалось получить текущие данные по контрагенту. Операция прервана.")
            return

        old_payment_total = old_summary.get('total_payment', 0.0)
        success = sheets_api.add_payment(row_num, amount)

        if success:
            await message.answer(
                f"✅ Оплата от <b>{contragent_name}</b> на сумму <b>{amount:,.2f}</b> руб. зачислена.".replace(',',
                                                                                                              ' ') +
                "\n\n⏳ Обновляю итоговую сводку..."
            )

            summary = None
            for i in range(5):
                await asyncio.sleep(2)
                current_summary = sheets_api.get_contragent_summary(contragent_name)
                if current_summary and current_summary.get('total_payment') != old_payment_total:
                    summary = current_summary
                    break

            response_text = f"<b>Итог по контрагенту «{contragent_name}»:</b>\n"
            if summary:
                realization = summary.get('total_realization', 0)
                payment = summary.get('total_payment', 0)
                debt = summary.get('debt', 0)
                response_text += (
                    f"  - Общая реализация: <b>{realization:,.2f}</b> руб.\n"
                    f"  - Сумма оплат: <b>{payment:,.2f}</b> руб.\n"
                    f"  - Дебиторская задолженность: <b>{debt:,.2f}</b> руб."
                ).replace(',', ' ')
            else:
                response_text += "Не удалось получить обновленную финансовую сводку."

            # --- НОВЫЙ БЛОК: Создаем клавиатуру с ДВУМЯ кнопками ---
            builder = InlineKeyboardBuilder()

            # Кнопка 1: "Внести еще по этому контрагенту"
            # Мы передаем в нее данные текущего контрагента
            builder.button(
                text=f"➕ Еще по «{contragent_name}»",
                callback_data=AccountantActions(
                    action="add_same_contragent",
                    row_num=row_num,
                    name=contragent_name
                )
            )

            # Кнопка 2: "Выбрать другого"
            builder.button(
                text="👥 Выбрать другого",
                callback_data=AccountantActions(action="add_another_payment")
            )
            # Располагаем кнопки в один ряд
            builder.adjust(2)
            # --- КОНЕЦ НОВОГО БЛОКА ---

            await message.answer(response_text, reply_markup=builder.as_markup())
        else:
            await message.answer("❗️ Произошла ошибка при сохранении данных.")

    except (ValueError, TypeError):
        await message.answer(
            "<b>Неверный формат суммы.</b> Попробуйте начать операцию заново.")


# === НОВЫЙ ДИАЛОГ "ЗАКРЫТЬ КОМАНДИРОВОЧНЫЕ" ===

class SelectPeriod(CallbackData, prefix="sel_period"):
    period: str


class SelectDriverToPay(CallbackData, prefix="sel_drv_pay"):
    row_num: int


class ConfirmPayment(CallbackData, prefix="conf_pay"):
    action: str
    row_num: int



@router.message(F.text == "🧾 Закрыть командировочные")
async def start_close_trip_payment(message: Message, state: FSMContext):
    await state.clear()
    periods = sheets_api.get_unpaid_trip_periods()
    if not periods:
        await message.answer("На данный момент нет неоплаченных периодов по командировочным.")
        return

    builder = InlineKeyboardBuilder()
    for p in periods:
        builder.button(text=p['period'], callback_data=SelectPeriod(period=p['period']))
    builder.adjust(1)

    await message.answer("<b>Шаг 1/2:</b> Выберите период, за который хотите произвести выплату:",
                         reply_markup=builder.as_markup())
    await state.set_state(CloseTripPaymentState.choosing_period)


@router.callback_query(CloseTripPaymentState.choosing_period, SelectPeriod.filter())
async def handle_period_selection(query: CallbackQuery, callback_data: SelectPeriod, state: FSMContext):
    period = callback_data.period
    await state.update_data(period=period)

    drivers = sheets_api.get_unpaid_drivers_for_period(period)
    if not drivers:
        await query.message.edit_text(
            f"В периоде <b>{period}</b> не найдено машинистов с неоплаченными командировочными. Возможно, данные обновились.")
        await state.clear()
        return

    builder = InlineKeyboardBuilder()

    # В цикле создаем и добавляем кнопки машинистов
    for driver in drivers:
        payment_str = f"{float(driver.get('payment', 0)):,} руб.".replace(',', ' ')
        text = f"{driver.get('fio')} ({payment_str})"

        # <<< ИСПРАВЛЕНИЕ ЗДЕСЬ >>>
        # 1. Создаем объект кнопки InlineKeyboardButton
        button = InlineKeyboardButton(
            text=text,
            callback_data=SelectDriverToPay(row_num=driver.get('row_num')).pack()  # Не забываем .pack()
        )
        # 2. Передаем ГОТОВУЮ кнопку в .row()
        builder.row(button)

    # После цикла создаем и добавляем кнопку "Назад"
    back_button = InlineKeyboardButton(text="« Назад к выбору периода", callback_data="back_to_periods")
    builder.row(back_button)

    await query.message.edit_text(f"<b>Шаг 2/2:</b> Выбран период <b>{period}</b>.\n\nВыберите машиниста для оплаты:",
                                  reply_markup=builder.as_markup())
    await state.set_state(CloseTripPaymentState.choosing_driver)

@router.callback_query(CloseTripPaymentState.choosing_driver, SelectDriverToPay.filter())
async def handle_driver_selection(query: CallbackQuery, callback_data: SelectDriverToPay, state: FSMContext):
    row_num = callback_data.row_num

    # Находим данные по машинисту из текста кнопки, чтобы не делать лишний запрос к таблице
    driver_info_text = ""
    for row in query.message.reply_markup.inline_keyboard:
        button = row[0]
        if button.callback_data == callback_data.pack():
            driver_info_text = button.text
            break

    # Парсим ФИО и сумму
    parts = driver_info_text.rsplit(' (', 1)
    fio = parts[0]
    payment = parts[1][:-5] if len(parts) > 1 else "N/A"  # убираем " руб)"

    builder = InlineKeyboardBuilder()
    builder.button(text="✅ Оплатить", callback_data=ConfirmPayment(action="pay", row_num=row_num))
    builder.button(text="« Назад к списку", callback_data="back_to_drivers")
    builder.adjust(1)

    await query.message.edit_text(
        f"<b>Подтверждение оплаты:</b>\n\n"
        f"<b>Машинист:</b> {fio}\n"
        f"<b>Сумма к выплате:</b> {payment} руб.\n\n"
        f"Отметить эту выплату как <b>'Оплачен'</b>?",
        reply_markup=builder.as_markup()
    )
    await state.set_state(CloseTripPaymentState.confirming_payment)


@router.callback_query(CloseTripPaymentState.confirming_payment, ConfirmPayment.filter(F.action == "pay"))
async def process_payment_confirmation(query: CallbackQuery, callback_data: ConfirmPayment, state: FSMContext):
    row_num = callback_data.row_num
    success = sheets_api.mark_trip_payment_as_paid(row_num)

    if success:
        await query.answer("✅ Статус изменен на 'Оплачен'", show_alert=True)
        user_data = await state.get_data()
        period = user_data.get("period")

        drivers = sheets_api.get_unpaid_drivers_for_period(period)
        if not drivers:
            await query.message.edit_text(f"✅ Отлично! Все командировочные за период <b>{period}</b> выплачены.")
            await state.clear()
            return

        builder = InlineKeyboardBuilder()
        # Применяем ту же самую исправленную логику
        for driver in drivers:
            payment_str = f"{float(driver.get('payment', 0)):,} руб.".replace(',', ' ')
            text = f"{driver.get('fio')} ({payment_str})"

            # <<< ИСПРАВЛЕНИЕ ЗДЕСЬ >>>
            button = InlineKeyboardButton(
                text=text,
                callback_data=SelectDriverToPay(row_num=driver.get('row_num')).pack()
            )
            builder.row(button)

        back_button = InlineKeyboardButton(text="« Назад к выбору периода", callback_data="back_to_periods")
        builder.row(back_button)

        await query.message.edit_text(
            f"Выберите следующего машиниста для оплаты за период <b>{period}</b>:",
            reply_markup=builder.as_markup()
        )
        await state.set_state(CloseTripPaymentState.choosing_driver)
    else:
        await query.answer("❗️ Ошибка при обновлении статуса", show_alert=True)
        await query.message.edit_text("Произошла ошибка. Попробуйте снова.")
        await state.clear()


# --- Навигация "Назад" ---
@router.callback_query(StateFilter(CloseTripPaymentState), F.data == "back_to_drivers")
async def back_to_driver_list(query: CallbackQuery, state: FSMContext):
    # Просто эмулируем нажатие на кнопку выбора периода
    user_data = await state.get_data()
    period = user_data.get("period")
    await handle_period_selection(query, SelectPeriod(period=period), state)


@router.callback_query(StateFilter(CloseTripPaymentState), F.data == "back_to_periods")
async def back_to_period_list(query: CallbackQuery, state: FSMContext):
    # Просто эмулируем нажатие на кнопку старта диалога
    await start_close_trip_payment(query.message, state)
    # Нужно отредактировать сообщение, чтобы убрать инлайн клавиатуру
    await query.message.edit_reply_markup(reply_markup=None)


# Файл: accountant.py
# ... (весь предыдущий код файла) ...



# === БЛОК ОБРАБОТКИ ПУТЕВЫХ ЛИСТОВ (ПЕРЕНЕСЕНО ИЗ ADMIN.PY) ===

@router.callback_query(WaybillDecision.filter(F.action == "approve"))
async def approve_waybill(query: CallbackQuery, callback_data: WaybillDecision, bot: Bot):
    """Обрабатывает принятие путевого листа с указанием роли."""
    driver_id = callback_data.driver_id

    # --- ИЗМЕНЕНИЯ ЗДЕСЬ ---
    # 1. Получаем роль того, кто нажал на кнопку
    approver_role = get_user_role(query.from_user.id)  # "Админ" или "Бухгалтер"

    # 2. Превращаем роль в нужный падеж ("кем?")
    role_map = {
        "Админ": "Админом",
        "Бухгалтер": "Бухгалтером"
    }
    # .get(approver_role, approver_role) - если роль не найдена, подставится как есть
    role_text = role_map.get(approver_role, approver_role)

    # 3. Формируем подпись
    signature = f"<b>✅ ПРИНЯТО</b> {role_text}"
    # --- КОНЕЦ ИЗМЕНЕНИЙ ---

    # Редактируем сообщение, убирая кнопки и добавляя подпись
    await query.message.edit_caption(caption=query.message.caption + f"\n\n{signature}")

    # Отправляем уведомление машинисту
    try:
        await bot.send_message(driver_id, f"👍 Ваш путевой лист был принят {role_text.lower()}.")
    except Exception as e:
        logging.warning(f"Не удалось отправить уведомление о принятии путевого листа машинисту {driver_id}: {e}")

    await query.answer("Статус обновлен: ПРИНЯТО")


@router.callback_query(WaybillDecision.filter(F.action == "reject"))
async def reject_waybill(query: CallbackQuery, callback_data: WaybillDecision, bot: Bot):
    """Обрабатывает отклонение путевого листа с указанием роли."""
    driver_id = callback_data.driver_id

    # --- ИЗМЕНЕНИЯ ЗДЕСЬ ---
    # 1. Получаем роль того, кто нажал на кнопку
    rejecter_role = get_user_role(query.from_user.id)  # "Админ" или "Бухгалтер"

    # 2. Превращаем роль в нужный падеж ("кем?")
    role_map = {
        "Админ": "Админом",
        "Бухгалтер": "Бухгалтером"
    }
    role_text = role_map.get(rejecter_role, rejecter_role)

    # 3. Формируем подпись
    signature = f"<b>❌ ОТКЛОНЕНО</b> {role_text}"
    # --- КОНЕЦ ИЗМЕНЕНИЙ ---

    # Редактируем сообщение
    await query.message.edit_caption(caption=query.message.caption + f"\n\n{signature}")

    # Формируем и отправляем сообщение машинисту
    rejection_text = (
        f"❗️ <b>Ваш путевой лист был отклонен {role_text.lower()}.</b>\n\n"
        "<u>Возможные причины:</u>\n"
        "- Фотографии нечеткие, данные не читаются.\n"
        "- Документ сфотографирован не полностью.\n"
        "- Не соблюдены условия съемки (темный фон, ровное освещение).\n\n"
        "Пожалуйста, сделайте новые, более качественные фотографии и сдайте путевой лист заново."
    )

    try:
        await bot.send_message(driver_id, rejection_text)
    except Exception as e:
        logging.warning(f"Не удалось отправить уведомление об отклонении путевого листа машинисту {driver_id}: {e}")

    await query.answer("Статус обновлен: ОТКЛОНЕНО. Уведомление отправлено машинисту.")

# Файл: /handlers/accountant.py

# ... (весь предыдущий код файла)

# === ДОБАВИТЬ ЭТИ ДВА ОБРАБОТЧИКА В КОНЕЦ ФАЙЛА ===

@router.callback_query(AccountantActions.filter(F.action == "add_same_contragent"))
async def handle_add_same_contragent(query: CallbackQuery, callback_data: AccountantActions, state: FSMContext):
    """
    Обрабатывает нажатие кнопки "Еще по этому контрагенту".
    Сразу переводит на шаг ввода суммы, пропуская выбор.
    """
    # Убираем старую клавиатуру
    await query.message.edit_reply_markup(reply_markup=None)

    # Используем данные, которые мы "зашили" в кнопку
    row_num = callback_data.row_num
    contragent_name = callback_data.name

    # Просто эмулируем нажатие на кнопку выбора контрагента,
    # вызывая функцию handle_contragent_for_payment напрямую.
    # Это самый простой способ, он покажет актуальную сводку и попросит ввести сумму.
    await handle_contragent_for_payment(
        query,
        SelectContragentForPayment(row_num=row_num, name=contragent_name),
        state
    )
    await query.answer()


@router.callback_query(AccountantActions.filter(F.action == "add_another_payment"))
async def handle_add_another_payment(query: CallbackQuery, state: FSMContext):
    """
    Обрабатывает нажатие кнопки "Выбрать другого".
    Перезапускает диалог внесения платежа с самого начала.
    """
    await query.message.edit_reply_markup(reply_markup=None)
    await start_add_payment(query.message, state)
    await query.answer()


# === ЗАПУСК ДИАЛОГА "ДОБАВИТЬ ОБЪЕКТ" (КАК У МЕНЕДЖЕРА) ===

@router.message(F.text == "➕ Новый договор")
async def proxy_start_new_contract(message: Message, state: FSMContext):
    """
    Перехватывает нажатие кнопки и запускает FSM-диалог
    добавления нового договора из файла manager.py
    """
    # Просто вызываем функцию-обработчик из другого файла
    await manager.start_new_contract(message, state)

