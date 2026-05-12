"""
Test suite for the payout engine.

Critical tests:
  1. Concurrency — only one of two simultaneous 60p payouts from 100p balance succeeds
  2. Idempotency — same key always returns same response
  3. State machine — invalid transitions raise errors
  4. Ledger integrity — balance always correct via DB aggregation
"""

import uuid
import threading
from django.test import TestCase, TransactionTestCase

from payouts.models import (
    Merchant, BankAccount, LedgerEntry, Payout,
    IdempotencyKey, InvalidStateTransition,
)
from payouts.services import (
    PayoutService, InsufficientFundsError, InvalidBankAccountError,
)


# ── Helpers ───────────────────────────────────────────────────────────────────

def make_merchant(email=None):
    email = email or f"m_{uuid.uuid4().hex[:8]}@test.com"
    return Merchant.objects.create(name="Test Merchant", email=email)


def make_bank(merchant):
    return BankAccount.objects.create(
        merchant=merchant,
        account_number="9876543210",
        ifsc_code="ICIC0001234",
        account_holder_name="Test",
        is_active=True,
    )


# ── 1. Ledger Balance Integrity ───────────────────────────────────────────────

class LedgerBalanceTest(TestCase):
    def setUp(self):
        self.m = make_merchant()
        self.b = make_bank(self.m)

    def test_initial_balance_zero(self):
        bal = self.m.get_balance()
        self.assertEqual(bal["available_paise"], 0)
        self.assertEqual(bal["held_paise"], 0)
        self.assertEqual(bal["total_paise"], 0)

    def test_credit_increases_available(self):
        PayoutService.credit_merchant(self.m, 10000, "test")
        bal = self.m.get_balance()
        self.assertEqual(bal["available_paise"], 10000)
        self.assertEqual(bal["total_paise"], 10000)

    def test_multiple_credits_sum(self):
        PayoutService.credit_merchant(self.m, 5000, "a")
        PayoutService.credit_merchant(self.m, 3000, "b")
        PayoutService.credit_merchant(self.m, 2000, "c")
        self.assertEqual(self.m.get_balance()["available_paise"], 10000)

    def test_hold_reduces_available_not_total(self):
        PayoutService.credit_merchant(self.m, 10000, "credit")
        PayoutService.create_payout(self.m, 4000, self.b.id, str(uuid.uuid4()))
        bal = self.m.get_balance()
        self.assertEqual(bal["available_paise"], 6000)
        self.assertEqual(bal["held_paise"], 4000)
        self.assertEqual(bal["total_paise"], 10000)

    def test_completed_payout_reduces_total(self):
        PayoutService.credit_merchant(self.m, 10000, "credit")
        r = PayoutService.create_payout(self.m, 4000, self.b.id, str(uuid.uuid4()))
        p = Payout.objects.get(pk=r["id"])
        p.transition_to(Payout.PROCESSING)
        PayoutService.complete_payout(p)
        bal = self.m.get_balance()
        self.assertEqual(bal["available_paise"], 6000)
        self.assertEqual(bal["held_paise"], 0)
        self.assertEqual(bal["total_paise"], 6000)

    def test_failed_payout_returns_funds(self):
        PayoutService.credit_merchant(self.m, 10000, "credit")
        r = PayoutService.create_payout(self.m, 4000, self.b.id, str(uuid.uuid4()))
        p = Payout.objects.get(pk=r["id"])
        p.transition_to(Payout.PROCESSING)
        PayoutService.fail_payout(p, "gateway error")
        bal = self.m.get_balance()
        self.assertEqual(bal["available_paise"], 10000)
        self.assertEqual(bal["held_paise"], 0)

    def test_ledger_immutable_update(self):
        from django.core.exceptions import ValidationError
        e = LedgerEntry.objects.create(
            merchant=self.m, entry_type=LedgerEntry.CREDIT,
            amount_paise=500, description="test",
        )
        with self.assertRaises(ValidationError):
            e.amount_paise = 9999
            e.save()

    def test_ledger_immutable_delete(self):
        from django.core.exceptions import ValidationError
        e = LedgerEntry.objects.create(
            merchant=self.m, entry_type=LedgerEntry.CREDIT,
            amount_paise=500, description="test",
        )
        with self.assertRaises(ValidationError):
            e.delete()

    def test_zero_amount_rejected(self):
        from django.core.exceptions import ValidationError
        with self.assertRaises(ValidationError):
            LedgerEntry.objects.create(
                merchant=self.m, entry_type=LedgerEntry.CREDIT,
                amount_paise=0, description="invalid",
            )


# ── 2. Payout Creation & Validation ──────────────────────────────────────────

