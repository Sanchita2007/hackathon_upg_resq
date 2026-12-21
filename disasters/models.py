import uuid
from django.conf import settings
from django.db import models
from django.utils import timezone


class DeviceLocation(models.Model):
    """Latest reported location per registered device."""

    device = models.OneToOneField(
        'accounts.Device',
        on_delete=models.CASCADE,
        related_name='location',
    )
    latitude = models.FloatField()
    longitude = models.FloatField()
    accuracy = models.FloatField(help_text='Horizontal accuracy in meters')
    captured_at = models.DateTimeField(db_index=True)
    district_code = models.CharField(max_length=64, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'disasters_device_location'
        ordering = ['-captured_at']
        indexes = [
            models.Index(fields=['captured_at']),
            models.Index(fields=['district_code']),
        ]

    def __str__(self):
        return f"Device {self.device_id} location at {self.captured_at}"


class DisasterEvent(models.Model):
    """Persistent disaster event separate from beacon-based Incidents."""

    class Source(models.TextChoices):
        CITIZEN = 'citizen', 'Citizen'
        OFFICIAL = 'official', 'Official'

    class VerificationStatus(models.TextChoices):
        UNVERIFIED = 'unverified', 'Unverified'
        CORROBORATED = 'corroborated', 'Corroborated'
        OFFICIAL = 'official', 'Official'
        REJECTED = 'rejected', 'Rejected'

    class ApprovalStatus(models.TextChoices):
        PENDING = 'pending', 'Pending'
        APPROVED = 'approved', 'Approved'
        REJECTED = 'rejected', 'Rejected'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    source = models.CharField(
        max_length=20,
        choices=Source.choices,
        default=Source.CITIZEN,
        db_index=True,
    )
    verification_status = models.CharField(
        max_length=20,
        choices=VerificationStatus.choices,
        default=VerificationStatus.UNVERIFIED,
        db_index=True,
    )
    approval_status = models.CharField(
        max_length=20,
        choices=ApprovalStatus.choices,
        default=ApprovalStatus.PENDING,
        db_index=True,
    )
    disaster_type = models.CharField(max_length=64, db_index=True)
    description = models.TextField(blank=True, default='')
    guidance = models.TextField(blank=True, default='')
    guidance_author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='authored_disaster_guidance',
    )
    guidance_updated_at = models.DateTimeField(null=True, blank=True)

    # Empty for official area alerts; required for citizen reports.
    origin_latitude = models.FloatField(null=True, blank=True)
    origin_longitude = models.FloatField(null=True, blank=True)
    location_name = models.CharField(max_length=255, blank=True, default='')
    floor = models.CharField(max_length=50, blank=True, default='')

    occurred_at = models.DateTimeField(default=timezone.now)
    reported_at = models.DateTimeField(default=timezone.now, db_index=True)
    expires_at = models.DateTimeField(db_index=True)

    reporter = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='reported_disasters',
    )
    reporting_device = models.ForeignKey(
        'accounts.Device',
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='reported_disasters',
    )
    approver = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='approved_disasters',
    )
    approved_at = models.DateTimeField(null=True, blank=True)

    withdrawn_at = models.DateTimeField(null=True, blank=True, db_index=True)
    withdrawn_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='withdrawn_disasters',
    )
    withdrawal_reason = models.TextField(blank=True, default='')

    # Propagation limits snapshot & cutoff recording.
    hop_limit = models.PositiveIntegerField(default=10)
    recipient_limit = models.PositiveIntegerField(default=500)
    origin_distance_limit_km = models.FloatField(default=5.0)
    hop_radius_m = models.FloatField(default=500.0)
    propagation_truncated = models.BooleanField(default=False)
    propagation_cutoff_reasons = models.JSONField(default=list, blank=True)
    last_propagated_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'disasters_event'
        ordering = ['-reported_at']
        indexes = [
            models.Index(fields=['approval_status', 'source', '-reported_at']),
            models.Index(fields=['reporter', '-reported_at']),
            models.Index(fields=['expires_at']),
        ]

    def __str__(self):
        return f"[{self.source}/{self.approval_status}] {self.disaster_type} ({str(self.id)[:8]})"

    @property
    def is_withdrawn(self) -> bool:
        return self.withdrawn_at is not None

    def is_expired(self, at_time=None) -> bool:
        now = at_time or timezone.now()
        return self.expires_at <= now


class DisasterDelivery(models.Model):
    """Per-device multi-hop relay delivery state for a disaster event."""

    class Status(models.TextChoices):
        QUEUED = 'queued', 'Queued'
        SENDING = 'sending', 'Sending'
        PROVIDER_ACCEPTED = 'provider_accepted', 'Provider Accepted'
        FAILED = 'failed', 'Failed'
        SKIPPED = 'skipped', 'Skipped'

    event = models.ForeignKey(
        DisasterEvent,
        on_delete=models.CASCADE,
        related_name='deliveries',
    )
    device = models.ForeignKey(
        'accounts.Device',
        on_delete=models.CASCADE,
        related_name='disaster_deliveries',
    )
    hop_number = models.PositiveIntegerField()
    via_device = models.ForeignKey(
        'accounts.Device',
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='relayed_disaster_deliveries',
    )
    distance_m = models.FloatField(
        help_text='Distance in meters from via_device (or event origin for hop 1)'
    )
    origin_distance_m = models.FloatField(
        help_text='Distance in meters from event origin coordinates'
    )
    status = models.CharField(
        max_length=24,
        choices=Status.choices,
        default=Status.QUEUED,
        db_index=True,
    )
    attempts = models.PositiveIntegerField(default=0)
    next_retry_at = models.DateTimeField(null=True, blank=True, db_index=True)
    last_error = models.TextField(blank=True, default='')

    queued_at = models.DateTimeField(auto_now_add=True)
    sending_started_at = models.DateTimeField(null=True, blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'disasters_delivery'
        ordering = ['hop_number', 'distance_m', 'id']
        constraints = [
            models.UniqueConstraint(
                fields=['event', 'device'],
                name='unique_disaster_delivery_event_device',
            )
        ]
        indexes = [
            models.Index(fields=['status', 'next_retry_at']),
            models.Index(fields=['event', 'hop_number']),
            models.Index(fields=['status', 'sending_started_at']),
        ]

    def __str__(self):
        return f"Delivery {self.id} event={str(self.event_id)[:8]} device={self.device_id} hop={self.hop_number} ({self.status})"
