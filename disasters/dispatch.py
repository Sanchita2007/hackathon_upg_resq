from dataclasses import dataclass
from datetime import timedelta
import logging
from typing import Optional

from django.db.models import F, Q
from django.utils import timezone

from . import conf
from .models import DisasterDelivery, DisasterEvent
from .sender import BaseAlertSender, get_alert_sender

logger = logging.getLogger(__name__)


@dataclass
class DispatchSummary:
    recovered: int = 0
    claimed: int = 0
    provider_accepted: int = 0
    retried: int = 0
    failed: int = 0
    skipped: int = 0


def compute_backoff_seconds(attempts: int, base_seconds: Optional[int] = None) -> int:
    base = conf.get_dispatch_backoff_base_seconds() if base_seconds is None else base_seconds
    exponent = max(0, attempts - 1)
    return int(base * (2 ** exponent))


def recover_stuck_deliveries(
    now=None,
    stuck_timeout_seconds: Optional[int] = None,
    max_attempts: Optional[int] = None,
    event_id=None,
) -> int:
    """
    Recover rows stuck in 'sending' beyond stuck_timeout_seconds.
    Rows for expired/withdrawn events are marked skipped; rows at retry cap are marked failed;
    remaining rows are returned to 'queued' for immediate retry.
    """
    effective_now = now or timezone.now()
    timeout_s = (
        conf.get_stuck_sending_timeout_seconds()
        if stuck_timeout_seconds is None
        else stuck_timeout_seconds
    )
    cap = (1 + conf.get_dispatch_max_retries()) if max_attempts is None else max_attempts
    stale_before = effective_now - timedelta(seconds=timeout_s)

    qs = DisasterDelivery.objects.select_related('event').filter(
        status=DisasterDelivery.Status.SENDING,
        sending_started_at__isnull=False,
        sending_started_at__lte=stale_before,
    )
    if event_id is not None:
        qs = qs.filter(event_id=event_id)

    recovered = 0
    for delivery in qs:
        event = delivery.event
        if (
            event.is_withdrawn
            or event.approval_status != DisasterEvent.ApprovalStatus.APPROVED
            or event.is_expired(effective_now)
        ):
            reason = 'Event withdrawn' if event.is_withdrawn else (
                'Event expired' if event.is_expired(effective_now) else 'Event not approved'
            )
            updated = DisasterDelivery.objects.filter(
                id=delivery.id,
                status=DisasterDelivery.Status.SENDING,
            ).update(
                status=DisasterDelivery.Status.SKIPPED,
                sending_started_at=None,
                next_retry_at=None,
                last_error=reason,
                completed_at=effective_now,
                updated_at=effective_now,
            )
            recovered += updated
        elif delivery.attempts >= cap:
            updated = DisasterDelivery.objects.filter(
                id=delivery.id,
                status=DisasterDelivery.Status.SENDING,
            ).update(
                status=DisasterDelivery.Status.FAILED,
                sending_started_at=None,
                next_retry_at=None,
                last_error='Recovered stuck sending row after reaching retry cap.',
                completed_at=effective_now,
                updated_at=effective_now,
            )
            recovered += updated
        else:
            updated = DisasterDelivery.objects.filter(
                id=delivery.id,
                status=DisasterDelivery.Status.SENDING,
            ).update(
                status=DisasterDelivery.Status.QUEUED,
                sending_started_at=None,
                next_retry_at=effective_now,
                last_error='Recovered from stuck sending state.',
                updated_at=effective_now,
            )
            recovered += updated

    return recovered


def claim_delivery_row(delivery_id: int, now=None) -> Optional[DisasterDelivery]:
    """
    Atomically claim a single queued delivery row so two concurrent workers cannot send it.
    Works across SQLite and PostgreSQL using a conditional UPDATE.
    """
    effective_now = now or timezone.now()
    updated = (
        DisasterDelivery.objects.filter(
            id=delivery_id,
            status=DisasterDelivery.Status.QUEUED,
        )
        .filter(Q(next_retry_at__isnull=True) | Q(next_retry_at__lte=effective_now))
        .update(
            status=DisasterDelivery.Status.SENDING,
            sending_started_at=effective_now,
            attempts=F('attempts') + 1,
            updated_at=effective_now,
        )
    )
    if updated != 1:
        return None
    return DisasterDelivery.objects.select_related('event', 'device', 'device__user').get(id=delivery_id)


