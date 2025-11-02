# Файл: /handlers/accountant.py (ФИНАЛЬНАЯ ПОЛНАЯ ВЕРСИЯ)

import logging
import asyncio
from aiogram import Router, F, Bot
from aiogram.fsm.context import FSMContext
from aiogram.types import Message, CallbackQuery, InlineKeyboardButton
from aiogram.filters import StateFilter
from aiogram.utils.keyboard import InlineKeyboardBuilder
from aiogram.filters.callback_data import CallbackData
from aiogram.exceptions import TelegramBadRequest

# Импорт ваших модулей
from filters.role_filter import RoleFilter
from handlers import manager
from handlers.driver import WaybillDecision
from utils.states import AddPaymentState, CloseTripPaymentState, CloseOversizedPaymentState, RejectWaybillState
from google_sheets import sheets_api, trawl_sheets_api, op_bot_api
from db.database import get_user_role

# Настройка роутера
router = Router()
router.message.filter(RoleFilter(["Бухгалтер", "Админ"]))
router.callback_query.filter(RoleFilter(["Бухгалтер", "Админ"]))


# --- Вспомогательная функция для логов ---
def get_log_extra(from_user):
    if not from_user:
        return {'user_id': 'unknown', 'username': 'unknown'}
    return {'user_id': from_user.id, 'username': from_user.username or 'N/A'}


# --- Определения CallbackData ---
class SelectContragentForPayment(CallbackData, prefix="pay_contr"):
    row_num: int
    name: str


class AccountantActions(CallbackData, prefix="acc_action"):
    action: str
    row_num: int | None = None


class SelectPeriod(CallbackData, prefix="sel_period"):
    period: str


class SelectDriverToPay(CallbackData, prefix="sel_drv_pay"):
    row_num: int


class ConfirmPayment(CallbackData, prefix="conf_pay"):
    action: str
    row_num: int


class SelectOversizedPeriod(CallbackData, prefix="sel_ov_period"):
    period: str


class SelectOversizedDriver(CallbackData, prefix="sel_ov_driver"):
    row_num: int


class ConfirmOversizedPayment(CallbackData, prefix="conf_ov_pay"):
    row_num: int


# --- Клавиатура контрагентов ---
def get_contragents_for_payment_keyboard(contragents: list[dict]):
    builder = InlineKeyboardBuilder()
    for contr in contragents:
        builder.button(text=contr.get('name'),
                       callback_data=SelectContragentForPayment(row_num=contr.get('row_num'), name=contr.get('name')))
    builder.adjust(1)
    return builder.as_markup()


# === ДИАЛОГ "ВНЕСТИ ОПЛАТУ" ===

@router.message(F.text == "💸 Внести оплату")
async def start_add_payment(message: Message, state: FSMContext):
    log_extra = get_log_extra(message.from_user)
    logging.info("Start 'Add Payment' dialog.", extra=log_extra)
    await state.clear()
    try:
        contragents = sheets_api.get_all_contragents()
        if not contragents:
            logging.warning("No contragents found in handbook.", extra=log_extra)
            await message.answer("В системе пока нет контрагентов для внесения оплат.")
            return

        await message.answer("Выберите контрагента, от которого поступила оплата:",
                             reply_markup=get_contragents_for_payment_keyboard(contragents))
        await state.set_state(AddPaymentState.choosing_contragent)
        logging.info("State set to 'choosing_contragent'.", extra=log_extra)
    except Exception as e:
        logging.error("Failed to get contragents list.", exc_info=True, extra=log_extra)
        await message.answer("Произошла ошибка при получении списка контрагентов. Попробуйте позже.")


@router.message(StateFilter(AddPaymentState), F.text.casefold() == "отмена")
async def cancel_handler(message: Message, state: FSMContext):
    log_extra = get_log_extra(message.from_user)
    logging.info("User cancelled the current operation.", extra=log_extra)
    await state.clear()
    await message.answer("Действие отменено.")


