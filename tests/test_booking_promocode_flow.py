"""A refused promocode must never cost the guest a paid booking."""
import asyncio
import os
import sys
from unittest.mock import AsyncMock, MagicMock, patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from src.helpers.string_helper import split_telegram_message
from src.services.calendar_service import CalendarService
from src.services.database.booking_repository import PromocodeAlreadyUsedError
from src.services.gpt_service import GptService

# The handlers create these clients on import, and they need real credentials.
with (
    patch.object(CalendarService.__wrapped__, "__init__", lambda self: None),
    patch.object(GptService.__wrapped__, "__init__", lambda self: None),
):
    from src.api import server
    from src.handlers import booking_handler


def _check_contact(rejection):
    update = MagicMock()
    update.message.text = "@ivan_p"
    update.message.reply_text = AsyncMock()
    with (
        patch.object(booking_handler, "redis_service") as redis,
        patch.object(booking_handler, "database_service") as database,
        patch.object(booking_handler, "navigation_service"),
        patch.object(booking_handler, "LoggerService"),
        patch.object(booking_handler, "pay", AsyncMock()) as pay,
        patch.object(booking_handler, "confirm_pay", AsyncMock()) as confirm_pay,
    ):
        redis.get_booking.return_value = MagicMock(promocode_id=5, gift_id=None)
        database.get_promocode_rejection.return_value = rejection
        asyncio.run(booking_handler.check_user_contact(update, MagicMock()))
    return redis, pay, confirm_pay


def test_refused_code_is_dropped_before_payment():
    redis, pay, confirm_pay = _check_contact("Этот промокод именной")

    pay.assert_not_called()
    confirm_pay.assert_awaited_once()
    dropped = [call.args[1:] for call in redis.update_booking_field.call_args_list]
    assert ("promocode_id", None) in dropped
    assert ("promocode_discount", None) in dropped


def test_accepted_code_goes_to_payment():
    _redis, pay, confirm_pay = _check_contact(None)

    pay.assert_awaited_once()
    confirm_pay.assert_not_called()


def test_paid_booking_is_saved_when_code_was_spent_meanwhile():
    booking = MagicMock(id=7)
    with (
        patch.object(booking_handler, "redis_service") as redis,
        patch.object(booking_handler, "navigation_service"),
        patch.object(booking_handler, "admin_handler") as admin,
        patch.object(booking_handler, "confirm_booking", AsyncMock()) as confirm,
        patch.object(
            booking_handler,
            "save_booking_information",
            side_effect=[PromocodeAlreadyUsedError("used"), booking],
        ),
    ):
        admin.accept_booking_payment = AsyncMock()
        admin.warn_promocode_lost = AsyncMock()
        asyncio.run(
            booking_handler.send_approving_to_admin(MagicMock(), MagicMock(), photo="id")
        )

    redis.update_booking_field.assert_called_once()
    assert redis.update_booking_field.call_args.args[1:] == ("promocode_id", None)
    admin.accept_booking_payment.assert_awaited_once()
    admin.warn_promocode_lost.assert_awaited_once()
    confirm.assert_awaited_once()


def test_long_message_is_split_by_telegram_units():
    text = "😀" * 3000 + "текст"

    parts = split_telegram_message(text)

    assert "".join(parts) == text
    assert all(len(part.encode("utf-16-le")) // 2 <= 4096 for part in parts)


def test_review_notification_goes_to_admin_chat():
    bot = MagicMock()
    bot.send_message = AsyncMock()
    bot_class = MagicMock()
    bot_class.return_value.__aenter__ = AsyncMock(return_value=bot)
    bot_class.return_value.__aexit__ = AsyncMock(return_value=False)
    with (
        patch.object(server, "Bot", bot_class),
        patch.object(server, "ADMIN_CHAT_ID", -100),
        patch.object(server, "INFORM_CHAT_ID", -200),
    ):
        response = server.flask_app.test_client().post(
            "/api/notify/admin", json={"text": "Новый отзыв"}
        )

    assert response.status_code == 200
    bot.send_message.assert_awaited_once_with(chat_id=-100, text="Новый отзыв")
