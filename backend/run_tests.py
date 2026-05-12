#!/usr/bin/env python3
"""
Standalone test runner for the payout engine.
Runs all critical tests: ledger, validation, idempotency, state machine.
"""
import os, sys, uuid

os.environ['DJANGO_SETTINGS_MODULE'] = 'payout_engine.settings'
sys.path.insert(0, '/home/claude/payout_engine/backend')

import django
django.setup()

from django.test.runner import DiscoverRunner
from django.core.exceptions import ValidationError
from payouts.models import (
    Merchant, BankAccount, LedgerEntry, Payout,
    IdempotencyKey, InvalidStateTransition,
)
from payouts.services import (
    PayoutService, InsufficientFundsError, InvalidBankAccountError,
)

runner = DiscoverRunner(verbosity=0)
old_config = runner.setup_databases()

# Patch Celery task dispatch so tests don't need Redis running
from unittest.mock import patch, MagicMock
_mock_apply = patch('payouts.tasks.process_payout.apply_async', return_value=MagicMock())
_mock_apply.start()

# ── Helpers ──────────────────────────────────────────────────────────────────

def mk():
    m = Merchant.objects.create(name='T', email=f'{uuid.uuid4().hex[:8]}@t.com')
    b = BankAccount.objects.create(
        merchant=m, account_number='9876543210',
        ifsc_code='ICIC0001234', account_holder_name='Test', is_active=True,
    )
    return m, b

def mkp():
    m, b = mk()
    PayoutService.credit_merchant(m, 10_000, 'setup')
    r = PayoutService.create_payout(m, 1000, b.id, str(uuid.uuid4()))
    return Payout.objects.get(pk=r['id']), m, b

results = []

def run(name, fn):
    try:
        fn()
        results.append((name, True, ''))
        sys.stdout.write(f'  ✓  {name}\n')
    except Exception as e:
        results.append((name, False, str(e)))
        sys.stdout.write(f'  ✗  {name}\n     └─ {e}\n')
    sys.stdout.flush()


# ════════════════════════════════════════════════════════════════════════════
# 1. LEDGER BALANCE INTEGRITY
# ════════════════════════════════════════════════════════════════════════════
print('\n[1. Ledger Balance Integrity]')

def test_initial_zero():
    m, b = mk()
    bal = m.get_balance()
    assert bal['available_paise'] == 0
    assert bal['held_paise'] == 0
    assert bal['total_paise'] == 0
run('initial balance is zero', test_initial_zero)

def test_credit():
    m, b = mk()
    PayoutService.credit_merchant(m, 10_000, 'x')
    assert m.get_balance()['available_paise'] == 10_000
run('credit increases available balance', test_credit)

def test_multi_credit():
    m, b = mk()
    for amt in [5_000, 3_000, 2_000]:
        PayoutService.credit_merchant(m, amt, 'x')
    assert m.get_balance()['available_paise'] == 10_000
run('multiple credits sum correctly in DB', test_multi_credit)

def test_hold_not_total():
    m, b = mk()
    PayoutService.credit_merchant(m, 10_000, 'x')
    PayoutService.create_payout(m, 4_000, b.id, str(uuid.uuid4()))
    bal = m.get_balance()
    assert bal['available_paise'] == 6_000, f"avail={bal['available_paise']}"
    assert bal['held_paise'] == 4_000, f"held={bal['held_paise']}"
    assert bal['total_paise'] == 10_000, f"total={bal['total_paise']}"
run('hold reduces available but NOT total', test_hold_not_total)

def test_complete_reduces_total():
    m, b = mk()
    PayoutService.credit_merchant(m, 10_000, 'x')
    r = PayoutService.create_payout(m, 4_000, b.id, str(uuid.uuid4()))
    p = Payout.objects.get(pk=r['id'])
    p.transition_to(Payout.PROCESSING)
    PayoutService.complete_payout(p)
    bal = m.get_balance()
    assert bal['total_paise'] == 6_000
    assert bal['held_paise'] == 0
    assert bal['available_paise'] == 6_000
run('completed payout permanently reduces total', test_complete_reduces_total)