@router.callback_query(AddPaymentState.choosing_contragent, SelectContragentForPayment.filter())
async def handle_contragent_for_payment(query: CallbackQuery, callback_data: SelectContragentForPayment,
                                        state: FSMContext):
    log_extra = {**get_log_extra(query.from_user), 'contragent': callback_data.name, 'row_num': callback_data.row_num}
    logging.info("User selected a contragent for payment.", extra=log_extra)
    await state.update_data(row_num=callback_data.row_num, name=callback_data.name)
    try:
        summary = sheets_api.get_contragent_summary(callback_data.name)
        summary_text = ""
        if summary:
            realization = summary.get('total_realization', 0)
            payment = summary.get('total_payment', 0)
            debt = summary.get('debt', 0)
            summary_text = (f"<b>Текущие данные:</b>\n"
                            f"  - Реализация: <b>{realization:,.2f}</b> руб.\n"
                            f"  - Оплаты: <b>{payment:,.2f}</b> руб.\n"
                            f"  - Долг: <b>{debt:,.2f}</b> руб.\n\n").replace(',', ' ')
        else:
            logging.warning(f"Could not get summary for contragent '{callback_data.name}'.", extra=log_extra)
            summary_text = "Не удалось загрузить текущую сводку.\n\n"

        final_text = (f"Выбран контрагент: <b>{callback_data.name}</b>\n\n{summary_text}"
                      f"Введите сумму поступившей оплаты (можно отрицательную, например, для возврата):")

        await query.message.edit_text(final_text)
        await state.set_state(AddPaymentState.entering_payment_amount)
        logging.info("State set to 'entering_payment_amount'.", extra=log_extra)

    except TelegramBadRequest as e:
        if "message is not modified" not in str(e): logging.error("TelegramBadRequest on contragent selection.",
                                                                  exc_info=True, extra=log_extra)
    except Exception as e:
        logging.error("Failed to handle contragent selection.", exc_info=True, extra=log_extra)
        try:
            await query.message.edit_text("Произошла ошибка при загрузке данных по контрагенту.")
        except TelegramBadRequest:
            pass
        await state.clear()
    finally:
        await query.answer()


