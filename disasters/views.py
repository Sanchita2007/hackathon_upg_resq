from datetime import timedelta
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework import status, viewsets
from rest_framework.authentication import TokenAuthentication
from rest_framework.decorators import action, api_view, authentication_classes, permission_classes
from rest_framework.exceptions import PermissionDenied, Throttled
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response

from accounts.models import Device
from . import conf, sachet
from .models import DeviceLocation, DisasterDelivery, DisasterEvent
from .permissions import IsDisasterCoordinator, is_disaster_coordinator
from .propagation import propagate_disaster_event
from .serializers import (
    DeviceLocationResponseSerializer,
    DeviceLocationUpdateSerializer,
    DisasterApproveSerializer,
    DisasterDeliverySerializer,
    DisasterEventSerializer,
    DisasterRejectOrWithdrawSerializer,
    DisasterReportCreateSerializer,
    OfficialDisasterCreateSerializer,
)


@api_view(['GET'])
@authentication_classes([])
@permission_classes([AllowAny])
def sachet_alerts(request):
    """
    Official NDMA SACHET alerts for one location. Public data, so no login is needed.
    GET /api/disasters/sachet/?lat=19.07&lng=72.88&state=Maharashtra&places=Mumbai
    """
    try:
        latitude = float(request.query_params['lat'])
        longitude = float(request.query_params['lng'])
    except (KeyError, ValueError):
        latitude = longitude = None
    if latitude is None or not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
        return Response(
            {'detail': 'Valid lat and lng are required.'},
            status=status.HTTP_400_BAD_REQUEST,
        )
    state = request.query_params.get('state', '')[:60]
    sachet.ensure_fresh(state)
    places = request.query_params.get('places', '')[:300].split(',')
    return Response(sachet.alerts_for(latitude, longitude, places, state))


@api_view(['POST', 'PUT', 'PATCH'])
@authentication_classes([TokenAuthentication])
@permission_classes([IsAuthenticated])
def update_device_location(request, device_id=None):
    """
    Update latest location for a device owned by the authenticated user.
    Accepts device_id either in URL path or in request payload.
    Never exposes push tokens or other users' locations.
    """
    serializer = DeviceLocationUpdateSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)

    target_device_id = device_id if device_id is not None else serializer.validated_data.get('device_id')
    if target_device_id is None:
        return Response(
            {'device_id': ['This field is required.']},
            status=status.HTTP_400_BAD_REQUEST,
        )

    device = Device.objects.filter(id=target_device_id).first()
    if device is None:
        return Response(
            {'detail': 'Device not found.'},
            status=status.HTTP_404_NOT_FOUND,
        )
    if device.user_id != request.user.id:
        return Response(
            {'detail': 'You do not own this device.'},
            status=status.HTTP_403_FORBIDDEN,
        )

    captured_at = serializer.validated_data.get('captured_at') or timezone.now()
    location, _ = DeviceLocation.objects.update_or_create(
        device=device,
        defaults={
            'latitude': serializer.validated_data['latitude'],
            'longitude': serializer.validated_data['longitude'],
            'accuracy': serializer.validated_data['accuracy'],
            'captured_at': captured_at,
            'district_code': serializer.validated_data.get('district_code', ''),
        },
    )

    return Response(
        DeviceLocationResponseSerializer(location).data,
        status=status.HTTP_200_OK,
    )


def _enforce_report_rate_limit(user, now) -> None:
    limit_count = conf.get_report_rate_limit_count()
    window_seconds = conf.get_report_rate_limit_window_seconds()
    if limit_count <= 0 or window_seconds <= 0:
        return
    cutoff = now - timedelta(seconds=window_seconds)
    recent_count = DisasterEvent.objects.filter(
        reporter=user,
        source=DisasterEvent.Source.CITIZEN,
        reported_at__gte=cutoff,
    ).count()
    if recent_count >= limit_count:
        raise Throttled(
            wait=window_seconds,
            detail='Disaster report rate limit exceeded. Please wait before reporting again.',
        )


