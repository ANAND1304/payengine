"""
Celery tasks — works with Redis (production) or without (ALWAYS_EAGER dev mode).
"""
import random, logging
from datetime import timedelta
from celery import shared_task
from django.utils import timezone
from django.db import transaction
from .models import Payout
from .services import PayoutService

logger = logging.getLogger(__name__)
OUTCOMES = ['success']*70 + ['failure']*20 + ['stuck']*10
MAX_ATTEMPTS = 3
STUCK_TIMEOUT_S = 30
BACKOFF_DELAYS = [30, 60, 120]

@shared_task(bind=True, name="payouts.tasks.process_payout")
def process_payout(self, payout_id: str) -> dict:
    logger.info("Processing payout %s", payout_id)
    try:
        with transaction.atomic():
            payout = Payout.objects.select_for_update().get(pk=payout_id)
            if payout.status != Payout.PENDING:
                return {"status": "skipped", "current_status": payout.status}
            payout.transition_to(Payout.PROCESSING)
    except Payout.DoesNotExist:
        logger.error("Payout %s not found.", payout_id)
        return {"status": "error", "reason": "not_found"}

    outcome = random.choice(OUTCOMES)
    logger.info("Payout %s outcome: %s", payout_id, outcome)

    if outcome == 'success':
        PayoutService.complete_payout(payout)
        return {"status": "completed", "payout_id": payout_id}
    elif outcome == 'failure':
        PayoutService.fail_payout(payout, reason="Bank gateway rejected.")
        return {"status": "failed", "payout_id": payout_id}
    else:
        logger.warning("Payout %s stuck.", payout_id)
        return {"status": "stuck", "payout_id": payout_id}

@shared_task(name="payouts.tasks.retry_stuck_payouts")
def retry_stuck_payouts() -> dict:
    cutoff = timezone.now() - timedelta(seconds=STUCK_TIMEOUT_S)
    retried = failed = 0
    with transaction.atomic():
        stuck = Payout.objects.filter(
            status=Payout.PROCESSING,
            processing_started_at__lt=cutoff,
        ).select_for_update(skip_locked=True)
        for payout in stuck:
            if payout.attempt_count >= MAX_ATTEMPTS:
                PayoutService.fail_payout(payout, reason=f"Exceeded max retries ({MAX_ATTEMPTS}).")
                failed += 1
            else:
                delay = BACKOFF_DELAYS[min(payout.attempt_count, len(BACKOFF_DELAYS)-1)]
                payout.status = Payout.PENDING
                payout.processing_started_at = None
                payout.save(update_fields=["status","processing_started_at","updated_at"])
                process_payout.apply_async(args=[str(payout.id)], countdown=delay)
                retried += 1
    return {"retried": retried, "failed": failed}