@router.message(AddPaymentState.entering_payment_amount)
async def enter_payment_amount(message: Message, state: FSMContext):
    user_data = await state.get_data()
    log_extra = {**get_log_extra(message.from_user), 'state_data': user_data, 'entered_text': message.text}
    logging.info("Handling entered payment amount.", extra=log_extra)

    # Проверка, что состояние не пустое (на всякий случай)
    if not user_data.get("row_num") or not user_data.get("name"):
        logging.warning("FSM state is empty in enter_payment_amount.", extra=log_extra)
        await state.clear()
        await message.answer("Произошла ошибка состояния. Пожалуйста, начните операцию заново.")
        return

    # === Блок обработки суммы ===
    try:
        amount = float(message.text.strip().replace(',', '.').replace(' ', ''))
        log_extra['parsed_amount'] = amount
    except (ValueError, TypeError):
        logging.warning("Invalid format for payment amount.", extra=log_extra)
        await message.answer("<b>Неверный формат суммы.</b> Введите число, например: 15000.50")
        # Не сбрасываем состояние, даем пользователю еще одну попытку
        await state.set_state(AddPaymentState.entering_payment_amount)
        return

    # --- Сумма корректна, теперь можно сбросить состояние и выполнять действия ---
    # Это предотвратит повторное срабатывание этого хендлера на случайные сообщения.
    await state.clear()
    logging.info("State cleared after successful amount parsing.", extra=log_extra)

    try:
        contragent_name = user_data["name"]
        row_num = user_data["row_num"]

        # Обновляем соединение и получаем старые данные *перед* записью
        sheets_api.refresh_spreadsheet_connection()
        old_summary = sheets_api.get_contragent_summary(contragent_name)
        old_payment_total = old_summary.get('total_payment', 0.0) if old_summary else 0.0

        # Записываем платеж
        success = sheets_api.add_payment(row_num, amount)

        if success:
            logging.info("sheets_api.add_payment returned success.", extra=log_extra)
            await message.answer(
                f"✅ Оплата от <b>{contragent_name}</b> на сумму {amount:,.2f} руб. зачислена.".replace(',', ' ')
            )

            # Отправка сигнала в другой бот
            try:
                op_bot_api.create_payment_signal(contragent_name, amount)
            except Exception as e:
                logging.error("Failed to create bonus signal.", exc_info=True, extra=log_extra)

            # Ожидание обновления данных в таблице
            summary = None
            logging.info("Polling for updated summary...", extra=log_extra)
            for i in range(5):
                await asyncio.sleep(2)
                current_summary = sheets_api.get_contragent_summary(contragent_name)
                # Проверяем, что данные действительно изменились
                if current_summary and abs(current_summary.get('total_payment', 0.0) - old_payment_total) >= abs(
                        amount):
                    summary = current_summary
                    logging.info(f"Summary updated on attempt {i + 1}.", extra=log_extra)
                    break

            # Формируем итоговое сообщение
            response_text = f"<b>Итог по контрагенту «{contragent_name}»:</b>\n"
            if summary:
                realization = summary.get('total_realization', 0)
                payment = summary.get('total_payment', 0)
                debt = summary.get('debt', 0)
                response_text += (f"  - Общая реализация: <b>{realization:,.2f}</b> руб.\n"
                                  f"  - Сумма оплат: <b>{payment:,.2f}</b> руб.\n"
                                  f"  - Дебиторская задолженность: <b>{debt:,.2f}</b> руб.").replace(',', ' ')
            else:
                logging.warning("Could not get updated summary after polling.", extra=log_extra)
                response_text += "Не удалось получить обновленную финансовую сводку. Возможно, таблица еще не обновилась."

            builder = InlineKeyboardBuilder()
            builder.button(text=f"➕ Еще по «{contragent_name}»",
                           callback_data=AccountantActions(action="add_same_contragent", row_num=row_num,
                                                           ))
            builder.button(text="👥 Выбрать другого", callback_data=AccountantActions(action="add_another_payment"))
            builder.adjust(2)
            await message.answer(response_text, reply_markup=builder.as_markup())

        else:  # если sheets_api.add_payment вернул False
            logging.error("sheets_api.add_payment returned failure.", extra=log_extra)
            await message.answer(
                "❗️ Произошла ошибка при сохранении данных в Google Sheets. Состояние сброшено, попробуйте снова.")

    except Exception as e:
        logging.critical("Unhandled exception in enter_payment_amount after state clear.", exc_info=True,
                         extra=log_extra)
        await message.answer(
            "Произошла непредвиденная ошибка. Сообщите администратору. Состояние сброшено, попробуйте снова.")
        # Убедимся, что состояние точно сброшено в случае любой ошибки
        await state.clear()


@router.callback_query(AccountantActions.filter(F.action == "add_same_contragent"))
async def handle_add_same_contragent(query: CallbackQuery, callback_data: AccountantActions, state: FSMContext):
    # ### ИЗМЕНЕНИЕ ЗДЕСЬ ###
    row_num = callback_data.row_num
    log_extra = {**get_log_extra(query.from_user), 'row_num': row_num}
    logging.info("Handling 'Add more for same contragent' button.", extra=log_extra)

    try:
        await query.message.edit_reply_markup(reply_markup=None)
    except TelegramBadRequest:
        pass

    try:
        # Получаем имя контрагента из таблицы по номеру строки
        contragent_name = sheets_api.get_contragent_name_by_row(row_num)  # <- НУЖНО СОЗДАТЬ ЭТУ ФУНКЦИЮ
        if not contragent_name:
            logging.error(f"Could not find contragent name for row_num {row_num}.", extra=log_extra)
            await query.message.answer("Не удалось найти контрагента. Пожалуйста, начните заново.")
            await query.answer()
            return

        # Теперь, когда у нас есть и имя, и номер, мы можем вызвать хендлер, как и раньше
        log_extra['contragent'] = contragent_name
        logging.info("Found contragent name, proceeding to payment dialog.", extra=log_extra)
        await handle_contragent_for_payment(query, SelectContragentForPayment(row_num=row_num, name=contragent_name),
                                            state)

    except Exception as e:
        logging.error("Error while fetching contragent name for 'add_same_contragent'.", exc_info=True, extra=log_extra)
        await query.message.answer("Произошла ошибка при получении данных контрагента. Попробуйте начать заново.")
        await query.answer()