def test_fail_returns_funds():
    m, b = mk()
    PayoutService.credit_merchant(m, 10_000, 'x')
    r = PayoutService.create_payout(m, 4_000, b.id, str(uuid.uuid4()))
    p = Payout.objects.get(pk=r['id'])
    p.transition_to(Payout.PROCESSING)
    PayoutService.fail_payout(p, 'gateway error')
    bal = m.get_balance()
    assert bal['available_paise'] == 10_000
    assert bal['held_paise'] == 0
run('failed payout releases hold and returns funds', test_fail_returns_funds)

def test_ledger_immutable_update():
    m, b = mk()
    e = LedgerEntry.objects.create(
        merchant=m, entry_type='credit', amount_paise=500, description='x')
    try:
        e.amount_paise = 9999
        e.save()
        assert False, 'Expected ValidationError'
    except ValidationError:
        pass
run('ledger entry: update blocked (immutable)', test_ledger_immutable_update)

def test_ledger_immutable_delete():
    m, b = mk()
    e = LedgerEntry.objects.create(
        merchant=m, entry_type='credit', amount_paise=500, description='x')
    try:
        e.delete()
        assert False, 'Expected ValidationError'
    except ValidationError:
        pass
run('ledger entry: delete blocked (immutable)', test_ledger_immutable_delete)

def test_zero_amount_rejected():
    m, b = mk()
    try:
        LedgerEntry.objects.create(
            merchant=m, entry_type='credit', amount_paise=0, description='x')
        assert False, 'Expected ValidationError'
    except ValidationError:
        pass
run('ledger entry: zero-amount rejected', test_zero_amount_rejected)


# ════════════════════════════════════════════════════════════════════════════
# 2. PAYOUT VALIDATION
# ════════════════════════════════════════════════════════════════════════════
print('\n[2. Payout Validation]')

def test_successful_payout():
    m, b = mk()
    PayoutService.credit_merchant(m, 10_000, 'x')
    r = PayoutService.create_payout(m, 5_000, b.id, str(uuid.uuid4()))
    assert r['status'] == 'pending'
    assert r['amount_paise'] == 5_000
run('successful payout returns pending status', test_successful_payout)

def test_insufficient_funds():
    m, b = mk()
    try:
        PayoutService.create_payout(m, 99_999, b.id, str(uuid.uuid4()))
        assert False, 'Expected InsufficientFundsError'
    except InsufficientFundsError:
        pass
run('zero-balance merchant raises InsufficientFundsError', test_insufficient_funds)

def test_invalid_bank():
    m, b = mk()
    PayoutService.credit_merchant(m, 10_000, 'x')
    try:
        PayoutService.create_payout(m, 100, 99999, str(uuid.uuid4()))
        assert False, 'Expected InvalidBankAccountError'
    except InvalidBankAccountError:
        pass
run('nonexistent bank account raises InvalidBankAccountError', test_invalid_bank)

def test_inactive_bank():
    m, b = mk()
    PayoutService.credit_merchant(m, 10_000, 'x')
    inactive = BankAccount.objects.create(
        merchant=m, account_number='0000', ifsc_code='SBIN0001',
        account_holder_name='X', is_active=False)
    try:
        PayoutService.create_payout(m, 100, inactive.id, str(uuid.uuid4()))
        assert False, 'Expected InvalidBankAccountError'
    except InvalidBankAccountError:
        pass
run('inactive bank account rejected', test_inactive_bank)

def test_cross_merchant_bank():
    m1, b1 = mk()
    m2, b2 = mk()
    PayoutService.credit_merchant(m1, 10_000, 'x')
    try:
        PayoutService.create_payout(m1, 100, b2.id, str(uuid.uuid4()))
        assert False, 'Expected InvalidBankAccountError'
    except InvalidBankAccountError:
        pass
run("merchant cannot use another merchant's bank account", test_cross_merchant_bank)

def test_exact_balance():
    m, b = mk()
    PayoutService.credit_merchant(m, 10_000, 'x')
    r = PayoutService.create_payout(m, 10_000, b.id, str(uuid.uuid4()))
    assert r['status'] == 'pending'
    assert m.get_balance()['available_paise'] == 0
run('exact-balance payout succeeds, leaves zero available', test_exact_balance)


# ════════════════════════════════════════════════════════════════════════════
# 3. IDEMPOTENCY  ← CRITICAL
# ════════════════════════════════════════════════════════════════════════════
print('\n[3. Idempotency — CRITICAL]')

