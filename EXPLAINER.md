# PayEngine — System Design Explainer

A production-grade fintech payout engine built to Founding Engineer standards.

---

## 1. Ledger Design + Query

### Why No Stored Balance?

Storing `balance` as a column is a classic fintech mistake. Two concurrent
transactions can both read `balance = 100`, both deduct 60, and both write 40
— losing money. The correct approach is an **immutable append-only ledger**.

### Entry Types

| Type           | Effect on Available Balance |
|----------------|-----------------------------|
| `credit`       | +amount (funds arrive)      |
| `hold`         | -amount (reserved for payout) |
| `hold_release` | +amount (hold reversed on failure) |
| `debit`        | -amount (permanent, on completion) |

### Balance Query

```python
# models.py — Merchant.get_balance()
agg = LedgerEntry.objects.filter(merchant=self).aggregate(
    total_credits=Sum("amount_paise", filter=Q(entry_type=LedgerEntry.CREDIT)),
    total_debits=Sum("amount_paise",  filter=Q(entry_type=LedgerEntry.DEBIT)),
    held=Sum("amount_paise",          filter=Q(entry_type=LedgerEntry.HOLD)),
    released=Sum("amount_paise",      filter=Q(entry_type=LedgerEntry.HOLD_RELEASE)),
)

credits   = agg["total_credits"] or 0
debits    = agg["total_debits"]  or 0
held      = agg["held"]          or 0
released  = agg["released"]      or 0

total     = credits - debits          # all-time net
net_held  = held - released           # currently locked
available = total - net_held          # spendable
```

**This is a single DB round-trip, all arithmetic in SQL, zero Python math.**

### Invariant

```
available_paise = SUM(credits) - SUM(debits) - (SUM(holds) - SUM(hold_releases))
```

This always holds true regardless of how many payouts are created, fail, or complete.

---

## 2. Locking Implementation (Race Condition Prevention)

### The Problem

```
Time:  T0         T1          T2
       Balance=100 Balance=100  (both read stale value)
       Hold 60     Hold 60      (both pass the check!)
       Balance=40  Balance=40   (double spend — we lost 20!)
```

### The Solution: `SELECT FOR UPDATE`

```python
# services.py — PayoutService._create_payout_atomic()

@staticmethod
@transaction.atomic
def _create_payout_atomic(merchant, amount_paise, bank_account_id):
    # ❶ Lock the merchant row.
    #    Any other transaction requesting this row will BLOCK here
    #    until we commit or rollback.
    locked_merchant = Merchant.objects.select_for_update().get(pk=merchant.pk)

    # ❷ Compute balance INSIDE the lock — reads consistent state.
    balance = locked_merchant.get_balance()
    available = balance["available_paise"]

    # ❸ Check funds — this check is safe because we hold the lock.
    if available < amount_paise:
        raise InsufficientFundsError(...)

    # ❹ Create payout and write HOLD ledger entry atomically.
    payout = Payout.objects.create(...)
    LedgerEntry.objects.create(entry_type=LedgerEntry.HOLD, ...)

    return payout
    # ❺ transaction.atomic() commits here, releasing the lock.
    #    The second thread now unblocks, reads balance=40, and fails.
```

### Why `select_for_update()` on Merchant?

We lock the **merchant row** rather than some synthetic lock row because:
- It's the natural unit of financial isolation per merchant.
- It prevents any concurrent payout for the same merchant.
- It's supported by PostgreSQL and MySQL identically.

### What Happens to Thread B

```
Thread A: SELECT ... FOR UPDATE → gets lock
Thread B: SELECT ... FOR UPDATE → blocks (waits)
Thread A: writes HOLD, commits
Thread B: unblocks, reads balance=40, raises InsufficientFundsError ✓
```

---

## 3. Idempotency Logic

### Why Idempotency?

Networks fail. Clients retry. Without idempotency, a retry creates a second payout
— double-spending merchant funds. With idempotency, the second request returns
the **exact same response** as the first, with no side effects.

### Implementation

```python
# services.py — PayoutService.create_payout()

# Step 1: Check if key exists
try:
    idem = IdempotencyKey.objects.get(merchant=merchant, key=idempotency_key)
    if idem.in_progress:
        raise IdempotencyConflictError("Still processing")  # → HTTP 409
    return idem.response_body  # → Return stored response immediately

except IdempotencyKey.DoesNotExist:
    pass

# Step 2: Create key record, mark in_progress=True
try:
    idem = IdempotencyKey.objects.create(merchant=merchant, key=idempotency_key, in_progress=True)
except IntegrityError:
    # Race: another thread created the same key simultaneously
    idem = IdempotencyKey.objects.get(merchant=merchant, key=idempotency_key)
    if idem.in_progress:
        raise IdempotencyConflictError(...)
    return idem.response_body

# Step 3: Execute financial operation
payout = _create_payout_atomic(...)
response_body = serialize(payout)

# Step 4: Store response, mark complete
idem.in_progress = False
idem.response_body = response_body
idem.save()

return response_body
```