@router.callback_query(AccountantActions.filter(F.action == "add_another_payment"))
async def handle_add_another_payment(query: CallbackQuery, state: FSMContext):
    log_extra = get_log_extra(query.from_user)
    logging.info("Handling 'Choose another contragent' button, restarting dialog.", extra=log_extra)
    try:
        await query.message.edit_reply_markup(reply_markup=None)
    except TelegramBadRequest:
        pass
    await start_add_payment(query.message, state)
    await query.answer()


# === ДИАЛОГ "ОПЛАТИТЬ НЕГАБАРИТ" ===

@router.message(F.text == "💸 Оплатить негабарит")
async def start_close_oversized_payment(message: Message, state: FSMContext):
    log_extra = get_log_extra(message.from_user)
    logging.info("Start 'Oversized Payment' dialog.", extra=log_extra)
    await state.clear()
    try:
        periods = trawl_sheets_api.get_unpaid_oversized_periods()
        if not periods:
            logging.warning("No unpaid oversized periods found.", extra=log_extra)
            await message.answer("На данный момент нет неоплаченных периодов по негабариту.")
            return

        builder = InlineKeyboardBuilder()
        for p in periods: builder.button(text=p['period'], callback_data=SelectOversizedPeriod(period=p['period']))
        builder.adjust(1)
        await message.answer("<b>Шаг 1/2:</b> Выберите период для выплаты за негабарит:",
                             reply_markup=builder.as_markup())
        await state.set_state(CloseOversizedPaymentState.choosing_period)
        logging.info("State set to 'choosing_period' for oversized payment.", extra=log_extra)
    except Exception as e:
        logging.error("Failed to start 'Oversized Payment' dialog.", exc_info=True, extra=log_extra)
        await message.answer("Произошла ошибка при получении данных о периодах. Попробуйте позже.")


@router.callback_query(CloseOversizedPaymentState.choosing_period, SelectOversizedPeriod.filter())
async def handle_oversized_period(query: CallbackQuery, callback_data: SelectOversizedPeriod, state: FSMContext):
    period = callback_data.period
    log_extra = {**get_log_extra(query.from_user), 'selected_period': period}
    logging.info("Handling oversized period selection.", extra=log_extra)
    await state.update_data(period=period)
    try:
        drivers = trawl_sheets_api.get_unpaid_drivers_for_oversized_period(period)
        if not drivers:
            logging.warning(f"No unpaid drivers in oversized period '{period}'.", extra=log_extra)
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
        await query.message.edit_text(
            f"<b>Шаг 2/2:</b> Выбран период <b>{period}</b>.\n\nВыберите водителя для оплаты:",
            reply_markup=builder.as_markup())
        await state.set_state(CloseOversizedPaymentState.choosing_driver)
        logging.info("State set to 'choosing_driver' for oversized payment.", extra=log_extra)
    except TelegramBadRequest as e:
        if "message is not modified" not in str(e): logging.error("TelegramBadRequest on oversized period selection.",
                                                                  exc_info=True, extra=log_extra)
    except Exception as e:
        logging.error("Failed to get drivers for oversized period.", exc_info=True, extra=log_extra)
        await query.message.edit_text("Произошла ошибка при загрузке водителей.")
        await state.clear()
    finally:
        await query.answer()