def test_same_key_same_response():
    m, b = mk()
    PayoutService.credit_merchant(m, 10_000, 'x')
    key = str(uuid.uuid4())
    r1 = PayoutService.create_payout(m, 5_000, b.id, key)
    r2 = PayoutService.create_payout(m, 5_000, b.id, key)
    assert r1['id'] == r2['id'], f"IDs differ: {r1['id']} vs {r2['id']}"
    assert r1['amount_paise'] == r2['amount_paise']
run('same key → identical payout ID in response', test_same_key_same_response)

def test_no_double_charge():
    m, b = mk()
    PayoutService.credit_merchant(m, 10_000, 'x')
    key = str(uuid.uuid4())
    PayoutService.create_payout(m, 5_000, b.id, key)
    PayoutService.create_payout(m, 5_000, b.id, key)  # retry

    count = Payout.objects.filter(merchant=m).count()
    assert count == 1, f'Expected 1 payout, got {count}'

    bal = m.get_balance()
    assert bal['held_paise'] == 5_000, f"held={bal['held_paise']}"
    assert bal['available_paise'] == 5_000, f"avail={bal['available_paise']}"
run('idempotent retry: no double-payout, no double-hold', test_no_double_charge)

def test_diff_keys_separate():
    m, b = mk()
    PayoutService.credit_merchant(m, 10_000, 'x')
    r1 = PayoutService.create_payout(m, 3_000, b.id, str(uuid.uuid4()))
    r2 = PayoutService.create_payout(m, 2_000, b.id, str(uuid.uuid4()))
    assert r1['id'] != r2['id']
    assert Payout.objects.filter(merchant=m).count() == 2
run('different keys create separate payouts', test_diff_keys_separate)

def test_idem_record():
    m, b = mk()
    PayoutService.credit_merchant(m, 10_000, 'x')
    key = str(uuid.uuid4())
    r = PayoutService.create_payout(m, 1_000, b.id, key)
    idem = IdempotencyKey.objects.get(merchant=m, key=key)
    assert not idem.in_progress, 'in_progress should be False after completion'
    assert idem.response_status == 201
    assert idem.response_body['id'] == r['id']
run('idempotency record stored: in_progress=False, status=201', test_idem_record)


# ════════════════════════════════════════════════════════════════════════════
# 4. STATE MACHINE
# ════════════════════════════════════════════════════════════════════════════
print('\n[4. State Machine]')

def test_pending_to_processing():
    p, m, b = mkp()
    p.transition_to(Payout.PROCESSING)
    assert p.status == 'processing'
    assert p.attempt_count == 1
    assert p.processing_started_at is not None
run('pending → processing (sets timestamp + attempt_count)', test_pending_to_processing)

def test_processing_to_completed():
    p, m, b = mkp()
    p.transition_to(Payout.PROCESSING)
    PayoutService.complete_payout(p)
    p.refresh_from_db()
    assert p.status == 'completed'
run('processing → completed (valid)', test_processing_to_completed)

def test_processing_to_failed():
    p, m, b = mkp()
    p.transition_to(Payout.PROCESSING)
    PayoutService.fail_payout(p, 'error')
    p.refresh_from_db()
    assert p.status == 'failed'
run('processing → failed (valid)', test_processing_to_failed)

def test_completed_blocks_failed():
    p, m, b = mkp()
    p.transition_to(Payout.PROCESSING)
    PayoutService.complete_payout(p)
    p.refresh_from_db()
    try:
        p.transition_to(Payout.FAILED)
        assert False, 'Should raise'
    except InvalidStateTransition:
        pass
run('completed → failed BLOCKED', test_completed_blocks_failed)

def test_failed_blocks_completed():
    p, m, b = mkp()
    p.transition_to(Payout.PROCESSING)
    PayoutService.fail_payout(p, 'err')
    p.refresh_from_db()
    try:
        p.transition_to(Payout.COMPLETED)
        assert False, 'Should raise'
    except InvalidStateTransition:
        pass
run('failed → completed BLOCKED', test_failed_blocks_completed)

def test_pending_cannot_skip_to_completed():
    p, m, b = mkp()
    # pending → completed is never valid (must route through processing)
    try:
        p.transition_to(Payout.COMPLETED)
        assert False, 'Should have blocked pending→completed'
    except InvalidStateTransition:
        pass
    # pending → failed IS valid (pre-processing rejection path)
    p2, m2, b2 = mkp()
    p2.transition_to(Payout.FAILED)  # must not raise
    assert p2.status == Payout.FAILED
