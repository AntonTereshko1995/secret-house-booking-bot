"""The guest's answers must survive a failed submission."""
import asyncio
import os
import sys
from unittest.mock import AsyncMock, MagicMock, patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from telegram.ext import ConversationHandler

from src.handlers import feedback_handler
from src.services.review_api_service import ReviewRejectedError


def _submit(**submit_result):
    update = MagicMock()
    update.effective_message.reply_text = AsyncMock()
    with (
        patch.object(
            feedback_handler, "submit_review_to_api", AsyncMock(**submit_result)
        ),
        patch.object(feedback_handler, "redis_service") as redis,
        patch.object(feedback_handler, "LoggerService"),
    ):
        state = asyncio.run(feedback_handler.submit_and_reply(update))
    return state, redis, update.effective_message.reply_text.call_args


def test_failure_keeps_answers_and_offers_retry():
    state, redis, call = _submit(return_value=None)

    redis.clear_feedback.assert_not_called()
    button = call.kwargs["reply_markup"].inline_keyboard[0][0]
    assert button.callback_data == feedback_handler.RETRY_CALLBACK
    assert state == ConversationHandler.END


def test_success_shows_code_and_clears_answers():
    _state, redis, call = _submit(
        return_value={"rewardPromoCode": "REV1A2B3C4D", "validUntil": "2027-04-01"}
    )

    redis.clear_feedback.assert_called_once()
    assert "REV1A2B3C4D" in call.args[0]
    assert "01.04.2027" in call.args[0]


def test_final_refusal_clears_answers():
    _state, redis, call = _submit(side_effect=ReviewRejectedError("Отзыв уже оставлен"))

    redis.clear_feedback.assert_called_once()
    assert "Отзыв уже оставлен" in call.args[0]