@router.callback_query(CloseOversizedPaymentState.choosing_driver, SelectOversizedDriver.filter())
async def handle_oversized_driver(query: CallbackQuery, callback_data: SelectOversizedDriver, state: FSMContext):
    log_extra = {**get_log_extra(query.from_user), 'selected_row_num': callback_data.row_num}
    logging.info("Handling oversized driver selection.", extra=log_extra)

    driver_info_text = ""
    fio = "Неизвестно"
    payment = "0 руб."
    for row in query.message.reply_markup.inline_keyboard:
        for button in row:
            if button.callback_data == callback_data.pack():
                driver_info_text = button.text
                fio = driver_info_text.split(' (')[0]
                payment = driver_info_text.split(' (')[1].replace(')', '')
                break

    builder = InlineKeyboardBuilder()
    builder.button(text="✅ Подтвердить выплату", callback_data=ConfirmOversizedPayment(row_num=callback_data.row_num))
    builder.button(text="« Назад к списку", callback_data="back_to_ov_drivers")
    builder.adjust(1)

    try:
        await query.message.edit_text(
            f"<b>Подтверждение выплаты за негабарит:</b>\n\n<b>Водитель:</b> {fio}\n<b>Сумма к выплате:</b> {payment}\n\nОтметить эту выплату как <b>'Выплачено'</b>?",
            reply_markup=builder.as_markup())
        await state.set_state(CloseOversizedPaymentState.confirming_payment)
        logging.info("State set to 'confirming_payment' for oversized.", extra=log_extra)
    except TelegramBadRequest as e:
        if "message is not modified" not in str(e): logging.error("TelegramBadRequest on oversized driver selection.",
                                                                  exc_info=True, extra=log_extra)
    finally:
        await query.answer()


@router.callback_query(CloseOversizedPaymentState.confirming_payment, ConfirmOversizedPayment.filter())
async def process_oversized_payment(query: CallbackQuery, callback_data: ConfirmOversizedPayment, state: FSMContext):
    user_data = await state.get_data()
    log_extra = {**get_log_extra(query.from_user), 'row_to_pay': callback_data.row_num,
                 'period': user_data.get("period")}
    logging.info("Processing oversized payment confirmation.", extra=log_extra)

    success = trawl_sheets_api.mark_oversized_payment_as_paid(callback_data.row_num)
    if success:
        logging.info("Successfully marked oversized payment as paid in sheets.", extra=log_extra)
        await query.answer("✅ Статус изменен на 'Выплачено'", show_alert=True)
        await handle_oversized_period(query, SelectOversizedPeriod(period=user_data.get("period")), state)
    else:
        logging.error("Failed to mark oversized payment as paid in sheets.", extra=log_extra)
        await query.answer("❗️ Ошибка при обновлении статуса", show_alert=True)
        try:
            await query.message.edit_text("Произошла ошибка. Попробуйте снова.")
        except TelegramBadRequest:
            pass
        await state.clear()


@router.callback_query(StateFilter(CloseOversizedPaymentState), F.data == "back_to_ov_drivers")
async def back_to_ov_driver_list(query: CallbackQuery, state: FSMContext):
    user_data = await state.get_data()
    logging.info("Navigating back to oversized driver list.", extra=get_log_extra(query.from_user))
    await handle_oversized_period(query, SelectOversizedPeriod(period=user_data.get("period")), state)


@router.callback_query(StateFilter(CloseOversizedPaymentState), F.data == "back_to_ov_periods")
async def back_to_ov_period_list(query: CallbackQuery, state: FSMContext):
    logging.info("Navigating back to oversized period list.", extra=get_log_extra(query.from_user))
    try:
        await query.message.delete()
    except TelegramBadRequest:
        pass
    await start_close_oversized_payment(query.message, state)


# === ДИАЛОГ "ЗАКРЫТЬ КОМАНДИРОВОЧНЫЕ" ===

@router.message(F.text == "🧾 Закрыть командировочные")
async def start_close_trip_payment(message: Message, state: FSMContext):
    log_extra = get_log_extra(message.from_user)
    logging.info("Start 'Close Trip Payment' dialog.", extra=log_extra)
    await state.clear()
    try:
        periods = sheets_api.get_unpaid_trip_periods()
        if not periods:
            logging.warning("No unpaid trip periods found.", extra=log_extra)
            await message.answer("На данный момент нет неоплаченных периодов по командировочным.")
            return

        builder = InlineKeyboardBuilder()
        for p in periods: builder.button(text=p['period'], callback_data=SelectPeriod(period=p['period']))
        builder.adjust(1)
        await message.answer("<b>Шаг 1/2:</b> Выберите период, за который хотите произвести выплату:",
                             reply_markup=builder.as_markup())
        await state.set_state(CloseTripPaymentState.choosing_period)
        logging.info("State set to 'choosing_period' for trip payment.", extra=log_extra)
    except Exception as e:
        logging.error("Failed to start 'Close Trip Payment' dialog.", exc_info=True, extra=log_extra)
        await message.answer("Произошла ошибка при получении данных. Попробуйте позже.")


