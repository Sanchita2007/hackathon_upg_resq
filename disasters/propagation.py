from dataclasses import dataclass, field
from datetime import timedelta
import logging
import math
import time
from typing import Dict, List, Optional, Tuple

from django.db import OperationalError, transaction
from django.utils import timezone

from security.utils import haversine_distance

from . import conf
from .models import DeviceLocation, DisasterDelivery, DisasterEvent

logger = logging.getLogger(__name__)

# Tolerance in meters for IEEE-754 trigonometric rounding at exact boundaries (e.g., 500.0 m).
BOUNDARY_EPSILON_M = 1e-6


@dataclass
class PropagationResult:
    event_id: str
    eligible: bool
    created_count: int = 0
    total_deliveries: int = 0
    hops_reached: int = 0
    truncated: bool = False
    cutoff_reasons: List[str] = field(default_factory=list)
    skipped_reason: str = ''


def is_valid_coordinates(latitude: Optional[float], longitude: Optional[float]) -> bool:
    if latitude is None or longitude is None:
        return False
    if not (math.isfinite(latitude) and math.isfinite(longitude)):
        return False
    return -90.0 <= latitude <= 90.0 and -180.0 <= longitude <= 180.0


def is_valid_accuracy(accuracy: Optional[float], max_accuracy_m: float) -> bool:
    if accuracy is None or not math.isfinite(accuracy):
        return False
    return 0.0 <= accuracy <= max_accuracy_m