def _mark_skipped(delivery: DisasterDelivery, reason: str, now) -> None:
    DisasterDelivery.objects.filter(id=delivery.id).update(
        status=DisasterDelivery.Status.SKIPPED,
        sending_started_at=None,
        next_retry_at=None,
        last_error=reason,
        completed_at=now,
        updated_at=now,
    )


def _handle_send_failure(delivery: DisasterDelivery, error_msg: str, now, max_attempts: int) -> str:
    if delivery.attempts >= max_attempts:
        DisasterDelivery.objects.filter(id=delivery.id).update(
            status=DisasterDelivery.Status.FAILED,
            sending_started_at=None,
            next_retry_at=None,
            last_error=error_msg[:1000],
            completed_at=now,
            updated_at=now,
        )
        return DisasterDelivery.Status.FAILED

    backoff_s = compute_backoff_seconds(delivery.attempts)
    DisasterDelivery.objects.filter(id=delivery.id).update(
        status=DisasterDelivery.Status.QUEUED,
        sending_started_at=None,
        next_retry_at=now + timedelta(seconds=backoff_s),
        last_error=error_msg[:1000],
        updated_at=now,
    )
    return DisasterDelivery.Status.QUEUED


def dispatch_queued_deliveries(
    limit: int = 100,
    event_id=None,
    sender: Optional[BaseAlertSender] = None,
    stuck_timeout_seconds: Optional[int] = None,
    now=None,
) -> DispatchSummary:
    """
    Process queued disaster delivery rows:
    1. Recover any rows stuck in 'sending'.
    2. Atomically claim due queued rows up to `limit`.
    3. Skip expired, withdrawn, or unapproved events and inactive devices.
    4. Invoke the replaceable sender and record provider_accepted / retry / failed.
    """
    effective_now = now or timezone.now()
    max_attempts = 1 + conf.get_dispatch_max_retries()
    active_sender = sender or get_alert_sender()

    summary = DispatchSummary()
    summary.recovered = recover_stuck_deliveries(
        now=effective_now,
        stuck_timeout_seconds=stuck_timeout_seconds,
        max_attempts=max_attempts,
        event_id=event_id,
    )

    candidate_qs = (
        DisasterDelivery.objects.filter(status=DisasterDelivery.Status.QUEUED)
        .filter(Q(next_retry_at__isnull=True) | Q(next_retry_at__lte=effective_now))
        .order_by('hop_number', 'queued_at', 'id')
    )
    if event_id is not None:
        candidate_qs = candidate_qs.filter(event_id=event_id)

    candidate_ids = list(candidate_qs.values_list('id', flat=True)[:limit])

    for delivery_id in candidate_ids:
        delivery = claim_delivery_row(delivery_id, now=effective_now)
        if delivery is None:
            continue
        summary.claimed += 1

        event = delivery.event
        if event.is_withdrawn:
            _mark_skipped(delivery, 'Event withdrawn', effective_now)
            summary.skipped += 1
            continue
        if event.approval_status != DisasterEvent.ApprovalStatus.APPROVED:
            _mark_skipped(delivery, 'Event is not approved', effective_now)
            summary.skipped += 1
            continue
        if event.is_expired(effective_now):
            _mark_skipped(delivery, 'Event expired', effective_now)
            summary.skipped += 1
            continue
        if not delivery.device.is_active or not delivery.device.user.is_active:
            _mark_skipped(delivery, 'Target device or user is inactive', effective_now)
            summary.skipped += 1
            continue

        try:
            result = active_sender.send(delivery)
        except Exception as exc:
            outcome = _handle_send_failure(delivery, str(exc), effective_now, max_attempts)
            if outcome == DisasterDelivery.Status.FAILED:
                summary.failed += 1
            else:
                summary.retried += 1
            continue

        if result.accepted:
            DisasterDelivery.objects.filter(id=delivery.id).update(
                status=DisasterDelivery.Status.PROVIDER_ACCEPTED,
                sending_started_at=None,
                next_retry_at=None,
                sent_at=effective_now,
                completed_at=effective_now,
                last_error='',
                updated_at=effective_now,
            )
            summary.provider_accepted += 1
        else:
            outcome = _handle_send_failure(
                delivery,
                result.error or 'Sender rejected alert',
                effective_now,
                max_attempts,
            )
            if outcome == DisasterDelivery.Status.FAILED:
                summary.failed += 1
            else:
                summary.retried += 1

    return summary
