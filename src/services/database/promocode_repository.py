import sys
import os
import json
from datetime import date, datetime, timedelta
from typing import Optional
from dateutil.relativedelta import relativedelta

sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
from src.services.database.base import BaseRepository
from src.services.database.user_repository import normalize_contact
from src.services.logger_service import LoggerService
from src.services.review_window import minsk_today
from db.models.promocode import PromocodeBase
from db.models.user import UserBase
from src.models.enum.tariff import Tariff
from src.models.enum.promocode_type import PromocodeType
from src.config.config import PERIOD_IN_MONTHS
from singleton_decorator import singleton
from sqlalchemy import select


PERSONAL_PROMO_MESSAGE = (
    "Этот промокод именной: он действует только для контакта, "
    "с которого оставлен отзыв"
)
ASSIGNED_PROMO_MESSAGE = (
    "Этот промокод именной: он действует только для контакта, которому выдан"
)
PROMO_USED_MESSAGE = "Промокод уже использован или больше не действует"
PROMO_CHECK_FAILED_MESSAGE = "Не удалось проверить промокод"


@singleton
class PromocodeRepository(BaseRepository):
    """Service for promocode-related database operations."""

    def add_promocode(
        self,
        name: str,
        date_from: date,
        date_to: date,
        discount_percentage: float,
        applicable_tariffs: Optional[list[int]] = None,
        promocode_type: int = 1,
    ) -> PromocodeBase:
        """Add a new promocode to the database."""
        with self.Session() as session:
            try:
                # Check if there's already an active promocode with the same name
                name_lower = name.lower()
                existing_active = session.scalar(
                    select(PromocodeBase).where(
                        PromocodeBase.name == name_lower,
                        PromocodeBase.is_active == True
                    )
                )
                
                if existing_active:
                    raise ValueError(
                        f"Активный промокод с именем '{name}' уже существует. "
                        f"Сначала деактивируйте существующий промокод или используйте другое имя."
                    )

                # Convert tariff list to JSON string if provided
                tariffs_json = None
                if applicable_tariffs is not None:
                    tariffs_json = json.dumps(applicable_tariffs)

                new_promocode = PromocodeBase(
                    name=name_lower,  # Always store in lowercase
                    promocode_type=promocode_type,
                    date_from=date_from,
                    date_to=date_to,
                    discount_percentage=discount_percentage,
                    applicable_tariffs=tariffs_json,
                    is_active=True,
                )
                session.add(new_promocode)
                session.commit()
                session.refresh(new_promocode)
                # Detach from session to avoid lazy load errors
                session.expunge(new_promocode)
                print(f"Promocode added: {new_promocode}")
                return new_promocode
            except ValueError:
                # Re-raise ValueError as-is (it's our validation error)
                raise
            except Exception as e:
                print(f"Error adding promocode: {e}")
                session.rollback()
                LoggerService.error(__name__, "add_promocode", e)
                raise

    def get_promocode_by_name(self, name: str) -> Optional[PromocodeBase]:
        """Get active promocode by name (all names stored in lowercase)."""
        try:
            with self.Session() as session:
                # Search only among active promocodes
                promocode = session.scalar(
                    select(PromocodeBase).where(
                        PromocodeBase.name == name.lower(),
                        PromocodeBase.is_active == True
                    )
                )
                if promocode:
                    # Detach from session to avoid lazy load errors
                    session.expunge(promocode)
                return promocode
        except Exception as e:
            print(f"Error in get_promocode_by_name: {e}")
            LoggerService.error(__name__, "get_promocode_by_name", e)
            return None

    def get_promocode_by_id(self, promocode_id: int) -> Optional[PromocodeBase]:
        """Get promocode by ID."""
        try:
            with self.Session() as session:
                promocode = session.scalar(
                    select(PromocodeBase).where(PromocodeBase.id == promocode_id)
                )
                if promocode:
                    # Detach from session to avoid lazy load errors
                    session.expunge(promocode)
                return promocode
        except Exception as e:
            print(f"Error in get_promocode_by_id: {e}")
            LoggerService.error(__name__, "get_promocode_by_id", e)
            return None

    @staticmethod
    def _personal_refusal(
        session, promo: PromocodeBase, contact: Optional[str]
    ) -> Optional[str]:
        """Return why the contact may not use the code, or None when it may.

        A public code suits everyone. A personal one suits only the guest who left
        the review (user_id) or the contact the admin assigned (assigned_contact).
        """
        guest = normalize_contact(contact)
        if promo.user_id is not None:
            owner = session.scalar(select(UserBase).where(UserBase.id == promo.user_id))
            if owner is None or normalize_contact(owner.contact) != guest:
                return PERSONAL_PROMO_MESSAGE
        if (
            promo.assigned_contact is not None
            and normalize_contact(promo.assigned_contact) != guest
        ):
            return ASSIGNED_PROMO_MESSAGE
        return None

    def get_promocode_rejection(
        self, promocode_id: int, contact: str
    ) -> Optional[str]:
        """Re-check an applied code once the guest's contact is known.

        The guest enters the promo code before the contact, so the owner of a
        personal code can only be checked here. Returns the reason for refusal,
        or None when the code can still be used.
        """
        try:
            with self.Session() as session:
                promo = session.get(PromocodeBase, promocode_id)
                if promo is None or not promo.is_active:
                    return PROMO_USED_MESSAGE
                return self._personal_refusal(session, promo, contact)
        except Exception as e:
            LoggerService.error(__name__, "get_promocode_rejection", e)
            return PROMO_CHECK_FAILED_MESSAGE

    def validate_promocode(
        self,
        name: str,
        booking_date: date,
        tariff: Tariff,
        contact: Optional[str] = None,
    ) -> tuple[bool, str, Optional[PromocodeBase]]:
        """
        Validates promocode against booking parameters.
        Returns: (is_valid, error_message, promocode_object)
        """
        try:
            with self.Session() as session:
                # All names are stored in lowercase
                promo = session.scalar(
                    select(PromocodeBase).where(
                        PromocodeBase.name == name.lower(),
                        PromocodeBase.is_active,
                    )
                )

                if not promo:
                    return (False, "❌ Промокод не найден", None)

                # Without a contact the owner is checked later, by
                # get_promocode_rejection.
                if contact is not None:
                    refusal = self._personal_refusal(session, promo, contact)
                    if refusal:
                        return (False, refusal, None)

                today = minsk_today()

                # Type 1: BOOKING_DATES - booking must be within promo dates
                if promo.promocode_type == PromocodeType.BOOKING_DATES.value:
                    if not (promo.date_from <= booking_date <= promo.date_to):
                        return (False, "❌ Промокод недействителен в выбранную дату бронирования", None)

                # Type 2: USAGE_PERIOD - booking can be any time, but promo must be used within period
                elif promo.promocode_type == PromocodeType.USAGE_PERIOD.value:
                    # Check if TODAY is within the promocode usage period
                    if not (promo.date_from <= today <= promo.date_to):
                        return (False, "❌ Промокод недействителен в данный период", None)

                    # Check if booking date is within allowed future period (PERIOD_IN_MONTHS)
                    max_booking_date = today + relativedelta(months=PERIOD_IN_MONTHS)
                    if booking_date > max_booking_date:
                        return (
                            False,
                            f"❌ Бронирование возможно только на {PERIOD_IN_MONTHS} месяцев вперед",
                            None
                        )

                # Tariff validation - null/empty list means ALL tariffs
                if promo.applicable_tariffs:
                    applicable = json.loads(promo.applicable_tariffs)
                    if tariff.value not in applicable:
                        return (
                            False,
                            "❌ Промокод не применим к выбранному тарифу",
                            None,
                        )

                # Detach from session before returning to avoid lazy load errors
                session.expunge(promo)
                return (True, "✅ Промокод применен!", promo)

        except Exception as e:
            print(f"Error in validate_promocode: {e}")
            LoggerService.error(__name__, "validate_promocode", e)
            return (False, "❌ Ошибка при проверке промокода", None)

    def list_active_promocodes(self) -> list[PromocodeBase]:
        """Get all active promocodes."""
        try:
            with self.Session() as session:
                promocodes = session.scalars(
                    select(PromocodeBase).where(PromocodeBase.is_active)
                ).all()
                # Detach all objects from session to avoid lazy load errors
                for promo in promocodes:
                    session.expunge(promo)
                return list(promocodes)
        except Exception as e:
            print(f"Error in list_active_promocodes: {e}")
            LoggerService.error(__name__, "list_active_promocodes", e)
            return []

    def deactivate_promocode(self, promocode_id: int) -> bool:
        """Deactivate a promocode (soft delete)."""
        try:
            with self.Session() as session:
                promocode = session.scalar(
                    select(PromocodeBase).where(PromocodeBase.id == promocode_id)
                )
                if not promocode:
                    return False

                promocode.is_active = False
                session.commit()
                print(f"Promocode deactivated: {promocode}")
                return True
        except Exception as e:
            print(f"Error in deactivate_promocode: {e}")
            LoggerService.error(__name__, "deactivate_promocode", e)
            return False

    def deactivate_expired_promocodes(self) -> int:
        """
        Deactivate all promocodes where date_to has passed.
        Returns: count of deactivated promocodes
        """
        try:
            with self.Session() as session:
                today = date.today()
                expired_promocodes = session.scalars(
                    select(PromocodeBase).where(
                        PromocodeBase.is_active,
                        PromocodeBase.date_to < today
                    )
                ).all()

                count = 0
                for promo in expired_promocodes:
                    promo.is_active = False
                    count += 1
                    print(f"Expired promocode deactivated: {promo.name} (expired on {promo.date_to})")

                session.commit()
                return count
        except Exception as e:
            print(f"Error in deactivate_expired_promocodes: {e}")
            LoggerService.error(__name__, "deactivate_expired_promocodes", e)
            return 0
