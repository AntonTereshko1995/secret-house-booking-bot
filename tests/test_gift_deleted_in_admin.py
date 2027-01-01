"""An unpaid certificate can be deleted on the site while its Telegram buttons stay."""
import asyncio
import os
import sys
from unittest.mock import AsyncMock, MagicMock, patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from src.services.calendar_service import CalendarService
from src.services.gpt_service import GptService

# The handlers create these clients on import, and they need real credentials.
with (
    patch.object(CalendarService.__wrapped__, "__init__", lambda self: None),
    patch.object(GptService.__wrapped__, "__init__", lambda self: None),
):
    from src.handlers import admin_handler


def _update():
    update = MagicMock()
    message = update.callback_query.message
    message.caption = "Новый подарочный сертификат"
    message.edit_caption = AsyncMock()
    message.reply_text = AsyncMock()
    return update, message


def test_approve_reports_missing_gift_and_does_not_message_buyer():
    update, message = _update()
    context = MagicMock()
    context.bot.send_message = AsyncMock()
    with patch.object(admin_handler, "database_service") as database:
        database.update_gift.return_value = None
        asyncio.run(admin_handler.approve_gift(update, context, "42", "7"))

    context.bot.send_message.assert_not_awaited()
    message.edit_caption.assert_not_awaited()
    assert "не найден" in message.reply_text.await_args.args[0]


def test_cancel_still_notifies_buyer_when_gift_is_gone():
    update, message = _update()
    context = MagicMock()
    context.bot.send_message = AsyncMock()
    with patch.object(admin_handler, "database_service") as database:
        database.get_gift_by_id.return_value = None
        asyncio.run(admin_handler.cancel_gift(update, context, "42", "7"))

    context.bot.send_message.assert_awaited_once()
    assert message.edit_caption.await_args.args[0].startswith("Отмена ❌")