@router.callback_query(CloseTripPaymentState.choosing_period, SelectPeriod.filter())
async def handle_period_selection(query: CallbackQuery, callback_data: SelectPeriod, state: FSMContext):
    period = callback_data.period
    log_extra = {**get_log_extra(query.from_user), 'selected_period': period}
    logging.info("Handling trip payment period selection.", extra=log_extra)
    await state.update_data(period=period)
    try:
        drivers = sheets_api.get_unpaid_drivers_for_period(period)
        if not drivers:
            logging.warning(f"No unpaid drivers in trip period '{period}'.", extra=log_extra)
            await query.message.edit_text(
                f"В периоде <b>{period}</b> не найдено машинистов с неоплаченными командировочными.")
            await state.clear()
            return

        builder = InlineKeyboardBuilder()
        for driver in drivers:
            payment_str = f"{float(driver.get('payment', 0)):,} руб.".replace(',', ' ')
            text = f"{driver.get('fio')} ({payment_str})"
            builder.row(
                InlineKeyboardButton(text=text, callback_data=SelectDriverToPay(row_num=driver.get('row_num')).pack()))
        builder.row(InlineKeyboardButton(text="« Назад к выбору периода", callback_data="back_to_periods"))

        await query.message.edit_text(
            f"<b>Шаг 2/2:</b> Выбран период <b>{period}</b>.\n\nВыберите машиниста для оплаты:",
            reply_markup=builder.as_markup())
        await state.set_state(CloseTripPaymentState.choosing_driver)
        logging.info("State set to 'choosing_driver' for trip payment.", extra=log_extra)
    except TelegramBadRequest as e:
        if "message is not modified" not in str(e): logging.error("TelegramBadRequest on trip period selection.",
                                                                  exc_info=True, extra=log_extra)
    except Exception as e:
        logging.error("Failed to handle trip period selection.", exc_info=True, extra=log_extra)
        try:
            await query.message.edit_text("Произошла ошибка при загрузке данных.")
        except TelegramBadRequest:
            pass
        await state.clear()
    finally:
        await query.answer()


@router.callback_query(CloseTripPaymentState.choosing_driver, SelectDriverToPay.filter())
async def handle_driver_selection(query: CallbackQuery, callback_data: SelectDriverToPay, state: FSMContext):
    log_extra = {**get_log_extra(query.from_user), 'selected_row_num': callback_data.row_num}
    logging.info("Handling trip payment driver selection.", extra=log_extra)

    driver_info_text = ""
    fio = "Неизвестно"
    payment = "0"
    for row in query.message.reply_markup.inline_keyboard:
        button = row[0]
        if button.callback_data == callback_data.pack():
            driver_info_text = button.text
            parts = driver_info_text.rsplit(' (', 1)
            fio = parts[0]
            payment = parts[1][:-5] if len(parts) > 1 else "N/A"
            break

    builder = InlineKeyboardBuilder()
    builder.button(text="✅ Оплатить", callback_data=ConfirmPayment(action="pay", row_num=callback_data.row_num))
    builder.button(text="« Назад к списку", callback_data="back_to_drivers")
    builder.adjust(1)

    try:
        await query.message.edit_text(
            f"<b>Подтверждение оплаты:</b>\n\n<b>Машинист:</b> {fio}\n<b>Сумма к выплате:</b> {payment} руб.\n\nОтметить эту выплату как <b>'Оплачен'</b>?",
            reply_markup=builder.as_markup())
        await state.set_state(CloseTripPaymentState.confirming_payment)
        logging.info("State set to 'confirming_payment' for trip payment.", extra=log_extra)
    except TelegramBadRequest as e:
        if "message is not modified" not in str(e): logging.error("TelegramBadRequest on trip driver selection.",
                                                                  exc_info=True, extra=log_extra)
    finally:
        await query.answer()


