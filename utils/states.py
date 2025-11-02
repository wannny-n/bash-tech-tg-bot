# Файл: /utils/states.py (ПОЛНАЯ ВЕРСИЯ)

from aiogram.fsm.state import State, StatesGroup

class RegistrationState(StatesGroup):
    entering_fio = State()
class ReportState(StatesGroup):
    entering_report_date = State() # <-- Здесь будем вводить дату текстом
    choosing_shift = State()       # <-- Новое состояние для выбора смены
    choosing_day_type = State()
    choosing_vehicle_type = State()
    choosing_vehicle = State()
    entering_vehicle = State()
    entering_work_hours = State()
    entering_repair_hours = State()
    entering_fuel = State()
    choosing_downtime_type = State()
    choosing_condition = State()
    asking_about_mileage = State()  # <-- НОВОЕ
    entering_mileage = State()
    confirming_report = State()

# Файл: /utils/states.py
class MarkTOState(StatesGroup):
    choosing_vehicle_type = State() # <-- НОВОЕ
    choosing_vehicle = State()
    choosing_to_type = State()
    entering_fact_data = State()  # <-- ДОБАВЬТЕ ЭТУ СТРОКУ
    entering_comment = State()  # <-- И ЭТУ

# Файл: /utils/states.py
class AddContragentState(StatesGroup):
    entering_contragent_name = State()
    entering_object_name = State()
    choosing_vehicle_type = State() # <-- НОВОЕ
    choosing_gos_nomer = State()    # <-- НОВОЕ
    entering_rate = State()
    entering_start_date = State()

class ManageObjectState(StatesGroup):
    choosing_object_to_close = State()
    confirming_close = State()
    entering_close_date = State()

class AddPaymentState(StatesGroup):
    choosing_contragent = State()
    entering_payment_amount = State()

# Файл: /utils/states.py
class AdminUserState(StatesGroup):
    choosing_action = State()
    entering_phone_to_add = State()
    choosing_role_to_add = State()
    choosing_user_to_delete = State()
    confirming_delete = State()

# Файл: /utils/states.py
# ... (код других классов) ...

class AddVehicleState(StatesGroup):
    entering_gos_nomer = State()
    entering_model = State()
    entering_fuel_norm = State()

class EditRateState(StatesGroup):
    choosing_driver = State()
    entering_new_rate = State()

# Файл: /utils/states.py
# ... (код других классов) ...

class AddDriverState(StatesGroup):
    entering_phone = State()
    entering_fio = State()
    entering_rate = State()

class WaybillState(StatesGroup):
    waiting_for_photo1 = State()
    waiting_for_photo2 = State()


class NewContractState(StatesGroup):
    """Состояния для диалога добавления нового объекта/договора."""
    entering_contragent = State()
    entering_object = State()
    entering_address = State()
    choosing_vehicle = State()
    entering_rate = State()
    entering_relocation_cost = State()
    entering_shift_type = State()
    entering_start_date = State()
    confirming = State()


class EditContractState(StatesGroup):
    """Состояния для диалога изменения существующего договора."""
    choosing_contract = State()  # Шаг 1: Выбор контракта для редактирования
    choosing_action = State()  # Шаг 2: Выбор действия (остановить, добавить, изменить)

    # Состояния для под-диалогов
    entering_stop_date = State()  # Для "Остановить технику"
    choosing_vehicle_to_add = State()  # Для "Добавить технику" - Шаг 1
    entering_rate_for_new_vehicle = State()  # Для "Добавить технику" - Шаг 2
    entering_shift_type_for_edit = State()  # Для "Изменить сменность"
    # <<< НАШИ НОВЫЕ СОСТОЯНИЯ >>>
    choosing_vehicle_for_rate_change = State()
    entering_new_rate = State()
    entering_change_date = State()
    entering_stop_date_manual = State()

class BroadcastState(StatesGroup):
    entering_message = State()
    choosing_target = State()
    confirming = State()

# Файл: utils/states.py

# ... (другие стейты) ...

class CloseTripPaymentState(StatesGroup):
    choosing_period = State()
    choosing_driver = State()
    confirming_payment = State()


class CorrectHoursState(StatesGroup):
    """Состояния для диалога корректировки часов машиниста."""
    entering_vehicle_and_date = State()  # Просим "Госномер ДД.ММ"
    showing_current_hours = State()  # Показываем текущие и просим подтвердить
    entering_correct_work_hours = State()
    entering_correct_repair_hours = State()
    confirming_correction = State()


class TrawlState(StatesGroup):
    # Состояния для сценария сдачи отчета водителем
    entering_report_date = State()
    choosing_shift = State()
    report_choosing_model = State()
    report_entering_total_mileage = State()
    report_entering_oversized_mileage = State()
    report_entering_city_trips = State()
    report_entering_double_trips = State()
    report_entering_loadings = State()
    report_entering_unloadings = State()
    report_entering_repair_hours = State()
    report_confirming = State()

    # Состояния для сценария отметки ТО механиком/админом
    to_choosing_model = State()
    to_entering_date = State()
    to_entering_mileage = State()

# utils/states.py

class CloseOversizedPaymentState(StatesGroup):
    choosing_period = State()
    choosing_driver = State()
    confirming_payment = State()

class RejectWaybillState(StatesGroup):
    entering_reason = State()