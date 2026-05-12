"""
Database models for the payout engine.

Design principles:
  - Amounts always stored in paise (integer) — no floats anywhere.
  - Balance is NEVER stored directly; computed via DB aggregation.
  - LedgerEntry is append-only (no updates/deletes).
  - Payout state transitions enforced at model level.
"""

import uuid
import logging
from django.db import models
from django.db.models import Sum, Q
from django.core.exceptions import ValidationError
from django.utils import timezone

logger = logging.getLogger(__name__)


class Merchant(models.Model):
    """
    Represents a merchant in the system.
    Balance is always derived from ledger entries — never stored here.
    """

    name = models.CharField(max_length=255)
    email = models.EmailField(unique=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "merchants"
        indexes = [models.Index(fields=["email"])]

    def __str__(self):
        return f"Merchant({self.id}, {self.name})"

    def get_balance(self) -> dict:
        """
        Compute balance from ledger using a single DB aggregation query.

        Returns:
            {
                "available_paise": int,   # funds free to payout
                "held_paise": int,        # funds locked in pending/processing
                "total_paise": int,       # credits − debits
            }

        IMPORTANT: This must NEVER be called outside a SELECT FOR UPDATE
        transaction when used to make financial decisions. See PayoutService.
        """
        agg = LedgerEntry.objects.filter(merchant=self).aggregate(
            total_credits=Sum("amount_paise", filter=Q(entry_type=LedgerEntry.CREDIT)),
            total_debits=Sum("amount_paise", filter=Q(entry_type=LedgerEntry.DEBIT)),
            held=Sum(
                "amount_paise",
                filter=Q(entry_type=LedgerEntry.HOLD),
            ),
            released=Sum(
                "amount_paise",
                filter=Q(entry_type=LedgerEntry.HOLD_RELEASE),
            ),
        )

        credits = agg["total_credits"] or 0
        debits = agg["total_debits"] or 0
        held = agg["held"] or 0
        released = agg["released"] or 0

        total = credits - debits
        net_held = held - released
        available = total - net_held

        return {
            "available_paise": available,
            "held_paise": net_held,
            "total_paise": total,
        }


class BankAccount(models.Model):
    """Merchant's registered bank account for receiving payouts."""

    merchant = models.ForeignKey(
        Merchant, on_delete=models.CASCADE, related_name="bank_accounts"
    )
    account_number = models.CharField(max_length=20)
    ifsc_code = models.CharField(max_length=11)
    account_holder_name = models.CharField(max_length=255)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "bank_accounts"
        indexes = [models.Index(fields=["merchant", "is_active"])]

    def __str__(self):
        return f"BankAccount({self.id}, {self.account_number[-4:]})"


class LedgerEntry(models.Model):
    """
    Immutable financial ledger.

    Every money movement is recorded here. The balance is always:
        SUM(credits) - SUM(debits) = true balance

    Entry types:
        CREDIT       — funds added to merchant (e.g., settlement received)
        DEBIT        — funds permanently removed (e.g., payout settled)
        HOLD         — funds reserved for pending payout (reduces available)
        HOLD_RELEASE — reversal of a hold (on failure or cancel)

    RULES:
        - Never delete or update entries.
        - Always created inside atomic transactions.
        - Reference payout via nullable FK for traceability.
    """

    CREDIT = "credit"
    DEBIT = "debit"
    HOLD = "hold"
    HOLD_RELEASE = "hold_release"

    ENTRY_TYPE_CHOICES = [
        (CREDIT, "Credit"),
        (DEBIT, "Debit"),
        (HOLD, "Hold"),
        (HOLD_RELEASE, "Hold Release"),
    ]

    merchant = models.ForeignKey(
        Merchant, on_delete=models.PROTECT, related_name="ledger_entries"
    )
    payout = models.ForeignKey(
        "Payout",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="ledger_entries",
    )
    entry_type = models.CharField(max_length=20, choices=ENTRY_TYPE_CHOICES)
    amount_paise = models.BigIntegerField()  # always positive
    description = models.CharField(max_length=500)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "ledger_entries"
        indexes = [
            models.Index(fields=["merchant", "entry_type"]),
            models.Index(fields=["merchant", "created_at"]),
            models.Index(fields=["payout"]),
        ]

    def save(self, *args, **kwargs):
        if self.amount_paise <= 0:
            raise ValidationError("LedgerEntry amount_paise must be positive.")
        if self.pk:
            raise ValidationError("LedgerEntry is immutable — updates are forbidden.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("LedgerEntry is immutable — deletes are forbidden.")

    def __str__(self):
        return f"LedgerEntry({self.id}, {self.entry_type}, {self.amount_paise}p)"


class Payout(models.Model):
    """
    A payout request from merchant to their bank account.

    State machine:
        pending → processing → completed
        pending → processing → failed
        pending → failed  (if pre-processing validation fails)

    Any other transition raises InvalidStateTransition.
    """

    # ---- States ----
    PENDING = "pending"
    PROCESSING = "processing"
    COMPLETED = "completed"
    FAILED = "failed"

    STATUS_CHOICES = [
        (PENDING, "Pending"),
        (PROCESSING, "Processing"),
        (COMPLETED, "Completed"),
        (FAILED, "Failed"),
    ]

    # Valid state machine transitions
    VALID_TRANSITIONS = {
        PENDING: [PROCESSING, FAILED],
        PROCESSING: [COMPLETED, FAILED],
        COMPLETED: [],  # terminal
        FAILED: [],  # terminal
    }

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    merchant = models.ForeignKey(
        Merchant, on_delete=models.PROTECT, related_name="payouts"
    )
    bank_account = models.ForeignKey(
        BankAccount, on_delete=models.PROTECT, related_name="payouts"
    )
    amount_paise = models.BigIntegerField()
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=PENDING)
    failure_reason = models.TextField(blank=True, default="")
    attempt_count = models.IntegerField(default=0)

    # Timestamps
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    processing_started_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "payouts"
        indexes = [
            models.Index(fields=["merchant", "status"]),
            models.Index(fields=["status", "processing_started_at"]),
            models.Index(fields=["created_at"]),
        ]

    def transition_to(self, new_status: str, reason: str = "") -> None:
        """
        Enforce state machine transitions at the model level.
        Raises InvalidStateTransition for illegal moves.
        """
        allowed = self.VALID_TRANSITIONS.get(self.status, [])
        if new_status not in allowed:
            raise InvalidStateTransition(
                f"Cannot transition payout {self.id} "
                f"from '{self.status}' to '{new_status}'. "
                f"Allowed: {allowed}"
            )
        logger.info(
            "Payout %s transition: %s → %s", self.id, self.status, new_status
        )
        self.status = new_status
        if new_status == self.PROCESSING:
            self.processing_started_at = timezone.now()
            self.attempt_count += 1
        if reason:
            self.failure_reason = reason
        self.save(update_fields=["status", "failure_reason", "processing_started_at", "attempt_count", "updated_at"])

    def __str__(self):
        return f"Payout({self.id}, {self.status}, {self.amount_paise}p)"


class IdempotencyKey(models.Model):
    """
    Stores idempotency keys per merchant to guarantee at-most-once semantics.

    Workflow:
        1. On request arrival, look up (merchant, key).
        2. If found and completed → return stored response.
        3. If found and in_progress → return 409 (still processing).
        4. If not found → create record (in_progress=True), process, store result.
    """

    merchant = models.ForeignKey(
        Merchant, on_delete=models.CASCADE, related_name="idempotency_keys"
    )
    key = models.CharField(max_length=255)
    in_progress = models.BooleanField(default=True)
    response_status = models.IntegerField(null=True, blank=True)
    response_body = models.JSONField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "idempotency_keys"
        unique_together = [("merchant", "key")]
        indexes = [models.Index(fields=["merchant", "key"])]

    def __str__(self):
        return f"IdempotencyKey({self.merchant_id}, {self.key[:8]}...)"


class InvalidStateTransition(Exception):
    """Raised when an illegal payout state transition is attempted."""
    pass
