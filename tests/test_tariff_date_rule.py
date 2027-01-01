"""Tariff date rules: '12 часов' on Fri/Sat on the day only, work tariffs Mon–Thu."""
import asyncio
import os
import sys
from datetime import date, datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from src.helpers import tariff_helper
from src.models.enum.tariff import Tariff
from src.services.api_service import PricingApiService
from src.services.calendar_service import CalendarService
from src.services.gpt_service import GptService

# The handlers create these clients on import, and they need real credentials.
with (
    patch.object(CalendarService.__wrapped__, "__init__", lambda self: None),
    patch.object(GptService.__wrapped__, "__init__", lambda self: None),
):
    from src.handlers import booking_handler, change_booking_date_handler

THU, FRI, SAT, SUN = (date(2027, 1, d) for d in (7, 8, 9, 10))


@pytest.fixture(autouse=True)
def rule_switch():
    """The admin's switch, on by default; no test may reach the real API."""
    with patch.object(tariff_helper, "PricingApiService") as service:
        switch = service.return_value.is_weekend_12h_rule_active
        switch.return_value = True
        yield switch


@pytest.mark.parametrize(
    "check_in, today, blocked",
    [
        (FRI, THU, True),
        (SAT, THU, True),
        (SAT, FRI, True),
        (FRI, FRI, False),
        (SAT, SAT, False),
        (SUN, THU, False),
        (THU, date(2027, 1, 4), False),
        (datetime(2027, 1, 9), THU, True),  # the calendar picker returns datetime
        (datetime(2027, 1, 9), SAT, False),
    ],
)
def test_rule(check_in, today, blocked):
    assert (
        tariff_helper.is_advance_booking_blocked(Tariff.HOURS_12, check_in, today)
        is blocked
    )


@pytest.mark.parametrize("tariff", [t for t in Tariff if t != Tariff.HOURS_12])
def test_other_tariffs_are_not_blocked(tariff):
    assert not tariff_helper.is_advance_booking_blocked(tariff, SAT, THU)


def test_rejection_texts():
    with patch.object(tariff_helper, "minsk_today", return_value=THU):
        assert "12 часов" in tariff_helper.get_start_date_rejection(Tariff.HOURS_12, SAT)
        assert "Рабочий" in tariff_helper.get_start_date_rejection(Tariff.WORKER, SAT)
        assert tariff_helper.get_start_date_rejection(Tariff.DAY, SAT) is None


def test_calendar_hides_blocked_days():
    with patch.object(tariff_helper, "minsk_today", return_value=FRI):
        days = [FRI, SAT, SUN]
        assert tariff_helper.filter_start_days(Tariff.HOURS_12, days) == [FRI, SUN]
        assert tariff_helper.filter_start_days(Tariff.DAY, days) == days
        assert tariff_helper.filter_start_days(None, days) == days


@pytest.mark.parametrize("tariff", [Tariff.WORKER, Tariff.INCOGNITA_WORKER])
def test_work_tariffs_start_from_monday_to_thursday_only(tariff, rule_switch):
    rule_switch.return_value = False  # the switch is for the 12-hour rule only
    week = [date(2027, 1, d) for d in range(8, 15)]  # Friday..Thursday
    assert tariff_helper.filter_start_days(tariff, week) == week[3:]
    for day in week[:3]:
        assert "Рабочий" in tariff_helper.get_start_date_rejection(tariff, day)
    for day in week[3:]:
        assert tariff_helper.get_start_date_rejection(tariff, day) is None
    assert "с понедельника по четверг" in tariff_helper.get_start_date_hint(tariff)


def test_switched_off_rule_blocks_nothing(rule_switch):
    rule_switch.return_value = False
    with patch.object(tariff_helper, "minsk_today", return_value=THU):
        assert tariff_helper.get_start_date_rejection(Tariff.HOURS_12, SAT) is None
        assert tariff_helper.filter_start_days(Tariff.HOURS_12, [FRI, SAT]) == [FRI, SAT]
        assert tariff_helper.get_start_date_hint(Tariff.HOURS_12) == ""


def test_switch_is_reread_after_a_minute_and_survives_api_errors():
    service = PricingApiService.__wrapped__()
    answers = [
        MagicMock(json=lambda: {"isWeekend12hRuleActive": False}),
        ConnectionError("API is down"),
        MagicMock(json=lambda: {"isWeekend12hRuleActive": True}),
    ]
    with (
        patch("src.services.api_service.requests.get", side_effect=answers) as get,
        patch("src.services.api_service.time.monotonic", return_value=1000.0) as clock,
        patch("src.services.api_service.LoggerService"),
    ):
        assert service.is_weekend_12h_rule_active() is False
        assert service.is_weekend_12h_rule_active() is False
        assert get.call_count == 1  # cached
        clock.return_value = 1061.0
        assert service.is_weekend_12h_rule_active() is False  # error keeps the last value
        clock.return_value = 1122.0
        assert service.is_weekend_12h_rule_active() is True


def test_admin_check_ignores_the_rule():
    """booking_details_handler (admin) calls is_booking_available only."""
    assert tariff_helper.is_booking_available(Tariff.HOURS_12, SAT)


def _pick_saturday(handler, today, tariff=Tariff.HOURS_12):
    update = MagicMock()
    update.callback_query.answer = AsyncMock()
    picked = (True, datetime(2027, 1, 9), False, False, False)
    with (
        patch.object(handler, "redis_service") as redis,
        patch.object(handler, "database_service", create=True) as database,
        patch.object(handler, "LoggerService"),
        patch.object(
            handler.calendar_picker,
            "process_calendar_selection",
            AsyncMock(return_value=picked),
        ),
        patch.object(handler, "start_date_message", AsyncMock()) as again,
        patch.object(handler, "start_time_message", AsyncMock()) as proceed,
        patch.object(tariff_helper, "minsk_today", return_value=today),
    ):
        redis.get_booking.return_value = MagicMock(tariff=tariff)
        database.get_booking_by_id.return_value = MagicMock(tariff=tariff)
        asyncio.run(handler.enter_start_date(update, MagicMock()))
    return again, proceed


@pytest.mark.parametrize("handler", [booking_handler, change_booking_date_handler])
def test_saturday_in_advance_is_refused(handler):
    again, proceed = _pick_saturday(handler, THU)
    proceed.assert_not_called()
    assert "12 часов" in again.call_args.kwargs["error_message"]


@pytest.mark.parametrize("handler", [booking_handler, change_booking_date_handler])
def test_saturday_on_the_day_is_accepted(handler):
    again, proceed = _pick_saturday(handler, SAT)
    again.assert_not_called()
    proceed.assert_awaited_once()


@pytest.mark.parametrize("handler", [booking_handler, change_booking_date_handler])
@pytest.mark.parametrize("tariff", [Tariff.WORKER, Tariff.INCOGNITA_WORKER])
def test_work_tariff_on_saturday_is_refused(handler, tariff):
    again, proceed = _pick_saturday(handler, SAT, tariff)
    proceed.assert_not_called()
    assert "Рабочий" in again.call_args.kwargs["error_message"]