### Key Properties

| Scenario | Behaviour |
|---|---|
| First request | Creates payout, stores response |
| Retry after success | Returns cached response, no new payout |
| Retry while processing | Returns HTTP 409 (conflict) |
| Different key, same body | Creates new payout (separate request) |
| Race: two threads, same key | `IntegrityError` on unique constraint, one wins |

---

## 4. State Machine Validation

### Valid Transitions

```
pending ──► processing ──► completed
                      └──► failed
pending ──────────────────► failed  (pre-processing validation fail)
```

### Enforcement

```python
# models.py — Payout.transition_to()

VALID_TRANSITIONS = {
    Payout.PENDING:    [Payout.PROCESSING, Payout.FAILED],
    Payout.PROCESSING: [Payout.COMPLETED,  Payout.FAILED],
    Payout.COMPLETED:  [],   # terminal — nothing allowed
    Payout.FAILED:     [],   # terminal — nothing allowed
}

def transition_to(self, new_status, reason=""):
    allowed = self.VALID_TRANSITIONS.get(self.status, [])
    if new_status not in allowed:
        raise InvalidStateTransition(
            f"Cannot move {self.id} from '{self.status}' to '{new_status}'"
        )
    self.status = new_status
    if new_status == Payout.PROCESSING:
        self.processing_started_at = timezone.now()
        self.attempt_count += 1
    self.save(update_fields=["status", "attempt_count", "processing_started_at", "updated_at"])
```

### Why at Model Level?

Enforcing at the model (not view or service) means **no code path can bypass it**.
Even direct shell access via `payout.status = "completed"` is safe because
`transition_to()` is the only way to change status correctly — a developer
trying to skip the check would see the exception immediately.

---

## 5. AI Mistake and Correction

### ❌ Wrong Approach: Python-Based Balance Check

This is the most common mistake an AI (or junior engineer) would make:

```python
# WRONG — Race condition waiting to happen
def create_payout(merchant, amount_paise, bank_account_id):
    # Reading balance in Python OUTSIDE a transaction
    balance = LedgerEntry.objects.filter(merchant=merchant).aggregate(
        available=Sum("amount_paise")
    )["available"] or 0

    if balance < amount_paise:                # ← Check happens HERE
        raise InsufficientFundsError()

    # ← GAP: another request reads the same balance right here!

    payout = Payout.objects.create(...)      # ← Write happens HERE
    LedgerEntry.objects.create(...)
    return payout
```

**Why this fails:** Between the check (`if balance < amount_paise`) and the write
(`Payout.objects.create`), a concurrent request can read the same balance,
pass the same check, and both proceed to create payouts — even though only
one had enough funds. This is a TOCTOU (Time-of-Check to Time-of-Use) bug.

**Real consequence:** A merchant with ₹100 could trigger two payouts of ₹60 each,
resulting in a ₹20 deficit that the platform must absorb.

---

### ✅ Correct Approach: Atomic Check-and-Act

```python
# CORRECT — All operations inside a single atomic transaction with row lock

@transaction.atomic
def _create_payout_atomic(merchant, amount_paise, bank_account_id):
    # Lock the merchant row — serializes all concurrent payout requests
    locked_merchant = Merchant.objects.select_for_update().get(pk=merchant.pk)

    # Balance computed inside the lock — guaranteed consistent
    balance = locked_merchant.get_balance()

    # This check is now safe — no other transaction can change the balance
    # until we commit (because they're blocked on SELECT FOR UPDATE)
    if balance["available_paise"] < amount_paise:
        raise InsufficientFundsError()

    # Write happens atomically with the check
    payout = Payout.objects.create(...)
    LedgerEntry.objects.create(entry_type="hold", ...)

    return payout  # Commit releases lock; concurrent threads now unblock
```

**Why this is correct:**
- `select_for_update()` acquires a PostgreSQL row-level lock
- The balance query runs within the same transaction while the lock is held
- No other transaction can modify the locked row until this one commits
- Check and write are a single atomic unit — the "gap" is eliminated

---

## 6. Retry Logic for Stuck Payouts

Celery tasks can silently fail (worker killed, OOM, network drop). The beat
scheduler detects this:

```python
# tasks.py — retry_stuck_payouts (runs every 30s)

STUCK_TIMEOUT = 30  # seconds
BACKOFF = [30, 60, 120]  # per attempt
MAX_ATTEMPTS = 3

stuck = Payout.objects.filter(
    status=Payout.PROCESSING,
    processing_started_at__lt=timezone.now() - timedelta(seconds=STUCK_TIMEOUT),
).select_for_update(skip_locked=True)

for payout in stuck:
    if payout.attempt_count >= MAX_ATTEMPTS:
        PayoutService.fail_payout(payout, "Exceeded max retries")
        # HOLD_RELEASE ledger entry written → funds returned to merchant
    else:
        payout.status = Payout.PENDING  # reset for retry
        process_payout.apply_async(args=[payout.id], countdown=BACKOFF[attempt])
```

`skip_locked=True` ensures multiple beat workers don't process the same stuck
payout simultaneously.

---

## 7. Money Integrity Rules

| Rule | Implementation |
|---|---|
| No floats | All amounts in `BigIntegerField` (paise) |
| No Python arithmetic | All balance math in DB `SUM()` |
| Immutable ledger | `save()` raises on `pk` set; `delete()` raises always |
| Atomic writes | Every financial operation in `@transaction.atomic` |
| Constraint validation | `amount_paise > 0` checked before `save()` |
| No direct balance column | `Merchant` has no `balance` field |

---

## 8. Setup Steps

### Prerequisites
- Docker + Docker Compose
- OR: Python 3.11, PostgreSQL 15, Redis 7

### Option A: Docker (recommended)

```bash
cd payout_engine
docker-compose up --build -d

# Wait for services to be healthy, then seed data
docker-compose exec backend python manage.py migrate
docker-compose exec backend python manage.py seed_data

# Dashboard: http://localhost:3000
# API:       http://localhost:8000/api/v1/
# Admin:     http://localhost:8000/admin/
```

### Option B: Local

```bash
# Backend
cd backend
pip install -r requirements.txt

export DATABASE_URL=postgresql://user:pass@localhost:5432/payout_db
export REDIS_URL=redis://localhost:6379/0
export DJANGO_SECRET_KEY=dev-secret

python manage.py migrate
python manage.py seed_data
python manage.py runserver &

# Celery worker
celery -A payout_engine worker --loglevel=info &

# Celery beat (periodic tasks)
celery -A payout_engine beat --loglevel=info &

# Frontend — open frontend/public/index.html in browser
# OR serve it:
cd ../frontend/public
python -m http.server 3000
```

### Running Tests

```bash
# All tests
python manage.py test payouts.tests --verbosity=2

# Concurrency tests specifically (uses TransactionTestCase — requires real DB)
python manage.py test payouts.tests.test_payout_engine.ConcurrencyTest --verbosity=2

# Idempotency tests
python manage.py test payouts.tests.test_payout_engine.IdempotencyTest --verbosity=2
```

---

## 9. API Reference

```
POST   /api/v1/merchants/{id}/payouts          Create payout (Idempotency-Key required)
GET    /api/v1/merchants/{id}/payouts/list      List recent payouts
GET    /api/v1/merchants/{id}/payouts/{payout_id} Get payout detail
GET    /api/v1/merchants/{id}/balance           Get ledger balance
GET    /api/v1/merchants/{id}/ledger            Get ledger entries
GET    /api/v1/merchants/{id}/bank-accounts     List bank accounts
POST   /api/v1/merchants/{id}/credit            Add funds (demo)
```

### Example: Create Payout

```bash
curl -X POST http://localhost:8000/api/v1/merchants/1/payouts \
  -H "Content-Type: application/json" \
  -H "Idempotency-Key: $(uuidgen)" \
  -d '{"amount_paise": 50000, "bank_account_id": 1}'
```

### Example: Check Balance

```bash
curl http://localhost:8000/api/v1/merchants/1/balance
# {
#   "merchant_id": 1,
#   "available_paise": 950000,
#   "held_paise": 50000,
#   "total_paise": 1000000,
#   "available_inr": 9500.00,
#   "held_inr": 500.00
# }
```

---

## 10. Architecture Diagram

```
Client (React Dashboard)
        │  HTTP/REST
        ▼
┌─────────────────────────────┐
│     Django + DRF (8000)     │
│  ┌──────────┐ ┌───────────┐ │
│  │  Views   │ │ Services  │ │ ← PayoutService._create_payout_atomic()
│  └──────────┘ └───────────┘ │   SELECT FOR UPDATE + atomic()
└────────┬────────────┬────────┘
         │            │ Celery task
         ▼            ▼
┌──────────────┐  ┌─────────────────────────┐
│  PostgreSQL  │  │   Redis (broker/result)  │
│  (ledger,    │  └────────────┬────────────┘
│  payouts,    │               │
│  idempotency)│  ┌────────────▼────────────┐
└──────────────┘  │  Celery Worker (async)   │
                  │  process_payout()        │
                  │  retry_stuck_payouts()   │
                  └─────────────────────────┘
```