def _distance_meters(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    return haversine_distance(lat1, lon1, lat2, lon2) * 1000.0


def _load_eligible_device_locations(
    now,
    max_age_minutes: int,
    max_accuracy_m: float,
    excluded_device_id: Optional[int],
) -> Dict[int, Tuple[float, float]]:
    """
    Return {device_id: (lat, lon)} for active devices with active owners,
    valid coordinates, accuracy <= max_accuracy_m, and DeviceLocation.captured_at
    strictly under max_age_minutes old (never using Device.last_seen_at).
    """
    freshness_cutoff = now - timedelta(minutes=max_age_minutes)
    future_cutoff = now + timedelta(minutes=5)

    qs = (
        DeviceLocation.objects.select_related('device', 'device__user')
        .filter(
            device__is_active=True,
            device__user__is_active=True,
            captured_at__gt=freshness_cutoff,
            captured_at__lte=future_cutoff,
            accuracy__gte=0.0,
            accuracy__lte=max_accuracy_m,
        )
    )
    if excluded_device_id is not None:
        qs = qs.exclude(device_id=excluded_device_id)

    eligible: Dict[int, Tuple[float, float]] = {}
    for loc in qs:
        if not is_valid_coordinates(loc.latitude, loc.longitude):
            continue
        if not is_valid_accuracy(loc.accuracy, max_accuracy_m):
            continue
        eligible[loc.device_id] = (loc.latitude, loc.longitude)
    return eligible


def _run_propagation_tx(event_id, now) -> PropagationResult:
    with transaction.atomic():
        event = DisasterEvent.objects.select_for_update().get(id=event_id)

        if event.source != DisasterEvent.Source.CITIZEN:
            return PropagationResult(
                event_id=str(event.id),
                eligible=False,
                total_deliveries=event.deliveries.count(),
                skipped_reason='Propagation only runs for citizen events.',
            )
        if event.approval_status != DisasterEvent.ApprovalStatus.APPROVED or event.is_withdrawn:
            return PropagationResult(
                event_id=str(event.id),
                eligible=False,
                total_deliveries=event.deliveries.count(),
                skipped_reason='Event is not approved or has been withdrawn.',
            )
        if event.is_expired(now):
            return PropagationResult(
                event_id=str(event.id),
                eligible=False,
                total_deliveries=event.deliveries.count(),
                skipped_reason='Event has expired.',
            )
        if not is_valid_coordinates(event.origin_latitude, event.origin_longitude):
            return PropagationResult(
                event_id=str(event.id),
                eligible=False,
                total_deliveries=event.deliveries.count(),
                skipped_reason='Event has missing or invalid origin coordinates.',
            )

        max_hops = conf.get_max_hops()
        max_recipients = conf.get_max_recipients()
        max_origin_distance_km = conf.get_max_origin_distance_km()
        max_origin_distance_m = max_origin_distance_km * 1000.0
        hop_radius_m = conf.get_hop_radius_m()
        max_age_minutes = conf.get_location_max_age_minutes()
        max_accuracy_m = conf.get_location_max_accuracy_m()

        origin_lat = event.origin_latitude
        origin_lon = event.origin_longitude

        eligible_locs = _load_eligible_device_locations(
            now=now,
            max_age_minutes=max_age_minutes,
            max_accuracy_m=max_accuracy_m,
            excluded_device_id=event.reporting_device_id,
        )

        existing_by_device: Dict[int, DisasterDelivery] = {
            d.device_id: d for d in DisasterDelivery.objects.filter(event=event)
        }
        existing_by_hop: Dict[int, List[int]] = {}
        for dev_id, delivery in existing_by_device.items():
            if dev_id in eligible_locs:
                existing_by_hop.setdefault(delivery.hop_number, []).append(dev_id)

        visited = set(existing_by_device.keys())
        if event.reporting_device_id is not None:
            visited.add(event.reporting_device_id)

        # Precompute distance from origin for all eligible devices.
        origin_distances_m: Dict[int, float] = {
            dev_id: _distance_meters(origin_lat, origin_lon, coords[0], coords[1])
            for dev_id, coords in eligible_locs.items()
        }

        cutoff_reasons: List[str] = []

        def record_cutoff(reason: str) -> None:
            if reason not in cutoff_reasons:
                cutoff_reasons.append(reason)

        new_deliveries: List[DisasterDelivery] = []
        total_count = len(existing_by_device)
        hops_reached = max((d.hop_number for d in existing_by_device.values()), default=0)

        # Level-by-level BFS starting from origin (hop 0 -> hop 1).
        frontier: List[int] = []

        if max_hops < 1:
            # Check if any device would have been reached at hop 1.
            for dev_id, coords in eligible_locs.items():
                if dev_id in visited:
                    continue
                dist_m = origin_distances_m[dev_id]
                if dist_m <= hop_radius_m + BOUNDARY_EPSILON_M:
                    if dist_m > max_origin_distance_m + BOUNDARY_EPSILON_M:
                        record_cutoff('distance_limit')
                    else:
                        record_cutoff('hop_limit')
                        break
        else:
            # Hop 1: devices within hop_radius_m of event origin.
            hop1_candidates: List[Tuple[float, int, float]] = []
            for dev_id, coords in eligible_locs.items():
                if dev_id in visited:
                    continue
                dist_m = origin_distances_m[dev_id]
                if dist_m <= hop_radius_m + BOUNDARY_EPSILON_M:
                    if dist_m > max_origin_distance_m + BOUNDARY_EPSILON_M:
                        record_cutoff('distance_limit')
                        continue
                    hop1_candidates.append((dist_m, dev_id, dist_m))

            hop1_candidates.sort(key=lambda item: (item[0], item[1]))

            hop1_frontier: List[int] = list(existing_by_hop.get(1, []))
            for dist_m, dev_id, orig_dist_m in hop1_candidates:
                if total_count >= max_recipients:
                    record_cutoff('recipient_limit')
                    break
                visited.add(dev_id)
                new_deliveries.append(
                    DisasterDelivery(
                        event=event,
                        device_id=dev_id,
                        hop_number=1,
                        via_device=None,
                        distance_m=dist_m,
                        origin_distance_m=orig_dist_m,
                        status=DisasterDelivery.Status.QUEUED,
                    )
                )
                total_count += 1
                hops_reached = max(hops_reached, 1)
                hop1_frontier.append(dev_id)

            frontier = sorted(set(hop1_frontier))

        current_hop = 1
        while frontier and 'recipient_limit' not in cutoff_reasons:
            next_hop = current_hop + 1
            if next_hop > max_hops:
                # Only record hop_limit if an eligible unvisited device is actually reachable.
                for parent_id in frontier:
                    p_lat, p_lon = eligible_locs[parent_id]
                    found_cut = False
                    for dev_id, (c_lat, c_lon) in eligible_locs.items():
                        if dev_id in visited:
                            continue
                        step_dist_m = _distance_meters(p_lat, p_lon, c_lat, c_lon)
                        if step_dist_m <= hop_radius_m + BOUNDARY_EPSILON_M:
                            if origin_distances_m[dev_id] > max_origin_distance_m + BOUNDARY_EPSILON_M:
                                record_cutoff('distance_limit')
                            else:
                                record_cutoff('hop_limit')
                                found_cut = True
                                break
                    if found_cut:
                        break
                break

            next_candidates: List[Tuple[float, int, int, float]] = []
            # Discover neighbors from current frontier (mark visited on first discovery for shortest-path BFS).
            for parent_id in frontier:
                p_lat, p_lon = eligible_locs[parent_id]
                local_matches: List[Tuple[float, int, float]] = []
                for dev_id, (c_lat, c_lon) in eligible_locs.items():
                    if dev_id in visited:
                        continue
                    step_dist_m = _distance_meters(p_lat, p_lon, c_lat, c_lon)
                    if step_dist_m <= hop_radius_m + BOUNDARY_EPSILON_M:
                        orig_dist_m = origin_distances_m[dev_id]
                        if orig_dist_m > max_origin_distance_m + BOUNDARY_EPSILON_M:
                            record_cutoff('distance_limit')
                            continue
                        local_matches.append((step_dist_m, dev_id, orig_dist_m))

                local_matches.sort(key=lambda item: (item[0], item[1]))
                for step_dist_m, dev_id, orig_dist_m in local_matches:
                    if dev_id in visited:
                        continue
                    visited.add(dev_id)
                    next_candidates.append((step_dist_m, dev_id, parent_id, orig_dist_m))

            next_frontier: List[int] = list(existing_by_hop.get(next_hop, []))
            for step_dist_m, dev_id, parent_id, orig_dist_m in next_candidates:
                if total_count >= max_recipients:
                    record_cutoff('recipient_limit')
                    break
                new_deliveries.append(
                    DisasterDelivery(
                        event=event,
                        device_id=dev_id,
                        hop_number=next_hop,
                        via_device_id=parent_id,
                        distance_m=step_dist_m,
                        origin_distance_m=orig_dist_m,
                        status=DisasterDelivery.Status.QUEUED,
                    )
                )
                total_count += 1
                hops_reached = max(hops_reached, next_hop)
                next_frontier.append(dev_id)

            frontier = sorted(set(next_frontier))
            current_hop = next_hop

        created_count = 0
        if new_deliveries:
            created_objs = DisasterDelivery.objects.bulk_create(
                new_deliveries,
                ignore_conflicts=True,
            )
            created_count = len(created_objs)

        actual_total = DisasterDelivery.objects.filter(event=event).count()
        truncated = bool(cutoff_reasons)

        event.hop_limit = max_hops
        event.recipient_limit = max_recipients
        event.origin_distance_limit_km = max_origin_distance_km
        event.hop_radius_m = hop_radius_m
        event.propagation_truncated = truncated
        event.propagation_cutoff_reasons = cutoff_reasons
        event.last_propagated_at = now
        event.save(
            update_fields=[
                'hop_limit',
                'recipient_limit',
                'origin_distance_limit_km',
                'hop_radius_m',
                'propagation_truncated',
                'propagation_cutoff_reasons',
                'last_propagated_at',
                'updated_at',
            ]
        )

        logger.info(
            'Propagated disaster event %s: created=%d total=%d hops=%d truncated=%s reasons=%s',
            event.id,
            created_count,
            actual_total,
            hops_reached,
            truncated,
            cutoff_reasons,
        )

        return PropagationResult(
            event_id=str(event.id),
            eligible=True,
            created_count=created_count,
            total_deliveries=actual_total,
            hops_reached=hops_reached,
            truncated=truncated,
            cutoff_reasons=cutoff_reasons,
        )


def propagate_disaster_event(event: DisasterEvent, now=None) -> PropagationResult:
    """
    Run BFS 500 m multi-hop propagation for an approved, unexpired citizen event.
    Retries briefly if SQLite reports a transient write-lock contention during concurrent calls.
    """
    effective_now = now or timezone.now()
    attempts = 0
    while True:
        try:
            return _run_propagation_tx(event.id, effective_now)
        except OperationalError as exc:
            if 'locked' in str(exc).lower() and attempts < 5:
                attempts += 1
                time.sleep(0.05 * attempts)
                continue
            raise