def _propagation_payload(result) -> dict:
    return {
        'eligible': result.eligible,
        'created_count': result.created_count,
        'total_deliveries': result.total_deliveries,
        'hops_reached': result.hops_reached,
        'truncated': result.truncated,
        'cutoff_reasons': result.cutoff_reasons,
        'skipped_reason': result.skipped_reason,
    }


class DisasterEventViewSet(viewsets.GenericViewSet):
    """
    Disaster event reporting, visibility, coordinator review, propagation, and delivery views.
    """

    authentication_classes = [TokenAuthentication]
    permission_classes = [IsAuthenticated]
    serializer_class = DisasterEventSerializer
    lookup_field = 'id'

    def get_queryset(self):
        user = self.request.user
        base_qs = DisasterEvent.objects.select_related('reporter', 'approver', 'guidance_author')
        if is_disaster_coordinator(user):
            return base_qs
        return base_qs.filter(
            (
                Q(approval_status=DisasterEvent.ApprovalStatus.APPROVED)
                & Q(withdrawn_at__isnull=True)
            )
            | (
                Q(source=DisasterEvent.Source.OFFICIAL)
                & Q(withdrawn_at__isnull=True)
            )
            | Q(reporter=user)
        )

    def list(self, request):
        queryset = self.get_queryset()
        page = self.paginate_queryset(queryset)
        if page is not None:
            serializer = self.get_serializer(page, many=True)
            return self.get_paginated_response(serializer.data)
        serializer = self.get_serializer(queryset, many=True)
        return Response(serializer.data, status=status.HTTP_200_OK)

    def retrieve(self, request, id=None):
        event = self.get_object()
        serializer = self.get_serializer(event)
        return Response(serializer.data, status=status.HTTP_200_OK)

    def create(self, request):
        """
        Citizen disaster report.
        Always starts pending + unverified and expires in 60 minutes.
        Client-supplied status/source/expiry/guidance fields are ignored.
        """
        now = timezone.now()
        _enforce_report_rate_limit(request.user, now)

        serializer = DisasterReportCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        reporting_device = None
        reporting_device_id = data.get('reporting_device_id')
        if reporting_device_id is not None:
            reporting_device = Device.objects.filter(id=reporting_device_id).first()
            if reporting_device is None:
                return Response(
                    {'reporting_device_id': ['Reporting device not found.']},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if reporting_device.user_id != request.user.id:
                raise PermissionDenied('You do not own the specified reporting device.')

        expiry_minutes = conf.get_report_expiry_minutes()
        event = DisasterEvent.objects.create(
            source=DisasterEvent.Source.CITIZEN,
            verification_status=DisasterEvent.VerificationStatus.UNVERIFIED,
            approval_status=DisasterEvent.ApprovalStatus.PENDING,
            disaster_type=data['disaster_type'],
            description=data.get('description', ''),
            guidance='',
            guidance_author=None,
            origin_latitude=data['origin_latitude'],
            origin_longitude=data['origin_longitude'],
            location_name=data.get('location_name', ''),
            floor=data.get('floor', ''),
            occurred_at=data.get('occurred_at') or now,
            reported_at=now,
            expires_at=now + timedelta(minutes=expiry_minutes),
            reporter=request.user,
            reporting_device=reporting_device,
            hop_limit=conf.get_max_hops(),
            recipient_limit=conf.get_max_recipients(),
            origin_distance_limit_km=conf.get_max_origin_distance_km(),
            hop_radius_m=conf.get_hop_radius_m(),
        )

        return Response(
            DisasterEventSerializer(event).data,
            status=status.HTTP_201_CREATED,
        )

    @action(
        detail=False,
        methods=['post'],
        url_path='official',
        permission_classes=[IsAuthenticated, IsDisasterCoordinator],
    )
    def create_official(self, request):
        """Coordinator-only creation of official alerts (coordinates optional for area alerts)."""
        now = timezone.now()
        serializer = OfficialDisasterCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        if 'expires_at' in data:
            expires_at = data['expires_at']
        elif 'expiry_minutes' in data:
            expires_at = now + timedelta(minutes=data['expiry_minutes'])
        else:
            expires_at = now + timedelta(minutes=conf.get_report_expiry_minutes())

        guidance = data.get('guidance', '').strip()
        event = DisasterEvent.objects.create(
            source=DisasterEvent.Source.OFFICIAL,
            verification_status=DisasterEvent.VerificationStatus.OFFICIAL,
            approval_status=DisasterEvent.ApprovalStatus.APPROVED,
            disaster_type=data['disaster_type'],
            description=data.get('description', '').strip(),
            guidance=guidance,
            guidance_author=request.user if guidance else None,
            guidance_updated_at=now if guidance else None,
            origin_latitude=data.get('origin_latitude'),
            origin_longitude=data.get('origin_longitude'),
            location_name=data.get('location_name', '').strip(),
            floor=data.get('floor', '').strip(),
            occurred_at=data.get('occurred_at') or now,
            reported_at=now,
            expires_at=expires_at,
            reporter=request.user,
            approver=request.user,
            approved_at=now,
            hop_limit=conf.get_max_hops(),
            recipient_limit=conf.get_max_recipients(),
            origin_distance_limit_km=conf.get_max_origin_distance_km(),
            hop_radius_m=conf.get_hop_radius_m(),
        )

        return Response(
            DisasterEventSerializer(event).data,
            status=status.HTTP_201_CREATED,
        )

    @action(
        detail=True,
        methods=['post'],
        permission_classes=[IsAuthenticated, IsDisasterCoordinator],
    )
    def approve(self, request, id=None):
        """
        Coordinator-only approval with optional guidance and expiry.
        Queues propagation deliveries for eligible citizen events without calling push providers.
        Never changes original location, floor, or occurrence/report times.
        """
        event = self.get_object()
        serializer = DisasterApproveSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        now = timezone.now()
        if event.is_withdrawn or event.approval_status == DisasterEvent.ApprovalStatus.REJECTED:
            return Response(
                {'detail': 'Rejected or withdrawn events cannot be approved.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        new_expires_at = event.expires_at
        if 'expires_at' in data:
            new_expires_at = data['expires_at']
        elif 'expiry_minutes' in data:
            new_expires_at = now + timedelta(minutes=data['expiry_minutes'])

        if new_expires_at <= now:
            return Response(
                {'detail': 'Cannot approve an expired event without providing a future expiry.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        with transaction.atomic():
            event = DisasterEvent.objects.select_for_update().get(id=event.id)
            event.approval_status = DisasterEvent.ApprovalStatus.APPROVED
            if (
                event.source == DisasterEvent.Source.CITIZEN
                and event.verification_status == DisasterEvent.VerificationStatus.UNVERIFIED
            ):
                event.verification_status = DisasterEvent.VerificationStatus.CORROBORATED
            event.approver = request.user
            event.approved_at = now
            event.expires_at = new_expires_at

            update_fields = [
                'approval_status',
                'verification_status',
                'approver',
                'approved_at',
                'expires_at',
                'updated_at',
            ]
            if 'guidance' in data:
                event.guidance = data['guidance']
                event.guidance_author = request.user
                event.guidance_updated_at = now
                update_fields.extend(['guidance', 'guidance_author', 'guidance_updated_at'])

            event.save(update_fields=update_fields)

        prop_result = propagate_disaster_event(event, now=now)
        event.refresh_from_db()
        return Response(
            {
                'event': DisasterEventSerializer(event).data,
                'propagation': _propagation_payload(prop_result),
            },
            status=status.HTTP_200_OK,
        )

    @action(
        detail=True,
        methods=['post'],
        permission_classes=[IsAuthenticated, IsDisasterCoordinator],
    )
    def reject(self, request, id=None):
        """Coordinator-only rejection of an event."""
        event = self.get_object()
        serializer = DisasterRejectOrWithdrawSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        now = timezone.now()

        if event.is_withdrawn:
            return Response(
                {'detail': 'Event has already been withdrawn.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        with transaction.atomic():
            event = DisasterEvent.objects.select_for_update().get(id=event.id)
            event.approval_status = DisasterEvent.ApprovalStatus.REJECTED
            event.verification_status = DisasterEvent.VerificationStatus.REJECTED
            event.approver = request.user
            event.approved_at = now
            reason = serializer.validated_data.get('reason', '')
            if reason:
                event.withdrawal_reason = reason
            event.save(
                update_fields=[
                    'approval_status',
                    'verification_status',
                    'approver',
                    'approved_at',
                    'withdrawal_reason',
                    'updated_at',
                ]
            )
            DisasterDelivery.objects.filter(
                event=event,
                status=DisasterDelivery.Status.QUEUED,
            ).update(
                status=DisasterDelivery.Status.SKIPPED,
                next_retry_at=None,
                last_error='Event rejected',
                completed_at=now,
                updated_at=now,
            )

        return Response(DisasterEventSerializer(event).data, status=status.HTTP_200_OK)

    @action(
        detail=True,
        methods=['post'],
        permission_classes=[IsAuthenticated, IsDisasterCoordinator],
    )
    def withdraw(self, request, id=None):
        """Coordinator-only withdrawal of an event; marks pending deliveries as skipped."""
        event = self.get_object()
        serializer = DisasterRejectOrWithdrawSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        now = timezone.now()

        with transaction.atomic():
            event = DisasterEvent.objects.select_for_update().get(id=event.id)
            event.approval_status = DisasterEvent.ApprovalStatus.REJECTED
            event.withdrawn_at = now
            event.withdrawn_by = request.user
            reason = serializer.validated_data.get('reason', '')
            if reason:
                event.withdrawal_reason = reason
            event.save(
                update_fields=[
                    'approval_status',
                    'withdrawn_at',
                    'withdrawn_by',
                    'withdrawal_reason',
                    'updated_at',
                ]
            )
            DisasterDelivery.objects.filter(
                event=event,
                status=DisasterDelivery.Status.QUEUED,
            ).update(
                status=DisasterDelivery.Status.SKIPPED,
                next_retry_at=None,
                last_error='Event withdrawn',
                completed_at=now,
                updated_at=now,
            )

        return Response(DisasterEventSerializer(event).data, status=status.HTTP_200_OK)

    @action(
        detail=True,
        methods=['post'],
        url_path='propagate',
        permission_classes=[IsAuthenticated, IsDisasterCoordinator],
    )
    def rerun_propagation(self, request, id=None):
        """Coordinator-only propagation rerun; adds only new eligible devices."""
        event = self.get_object()
        prop_result = propagate_disaster_event(event)
        if not prop_result.eligible:
            return Response(
                {
                    'detail': prop_result.skipped_reason,
                    'propagation': _propagation_payload(prop_result),
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        event.refresh_from_db()
        return Response(
            {
                'event': DisasterEventSerializer(event).data,
                'propagation': _propagation_payload(prop_result),
            },
            status=status.HTTP_200_OK,
        )

    @action(
        detail=True,
        methods=['get'],
        permission_classes=[IsAuthenticated, IsDisasterCoordinator],
    )
    def deliveries(self, request, id=None):
        """Coordinator-only delivery audit list (no push tokens or recipient locations)."""
        event = self.get_object()
        qs = DisasterDelivery.objects.select_related('device').filter(event=event).order_by(
            'hop_number', 'distance_m', 'id'
        )
        page = self.paginate_queryset(qs)
        if page is not None:
            serializer = DisasterDeliverySerializer(page, many=True)
            return self.get_paginated_response(serializer.data)
        serializer = DisasterDeliverySerializer(qs, many=True)
        return Response(serializer.data, status=status.HTTP_200_OK)
