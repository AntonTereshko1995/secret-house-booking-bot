from datetime import date, datetime, time
from typing import Optional

from src.models.enum.tariff import Tariff
from src.services.api_service import PricingApiService
from src.services.review_window import minsk_today


def get_name(tariff: Tariff) -> str:
    if tariff == Tariff.DAY:
        return "Суточно от 3 человек"
    elif tariff == Tariff.DAY_FOR_COUPLE:
        return "Суточно для двоих"
    elif tariff == Tariff.HOURS_12:
        return "12 часов"
    elif tariff == Tariff.WORKER:
        return "Рабочий"
    elif tariff == Tariff.INCOGNITA_DAY:
        return "Инкогнито (Суточно)"
    elif tariff == Tariff.INCOGNITA_HOURS:
        return "Инкогнито (12 часов)"
    elif tariff == Tariff.INCOGNITA_WORKER:
        return "Инкогнито (Рабочий)"
    elif tariff == Tariff.GIFT:
        return "Подарочный сертификат"


def get_by_value(value: int) -> Tariff:
    if value == Tariff.DAY.value:
        return Tariff.DAY
    elif value == Tariff.DAY_FOR_COUPLE.value:
        return Tariff.DAY_FOR_COUPLE
    elif value == Tariff.HOURS_12.value:
        return Tariff.HOURS_12
    elif value == Tariff.WORKER.value:
        return Tariff.WORKER
    elif value == Tariff.INCOGNITA_HOURS.value:
        return Tariff.INCOGNITA_HOURS
    elif value == Tariff.INCOGNITA_DAY.value:
        return Tariff.INCOGNITA_DAY
    elif value == Tariff.INCOGNITA_WORKER.value:
        return Tariff.INCOGNITA_WORKER
    elif value == Tariff.GIFT.value:
        return Tariff.GIFT


def get_by_str(value_str: str) -> Tariff:
    # TODO exception
    value = int(value_str)
    return get_by_value(value)


def is_booking_available(tariff: Tariff, start_date: date) -> bool:
    if tariff != Tariff.WORKER:
        return True

    if (
        start_date.weekday() == 4
        or start_date.weekday() == 5
        or start_date.weekday() == 6
    ):
        return False

    return True


# Guests may start these tariffs from Monday to Thursday only.
# Mirrors services/booking_rules.py in secret-house-api.
WORK_TARIFFS = (Tariff.WORKER, Tariff.INCOGNITA_WORKER)
WORK_WEEKDAYS = (0, 1, 2, 3)  # date.weekday(): 0 = Monday … 3 = Thursday

WORK_WEEKDAYS_REASON = "Рабочий тариф доступен только с понедельника по четверг."


def is_work_tariff_day_blocked(tariff: Tariff, start_date: date) -> bool:
    """Return True if a guest may not start a work tariff on this day of the week."""
    return tariff in WORK_TARIFFS and start_date.weekday() not in WORK_WEEKDAYS


# Guests may book these tariffs for Friday/Saturday only on the day of arrival.
# Mirrors services/booking_rules.py in secret-house-api. The admin can switch it off.
ADVANCE_BLOCKED_TARIFFS = (Tariff.HOURS_12,)
ADVANCE_BLOCKED_WEEKDAYS = (4, 5)  # date.weekday(): 4 = Friday, 5 = Saturday

ADVANCE_BLOCKED_REASON = (
    "Тариф '12 часов' на пятницу и субботу можно забронировать только в день заезда."
)


def is_advance_booking_blocked(
    tariff: Tariff, start_date: date, today: Optional[date] = None
) -> bool:
    """Return True if a guest may not book this tariff for this day yet."""
    # datetime is a subclass of date, but comparing the two raises TypeError.
    if isinstance(start_date, datetime):
        start_date = start_date.date()
    return (
        tariff in ADVANCE_BLOCKED_TARIFFS
        and start_date.weekday() in ADVANCE_BLOCKED_WEEKDAYS
        and start_date > (today or minsk_today())
        and PricingApiService().is_weekend_12h_rule_active()
    )


def get_start_date_rejection(tariff: Tariff, start_date: date) -> Optional[str]:
    """Return why a guest may not check in on this day, or None if they may."""
    if is_work_tariff_day_blocked(tariff, start_date):
        reason = WORK_WEEKDAYS_REASON
    elif is_advance_booking_blocked(tariff, start_date):
        reason = ADVANCE_BLOCKED_REASON
    else:
        return None
    return (
        "❌ <b>Ошибка!</b>\n\n"
        f"⏳ <b>{reason}</b>\n"
        "🔄 Пожалуйста, выберите новую дату начала бронирования."
    )


def filter_start_days(tariff: Tariff, days: list[date]) -> list[date]:
    """Drop the days a guest may not pick yet, so the calendar shows them as ⛔."""
    return [
        day
        for day in days
        if not is_work_tariff_day_blocked(tariff, day)
        and not is_advance_booking_blocked(tariff, day)
    ]


def get_start_date_hint(tariff: Tariff) -> str:
    """Return a note for the check-in calendar, or an empty string."""
    if tariff in WORK_TARIFFS:
        return f"\n\nℹ️ {WORK_WEEKDAYS_REASON}"
    if (
        tariff in ADVANCE_BLOCKED_TARIFFS
        and PricingApiService().is_weekend_12h_rule_active()
    ):
        return f"\n\nℹ️ {ADVANCE_BLOCKED_REASON}"
    return ""


def is_interval_in_allowed_ranges(check_start: time, check_end: time) -> bool:
    daytime_start = time(11, 0)
    daytime_end = time(20, 0)

    night_start = time(22, 0)
    night_end = time(9, 0)

    def is_in_daytime_range(start: time, end: time) -> bool:
        return daytime_start <= start < end <= daytime_end

    def is_in_night_range(start: time, end: time) -> bool:
        if start >= night_start or start < night_end:
            if start >= night_start:
                return end >= night_start or end <= night_end
            else:
                return end <= night_end
        return False

    return is_in_daytime_range(check_start, check_end) or is_in_night_range(
        check_start, check_end
    )