@router.callback_query(CloseTripPaymentState.confirming_payment, ConfirmPayment.filter(F.action == "pay"))
async def process_payment_confirmation(query: CallbackQuery, callback_data: ConfirmPayment, state: FSMContext):
    user_data = await state.get_data()
    log_extra = {**get_log_extra(query.from_user), 'row_to_pay': callback_data.row_num,
                 'period': user_data.get("period")}
    logging.info("Processing trip payment confirmation.", extra=log_extra)

    success = sheets_api.mark_trip_payment_as_paid(callback_data.row_num)
    if success:
        logging.info("Successfully marked trip payment as paid.", extra=log_extra)
        await query.answer("✅ Статус изменен на 'Оплачен'", show_alert=True)
        await handle_period_selection(query, SelectPeriod(period=user_data.get("period")), state)
    else:
        logging.error("Failed to mark trip payment as paid.", extra=log_extra)
        await query.answer("❗️ Ошибка при обновлении статуса", show_alert=True)
        try:
            await query.message.edit_text("Произошла ошибка. Попробуйте снова.")
        except TelegramBadRequest:
            pass
        await state.clear()


@router.callback_query(StateFilter(CloseTripPaymentState), F.data == "back_to_drivers")
async def back_to_driver_list(query: CallbackQuery, state: FSMContext):
    user_data = await state.get_data()
    logging.info("Navigating back to trip driver list.", extra=get_log_extra(query.from_user))
    await handle_period_selection(query, SelectPeriod(period=user_data.get("period")), state)


@router.callback_query(StateFilter(CloseTripPaymentState), F.data == "back_to_periods")
async def back_to_period_list(query: CallbackQuery, state: FSMContext):
    logging.info("Navigating back to trip period list.", extra=get_log_extra(query.from_user))
    try:
        await query.message.delete()
    except TelegramBadRequest:
        pass
    await start_close_trip_payment(query.message, state)


# === БЛОК ОБРАБОТКИ ПУТЕВЫХ ЛИСТОВ ===

@router.callback_query(WaybillDecision.filter(F.action == "approve"))
async def approve_waybill(query: CallbackQuery, callback_data: WaybillDecision, bot: Bot):
    log_extra = {**get_log_extra(query.from_user), 'driver_id': callback_data.driver_id, 'action': 'approve_waybill'}
    logging.info("Approving waybill.", extra=log_extra)
    approver_role = get_user_role(query.from_user.id)
    log_extra['approver_role'] = approver_role
    role_text = {"Админ": "Админом", "Бухгалтер": "Бухгалтером"}.get(approver_role, approver_role)
    signature = f"\n\n<b>✅ ПРИНЯТО</b> {role_text}"

    try:
        await query.message.edit_caption(caption=query.message.caption + signature, reply_markup=None)
    except TelegramBadRequest as e:
        if "message is not modified" in str(e):
            logging.info("Ignoring 'not modified' on waybill approval (double-click).", extra=log_extra)
        else:
            logging.error("TelegramBadRequest on waybill approval.", exc_info=True, extra=log_extra)
    except Exception as e:
        logging.error("Failed to edit waybill caption on approval.", exc_info=True, extra=log_extra)

    try:
        await bot.send_message(callback_data.driver_id, f"👍 Ваш путевой лист был принят {role_text.lower()}.")
    except Exception as e:
        logging.warning(f"Failed to send approval notification to driver {callback_data.driver_id}.", exc_info=True,
                        extra=log_extra)
    await query.answer("Статус обновлен: ПРИНЯТО")