class PayoutValidationTest(TestCase):
    def setUp(self):
        self.m = make_merchant()
        self.b = make_bank(self.m)
        PayoutService.credit_merchant(self.m, 10_000, "setup")  # 100 INR

    def test_successful_payout(self):
        r = PayoutService.create_payout(self.m, 5000, self.b.id, str(uuid.uuid4()))
        self.assertEqual(r["status"], Payout.PENDING)
        self.assertEqual(r["amount_paise"], 5000)

    def test_insufficient_funds(self):
        with self.assertRaises(InsufficientFundsError):
            PayoutService.create_payout(self.m, 999_999, self.b.id, str(uuid.uuid4()))

    def test_invalid_bank_account(self):
        with self.assertRaises(InvalidBankAccountError):
            PayoutService.create_payout(self.m, 100, 99999, str(uuid.uuid4()))

    def test_inactive_bank_account(self):
        inactive = BankAccount.objects.create(
            merchant=self.m, account_number="1111",
            ifsc_code="SBIN0000001", account_holder_name="T", is_active=False,
        )
        with self.assertRaises(InvalidBankAccountError):
            PayoutService.create_payout(self.m, 100, inactive.id, str(uuid.uuid4()))

    def test_other_merchant_bank_rejected(self):
        other = make_merchant()
        other_bank = make_bank(other)
        with self.assertRaises(InvalidBankAccountError):
            PayoutService.create_payout(self.m, 100, other_bank.id, str(uuid.uuid4()))

    def test_exact_balance_succeeds(self):
        bal = self.m.get_balance()["available_paise"]
        r = PayoutService.create_payout(self.m, bal, self.b.id, str(uuid.uuid4()))
        self.assertEqual(r["status"], Payout.PENDING)
        self.assertEqual(self.m.get_balance()["available_paise"], 0)


# ── 3. Idempotency ───────────────────────────────────────────────────────────

class IdempotencyTest(TestCase):
    """
    CRITICAL: Same idempotency key must always return same response
    without creating a second payout or charging twice.
    """

    def setUp(self):
        self.m = make_merchant()
        self.b = make_bank(self.m)
        PayoutService.credit_merchant(self.m, 10_000, "setup")

    def test_same_key_returns_same_response(self):
        key = str(uuid.uuid4())
        r1 = PayoutService.create_payout(self.m, 5000, self.b.id, key)
        r2 = PayoutService.create_payout(self.m, 5000, self.b.id, key)
        self.assertEqual(r1["id"], r2["id"])
        self.assertEqual(r1["amount_paise"], r2["amount_paise"])

    def test_idempotent_retry_no_double_charge(self):
        """
        Second call with same key must NOT create a second payout.
        """
        key = str(uuid.uuid4())
        PayoutService.create_payout(self.m, 5000, self.b.id, key)
        PayoutService.create_payout(self.m, 5000, self.b.id, key)  # retry

        # Only ONE payout record
        self.assertEqual(Payout.objects.filter(merchant=self.m).count(), 1)
        # Only ONE hold (5000), not two
        bal = self.m.get_balance()
        self.assertEqual(bal["held_paise"], 5000)
        self.assertEqual(bal["available_paise"], 5000)

    def test_different_keys_create_separate_payouts(self):
        r1 = PayoutService.create_payout(self.m, 3000, self.b.id, str(uuid.uuid4()))
        r2 = PayoutService.create_payout(self.m, 2000, self.b.id, str(uuid.uuid4()))
        self.assertNotEqual(r1["id"], r2["id"])
        self.assertEqual(Payout.objects.filter(merchant=self.m).count(), 2)

    def test_idempotency_record_stored(self):
        key = str(uuid.uuid4())
        r = PayoutService.create_payout(self.m, 1000, self.b.id, key)
        idem = IdempotencyKey.objects.get(merchant=self.m, key=key)
        self.assertFalse(idem.in_progress)
        self.assertEqual(idem.response_status, 201)
        self.assertEqual(idem.response_body["id"], r["id"])


# ── 4. State Machine ──────────────────────────────────────────────────────────