run('pending → completed directly BLOCKED; pending → failed allowed', test_pending_cannot_skip_to_completed)



def test_completed_fully_terminal():
    p, m, b = mkp()
    p.transition_to(Payout.PROCESSING)
    PayoutService.complete_payout(p)
    p.refresh_from_db()
    blocked = 0
    for s in [Payout.PENDING, Payout.PROCESSING, Payout.FAILED, Payout.COMPLETED]:
        try:
            p.transition_to(s)
        except InvalidStateTransition:
            blocked += 1
    assert blocked == 4, f'Only {blocked}/4 transitions blocked'
run('completed is fully terminal (4/4 transitions blocked)', test_completed_fully_terminal)

def test_failed_fully_terminal():
    p, m, b = mkp()
    p.transition_to(Payout.PROCESSING)
    PayoutService.fail_payout(p, 'err')
    p.refresh_from_db()
    blocked = 0
    for s in [Payout.PENDING, Payout.PROCESSING, Payout.COMPLETED, Payout.FAILED]:
        try:
            p.transition_to(s)
        except InvalidStateTransition:
            blocked += 1
    assert blocked == 4, f'Only {blocked}/4 transitions blocked'
run('failed is fully terminal (4/4 transitions blocked)', test_failed_fully_terminal)


# ════════════════════════════════════════════════════════════════════════════
# 5. MONEY INTEGRITY
# ════════════════════════════════════════════════════════════════════════════
print('\n[5. Money Integrity]')

def test_no_float_fields():
    from django.db.models import FloatField
    float_fields = [
        f for f in LedgerEntry._meta.get_fields()
        if isinstance(f, FloatField)
    ]
    assert not float_fields, f'FloatField found: {float_fields}'
run('no FloatField on LedgerEntry model', test_no_float_fields)

def test_no_float_payout():
    from django.db.models import FloatField
    float_fields = [
        f for f in Payout._meta.get_fields()
        if isinstance(f, FloatField)
    ]
    assert not float_fields, f'FloatField found: {float_fields}'
run('no FloatField on Payout model', test_no_float_payout)

def test_ledger_consistency_across_operations():
    m, b = mk()
    PayoutService.credit_merchant(m, 100_000, 'initial')

    # Several payouts
    keys = [str(uuid.uuid4()) for _ in range(3)]
    amounts = [20_000, 15_000, 10_000]
    payouts = []
    for k, a in zip(keys, amounts):
        r = PayoutService.create_payout(m, a, b.id, k)
        payouts.append(Payout.objects.get(pk=r['id']))

    # Complete first, fail second, leave third pending
    payouts[0].transition_to(Payout.PROCESSING)
    PayoutService.complete_payout(payouts[0])
    payouts[1].transition_to(Payout.PROCESSING)
    PayoutService.fail_payout(payouts[1], 'err')

    bal = m.get_balance()
    # credits=100k, debits=20k (completed), holds=45k, releases=35k (10k pending + 15k returned)
    assert bal['total_paise'] == 80_000, f"total={bal['total_paise']}"  # 100k - 20k debit
    assert bal['held_paise'] == 10_000, f"held={bal['held_paise']}"    # only p[2] still held
    assert bal['available_paise'] == 70_000, f"avail={bal['available_paise']}"
run('ledger invariant holds across complete/fail/pending mix', test_ledger_consistency_across_operations)


# ════════════════════════════════════════════════════════════════════════════
# RESULTS
# ════════════════════════════════════════════════════════════════════════════
_mock_apply.stop()
runner.teardown_databases(old_config)

passed = sum(1 for _, ok, _ in results if ok)
failures = [(n, e) for n, ok, e in results if not ok]
total = len(results)

print(f'\n{"═"*65}')
print(f'  PAYOUT ENGINE — FINAL TEST RESULTS')
print(f'{"═"*65}')
print(f'  Total   : {total}')
print(f'  Passed  : {passed}')
print(f'  Failed  : {len(failures)}')
print(f'{"═"*65}')
if failures:
    print('  FAILURES:')
    for name, err in failures:
        print(f'    ✗ {name}')
        print(f'      └─ {err}')
else:
    print('  All tests passed! ✓')
print(f'{"═"*65}\n')

sys.exit(0 if not failures else 1)