@router.callback_query(WaybillDecision.filter(F.action == "reject"))
async def start_waybill_rejection(query: CallbackQuery, callback_data: WaybillDecision, state: FSMContext, bot: Bot):
    log_extra = {**get_log_extra(query.from_user), 'driver_id': callback_data.driver_id,
                 'action': 'start_reject_waybill'}
    logging.info("Starting waybill rejection process.", extra=log_extra)
    try:
        await state.update_data(driver_id=callback_data.driver_id, original_chat_id=query.message.chat.id,
                                original_message_id=query.message.message_id, original_caption=query.message.caption)
        await state.set_state(RejectWaybillState.entering_reason)
        await query.message.edit_reply_markup(reply_markup=None)
        await query.answer("Введите причину")
        await query.message.answer("Пожалуйста, введите причину отклонения (или напишите 'отмена'):")
        logging.info("State set to 'entering_reason' for waybill rejection.", extra=log_extra)
    except TelegramBadRequest as e:
        if "message is not modified" in str(e):
            logging.info("Ignoring 'not modified' on start waybill rejection (double-click).",
                         extra=log_extra)
            await query.answer("Введите причину", show_alert=True)
        else:
            logging.error("TelegramBadRequest on start waybill rejection.", exc_info=True, extra=log_extra)
    except Exception as e:
        logging.error("Failed to start waybill rejection.", exc_info=True, extra=log_extra)


@router.message(RejectWaybillState.entering_reason, F.text)
async def handle_rejection_reason(message: Message, state: FSMContext, bot: Bot):
    user_data = await state.get_data()
    log_extra = {**get_log_extra(message.from_user), 'state_data': user_data}
    if message.text.lower() == 'отмена':
        logging.info("Waybill rejection cancelled by user.", extra=log_extra)
        await state.clear()
        builder = InlineKeyboardBuilder()
        builder.button(text="✅ Принять",
                       callback_data=WaybillDecision(action="approve", driver_id=user_data.get('driver_id')))
        builder.button(text="❌ Отклонить",
                       callback_data=WaybillDecision(action="reject", driver_id=user_data.get('driver_id')))
        try:
            await bot.edit_message_reply_markup(chat_id=user_data.get('original_chat_id'),
                                                message_id=user_data.get('original_message_id'),
                                                reply_markup=builder.as_markup())
        except Exception as e:
            logging.error("Failed to restore buttons on rejection cancellation.", exc_info=True, extra=log_extra)
        await message.answer("Действие отменено.")
        return

    reason = message.text
    log_extra['rejection_reason'] = reason
    logging.info("Handling entered rejection reason.", extra=log_extra)
    rejecter_role = get_user_role(message.from_user.id)
    role_text = {"Админ": "Админом", "Бухгалтер": "Бухгалтером"}.get(rejecter_role, rejecter_role)
    signature = f"\n\n<b>❌ ОТКЛОНЕНО</b> {role_text}\n<b>Причина:</b> {reason}"

    try:
        await bot.edit_message_caption(chat_id=user_data.get('original_chat_id'),
                                       message_id=user_data.get('original_message_id'),
                                       caption=user_data.get('original_caption') + signature)
    except Exception as e:
        logging.error("Failed to edit waybill caption on rejection.", exc_info=True, extra=log_extra)

    rejection_text = (
        f"❗️ <b>Ваш путевой лист был отклонен {role_text.lower()}.</b>\n\n<b>Комментарий:</b> {reason}\n\nПожалуйста, исправьте недочеты и сдайте путевой лист заново.")
    try:
        await bot.send_message(user_data.get('driver_id'), rejection_text)
        await message.answer("✅ Причина сохранена, уведомление водителю отправлено.")
    except Exception as e:
        logging.warning(f"Failed to send rejection notification to driver {user_data.get('driver_id')}.", exc_info=True,
                        extra=log_extra)
        await message.answer("❗️ Не удалось отправить уведомление водителю. Возможно, он заблокировал бота.")
    await state.clear()


# === ЗАПУСК ДИАЛОГА "ДОБАВИТЬ ОБЪЕКТ" (ПРОКСИ) ===

@router.message(F.text == "➕ Новый договор")
async def proxy_start_new_contract(message: Message, state: FSMContext):
    log_extra = get_log_extra(message.from_user)
    logging.info("Proxying request to 'start_new_contract' handler from manager.", extra=log_extra)
    await manager.start_new_contract(message, state)