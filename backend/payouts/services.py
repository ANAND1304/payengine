"""
PayoutService — The financial core of the system.

All money operations happen here. Key invariants:
  1. Balance reads that drive decisions MUST happen inside SELECT FOR UPDATE.
  2. All balance checks and ledger writes happen in a single atomic transaction.
  3. No Python arithmetic on amounts outside a transaction.
  4. Idempotency is enforced before any financial operation.
"""

import logging
from django.db import transaction, IntegrityError
from django.utils import timezone

from .models import (
    Merchant,
    BankAccount,
    LedgerEntry,
    Payout,
    IdempotencyKey,
    InvalidStateTransition,
)

logger = logging.getLogger(__name__)


class InsufficientFundsError(Exception):
    pass


class InvalidBankAccountError(Exception):
    pass


class IdempotencyConflictError(Exception):
    """Raised when a request with the same key is still in progress."""
    pass


class PayoutService:
    """
    Handles payout creation with:
      - Atomic balance check + fund hold (race-condition-safe)
      - Idempotency enforcement
      - Immutable ledger writes
    """

    @staticmethod
    def create_payout(
        merchant: Merchant,
        amount_paise: int,
        bank_account_id: int,
        idempotency_key: str,
    ) -> dict:
        """
        Create a new payout request, enforcing idempotency.

        Returns a dict suitable for API response serialization.
        Raises: InsufficientFundsError, InvalidBankAccountError,
                IdempotencyConflictError
        """
        # ---- Step 1: Idempotency check (outside main txn for performance) ----
        try:
            idem_record = IdempotencyKey.objects.get(
                merchant=merchant, key=idempotency_key
            )
            if idem_record.in_progress:
                logger.warning(
                    "Idempotency key %s still in progress for merchant %s",
                    idempotency_key,
                    merchant.id,
                )
                raise IdempotencyConflictError(
                    "A request with this idempotency key is still being processed."
                )
            # Request already completed — return stored response
            logger.info(
                "Idempotency hit for key %s, returning cached response",
                idempotency_key,
            )
            return idem_record.response_body

        except IdempotencyKey.DoesNotExist:
            pass

        # ---- Step 2: Create idempotency record (mark in_progress) ----
        try:
            idem_record = IdempotencyKey.objects.create(
                merchant=merchant,
                key=idempotency_key,
                in_progress=True,
            )
        except IntegrityError:
            # Race: another request just created the same key
            idem_record = IdempotencyKey.objects.get(
                merchant=merchant, key=idempotency_key
            )
            if idem_record.in_progress:
                raise IdempotencyConflictError(
                    "A request with this idempotency key is still being processed."
                )
            return idem_record.response_body

        # ---- Step 3: Execute financial operation atomically ----
        try:
            payout = PayoutService._create_payout_atomic(
                merchant, amount_paise, bank_account_id
            )
            response_body = _serialize_payout(payout)
            response_status = 201

        except (InsufficientFundsError, InvalidBankAccountError) as exc:
            # Store failure in idempotency record so repeated calls get same error
            response_body = {"error": str(exc)}
            response_status = 422
            raise
        except Exception as exc:
            # Unexpected error — don't store response; allow retry
            logger.exception("Unexpected error creating payout: %s", exc)
            idem_record.delete()
            raise
        finally:
            pass

        # ---- Step 4: Mark idempotency key as completed ----
        idem_record.in_progress = False
        idem_record.response_status = response_status
        idem_record.response_body = response_body
        idem_record.save(update_fields=["in_progress", "response_status", "response_body"])

        # ---- Step 5: Dispatch background worker ----
        from .tasks import process_payout  # avoid circular import at module level
        process_payout.apply_async(args=[str(payout.id)], countdown=2)

        return response_body

    @staticmethod
    @transaction.atomic
    def _create_payout_atomic(
        merchant: Merchant,
        amount_paise: int,
        bank_account_id: int,
    ) -> Payout:
        """
        THE CRITICAL SECTION.

        Uses SELECT FOR UPDATE on the merchant row to prevent concurrent
        balance reads from seeing stale data. This means:

            Thread A reads balance = 100, holds 60  ←─ only one wins
            Thread B reads balance = 100, holds 60  ←─ blocked until A commits
                                                       then sees balance = 40, fails

        No other pattern (optimistic locking, application-level checks) is
        safe here because two transactions can both read 100 before either writes.
        """
        # Lock the merchant row — all concurrent payout requests for this
        # merchant will serialize here.
        locked_merchant = Merchant.objects.select_for_update().get(pk=merchant.pk)

        # Balance computed inside the lock via DB aggregation
        balance = locked_merchant.get_balance()
        available = balance["available_paise"]

        logger.debug(
            "Balance check for merchant %s: available=%d, requested=%d",
            merchant.id,
            available,
            amount_paise,
        )

        if available < amount_paise:
            raise InsufficientFundsError(
                f"Insufficient funds. Available: {available} paise, "
                f"Requested: {amount_paise} paise."
            )

        # Validate bank account belongs to this merchant
        try:
            bank_account = BankAccount.objects.get(
                pk=bank_account_id,
                merchant=locked_merchant,
                is_active=True,
            )
        except BankAccount.DoesNotExist:
            raise InvalidBankAccountError(
                f"Bank account {bank_account_id} not found or inactive."
            )

        # Create payout record
        payout = Payout.objects.create(
            merchant=locked_merchant,
            bank_account=bank_account,
            amount_paise=amount_paise,
            status=Payout.PENDING,
        )

        # Write HOLD ledger entry — reduces available balance immediately
        LedgerEntry.objects.create(
            merchant=locked_merchant,
            payout=payout,
            entry_type=LedgerEntry.HOLD,
            amount_paise=amount_paise,
            description=f"Hold for payout {payout.id}",
        )

        logger.info(
            "Payout %s created for merchant %s, amount=%d paise",
            payout.id,
            merchant.id,
            amount_paise,
        )
        return payout

    @staticmethod
    @transaction.atomic
    def complete_payout(payout: Payout) -> None:
        """
        Mark payout as completed. Converts HOLD to permanent DEBIT.
        """
        # Re-fetch with lock to prevent concurrent state changes
        payout = Payout.objects.select_for_update().get(pk=payout.pk)
        payout.transition_to(Payout.COMPLETED)

        # Convert hold to permanent debit
        LedgerEntry.objects.create(
            merchant=payout.merchant,
            payout=payout,
            entry_type=LedgerEntry.DEBIT,
            amount_paise=payout.amount_paise,
            description=f"Debit for completed payout {payout.id}",
        )
        # Release the hold
        LedgerEntry.objects.create(
            merchant=payout.merchant,
            payout=payout,
            entry_type=LedgerEntry.HOLD_RELEASE,
            amount_paise=payout.amount_paise,
            description=f"Hold release for completed payout {payout.id}",
        )

        logger.info("Payout %s completed successfully.", payout.id)

    @staticmethod
    @transaction.atomic
    def fail_payout(payout: Payout, reason: str = "Processing failed") -> None:
        """
        Mark payout as failed and return funds to merchant.
        """
        payout = Payout.objects.select_for_update().get(pk=payout.pk)
        payout.transition_to(Payout.FAILED, reason=reason)

        # Release hold — funds returned to merchant's available balance
        LedgerEntry.objects.create(
            merchant=payout.merchant,
            payout=payout,
            entry_type=LedgerEntry.HOLD_RELEASE,
            amount_paise=payout.amount_paise,
            description=f"Hold release for failed payout {payout.id}: {reason}",
        )

        logger.info("Payout %s failed: %s", payout.id, reason)

    @staticmethod
    def credit_merchant(merchant: Merchant, amount_paise: int, description: str) -> LedgerEntry:
        """
        Add funds to a merchant's ledger (e.g., settlement from platform).
        """
        with transaction.atomic():
            entry = LedgerEntry.objects.create(
                merchant=merchant,
                entry_type=LedgerEntry.CREDIT,
                amount_paise=amount_paise,
                description=description,
            )
        logger.info(
            "Credited %d paise to merchant %s: %s",
            amount_paise,
            merchant.id,
            description,
        )
        return entry


def _serialize_payout(payout: Payout) -> dict:
    return {
        "id": str(payout.id),
        "merchant_id": payout.merchant_id,
        "bank_account_id": payout.bank_account_id,
        "amount_paise": payout.amount_paise,
        "status": payout.status,
        "attempt_count": payout.attempt_count,
        "created_at": payout.created_at.isoformat(),
        "updated_at": payout.updated_at.isoformat(),
    }