class StateMachineTest(TestCase):
    def setUp(self):
        self.m = make_merchant()
        self.b = make_bank(self.m)
        PayoutService.credit_merchant(self.m, 10_000, "setup")

    def _make_payout(self):
        r = PayoutService.create_payout(self.m, 1000, self.b.id, str(uuid.uuid4()))
        return Payout.objects.get(pk=r["id"])

    def test_pending_to_processing(self):
        p = self._make_payout()
        p.transition_to(Payout.PROCESSING)
        self.assertEqual(p.status, Payout.PROCESSING)
        self.assertIsNotNone(p.processing_started_at)
        self.assertEqual(p.attempt_count, 1)

    def test_processing_to_completed(self):
        p = self._make_payout()
        p.transition_to(Payout.PROCESSING)
        PayoutService.complete_payout(p)
        p.refresh_from_db()
        self.assertEqual(p.status, Payout.COMPLETED)

    def test_processing_to_failed(self):
        p = self._make_payout()
        p.transition_to(Payout.PROCESSING)
        PayoutService.fail_payout(p, "error")
        p.refresh_from_db()
        self.assertEqual(p.status, Payout.FAILED)

    def test_completed_to_failed_raises(self):
        p = self._make_payout()
        p.transition_to(Payout.PROCESSING)
        PayoutService.complete_payout(p)
        p.refresh_from_db()
        with self.assertRaises(InvalidStateTransition):
            p.transition_to(Payout.FAILED)

    def test_failed_to_completed_raises(self):
        p = self._make_payout()
        p.transition_to(Payout.PROCESSING)
        PayoutService.fail_payout(p, "err")
        p.refresh_from_db()
        with self.assertRaises(InvalidStateTransition):
            p.transition_to(Payout.COMPLETED)

    def test_pending_to_completed_directly_raises(self):
        p = self._make_payout()
        with self.assertRaises(InvalidStateTransition):
            p.transition_to(Payout.COMPLETED)

    def test_completed_is_terminal(self):
        p = self._make_payout()
        p.transition_to(Payout.PROCESSING)
        PayoutService.complete_payout(p)
        p.refresh_from_db()
        for bad in [Payout.PENDING, Payout.PROCESSING, Payout.FAILED, Payout.COMPLETED]:
            with self.assertRaises(InvalidStateTransition):
                p.transition_to(bad)

    def test_failed_is_terminal(self):
        p = self._make_payout()
        p.transition_to(Payout.PROCESSING)
        PayoutService.fail_payout(p, "err")
        p.refresh_from_db()
        for bad in [Payout.PENDING, Payout.PROCESSING, Payout.COMPLETED, Payout.FAILED]:
            with self.assertRaises(InvalidStateTransition):
                p.transition_to(bad)


# ── 5. Concurrency ────────────────────────────────────────────────────────────

class ConcurrencyTest(TransactionTestCase):
    """
    CRITICAL: Race condition test.

    Two threads request 60p each against a 100p balance.
    Only ONE must succeed. SELECT FOR UPDATE serializes the reads.

    Uses TransactionTestCase (not TestCase) because SELECT FOR UPDATE
    requires real transaction commits — TestCase wraps in one outer
    transaction that defeats the lock.
    """

    def setUp(self):
        self.m = make_merchant(email="concurrent@test.com")
        self.b = make_bank(self.m)
        PayoutService.credit_merchant(self.m, 100, "100 paise")

    def test_concurrent_60p_requests_only_one_succeeds(self):
        """
        Balance = 100p. Two threads each request 60p simultaneously.
        Expected: exactly 1 success, 1 InsufficientFundsError.
        """
        results, errors = [], []

        def attempt():
            key = str(uuid.uuid4())
            try:
                r = PayoutService.create_payout(self.m, 60, self.b.id, key)
                results.append(r)
            except InsufficientFundsError as e:
                errors.append(str(e))
            except Exception as e:
                errors.append(f"UNEXPECTED: {e}")

        t1 = threading.Thread(target=attempt)
        t2 = threading.Thread(target=attempt)
        t1.start(); t2.start()
        t1.join();  t2.join()

        # Exactly one success
        self.assertEqual(len(results), 1,
            f"Expected 1 success, got {len(results)}. Errors: {errors}")
        self.assertEqual(len(errors), 1,
            f"Expected 1 error, got {len(errors)}. Results: {results}")

        # Balance integrity
        bal = self.m.get_balance()
        self.assertEqual(bal["held_paise"],      60)
        self.assertEqual(bal["available_paise"], 40)

        # Only one payout record
        self.assertEqual(Payout.objects.filter(merchant=self.m).count(), 1)

    def test_concurrent_full_balance_only_one_succeeds(self):
        """
        Both threads request full 100p balance simultaneously.
        Only one can win.
        """
        results, errors = [], []

        def attempt():
            key = str(uuid.uuid4())
            try:
                results.append(PayoutService.create_payout(self.m, 100, self.b.id, key))
            except InsufficientFundsError as e:
                errors.append(str(e))

        t1 = threading.Thread(target=attempt)
        t2 = threading.Thread(target=attempt)
        t1.start(); t2.start()
        t1.join();  t2.join()

        self.assertEqual(len(results), 1)
        self.assertEqual(len(errors),  1)
        self.assertEqual(self.m.get_balance()["available_paise"], 0)

    def test_sequential_payouts_both_succeed(self):
        """Non-concurrent: two 40p payouts from 100p balance both succeed."""
        k1, k2 = str(uuid.uuid4()), str(uuid.uuid4())
        PayoutService.create_payout(self.m, 40, self.b.id, k1)
        PayoutService.create_payout(self.m, 40, self.b.id, k2)
        self.assertEqual(Payout.objects.filter(merchant=self.m).count(), 2)
        self.assertEqual(self.m.get_balance()["held_paise"], 80)
        self.assertEqual(self.m.get_balance()["available_paise"], 20)
