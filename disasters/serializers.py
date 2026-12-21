from datetime import timedelta
import math
from django.utils import timezone
from rest_framework import serializers

from accounts.models import Device
from .models import DeviceLocation, DisasterDelivery, DisasterEvent


def _validate_finite_range(value, min_val, max_val, label):
    if value is None or not math.isfinite(value):
        raise serializers.ValidationError(f'{label} must be a finite number.')
    if value < min_val or value > max_val:
        raise serializers.ValidationError(f'{label} must be between {min_val} and {max_val}.')
    return value


class DeviceLocationUpdateSerializer(serializers.Serializer):
    device_id = serializers.IntegerField(required=False)
    latitude = serializers.FloatField()
    longitude = serializers.FloatField()
    accuracy = serializers.FloatField()
    captured_at = serializers.DateTimeField(required=False)
    district_code = serializers.CharField(
        required=False,
        allow_blank=True,
        max_length=64,
        default='',
    )

    def validate_latitude(self, value):
        return _validate_finite_range(value, -90.0, 90.0, 'Latitude')

    def validate_longitude(self, value):
        return _validate_finite_range(value, -180.0, 180.0, 'Longitude')

    def validate_accuracy(self, value):
        if value is None or not math.isfinite(value) or value < 0:
            raise serializers.ValidationError('Accuracy must be a finite non-negative number (meters).')
        if value > 100000:
            raise serializers.ValidationError('Accuracy cannot exceed 100000 meters.')
        return value

    def validate_captured_at(self, value):
        if value > timezone.now() + timedelta(minutes=5):
            raise serializers.ValidationError('captured_at cannot be more than 5 minutes in the future.')
        return value

    def validate_district_code(self, value):
        return value.strip()


class DeviceLocationResponseSerializer(serializers.ModelSerializer):
    device_id = serializers.IntegerField(read_only=True)

    class Meta:
        model = DeviceLocation
        fields = (
            'device_id',
            'latitude',
            'longitude',
            'accuracy',
            'captured_at',
            'district_code',
            'updated_at',
        )
        read_only_fields = fields


class DisasterReportCreateSerializer(serializers.Serializer):
    """Serializer for citizen disaster reporting. Ignores any client-supplied status fields."""

    disaster_type = serializers.CharField(max_length=64)
    description = serializers.CharField(required=False, allow_blank=True, max_length=2000, default='')
    origin_latitude = serializers.FloatField()
    origin_longitude = serializers.FloatField()
    location_name = serializers.CharField(required=False, allow_blank=True, max_length=255, default='')
    floor = serializers.CharField(required=False, allow_blank=True, max_length=50, default='')
    occurred_at = serializers.DateTimeField(required=False)
    reporting_device_id = serializers.IntegerField(required=False, allow_null=True)

    def validate_disaster_type(self, value):
        cleaned = value.strip()
        if not cleaned:
            raise serializers.ValidationError('disaster_type cannot be empty.')
        return cleaned

    def validate_description(self, value):
        return value.strip()

    def validate_location_name(self, value):
        return value.strip()

    def validate_floor(self, value):
        return value.strip()

    def validate_origin_latitude(self, value):
        return _validate_finite_range(value, -90.0, 90.0, 'origin_latitude')

    def validate_origin_longitude(self, value):
        return _validate_finite_range(value, -180.0, 180.0, 'origin_longitude')

    def validate_occurred_at(self, value):
        if value > timezone.now() + timedelta(minutes=5):
            raise serializers.ValidationError('occurred_at cannot be more than 5 minutes in the future.')
        return value


class OfficialDisasterCreateSerializer(serializers.Serializer):
    """Serializer for coordinator-issued official alerts (coordinates optional for area alerts)."""

    disaster_type = serializers.CharField(max_length=64)
    description = serializers.CharField(required=False, allow_blank=True, max_length=2000, default='')
    guidance = serializers.CharField(required=False, allow_blank=True, max_length=2000, default='')
    origin_latitude = serializers.FloatField(required=False, allow_null=True)
    origin_longitude = serializers.FloatField(required=False, allow_null=True)
    location_name = serializers.CharField(required=False, allow_blank=True, max_length=255, default='')
    floor = serializers.CharField(required=False, allow_blank=True, max_length=50, default='')
    occurred_at = serializers.DateTimeField(required=False)
    expires_at = serializers.DateTimeField(required=False)
    expiry_minutes = serializers.IntegerField(required=False, min_value=1, max_value=10080)

    def validate_disaster_type(self, value):
        cleaned = value.strip()
        if not cleaned:
            raise serializers.ValidationError('disaster_type cannot be empty.')
        return cleaned

    def validate_origin_latitude(self, value):
        if value is None:
            return None
        return _validate_finite_range(value, -90.0, 90.0, 'origin_latitude')

    def validate_origin_longitude(self, value):
        if value is None:
            return None
        return _validate_finite_range(value, -180.0, 180.0, 'origin_longitude')

    def validate(self, attrs):
        lat = attrs.get('origin_latitude')
        lon = attrs.get('origin_longitude')
        if (lat is None) != (lon is None):
            raise serializers.ValidationError(
                'origin_latitude and origin_longitude must either both be provided or both omitted.'
            )
        if 'expires_at' in attrs and 'expiry_minutes' in attrs:
            raise serializers.ValidationError('Provide either expires_at or expiry_minutes, not both.')
        if 'expires_at' in attrs and attrs['expires_at'] <= timezone.now():
            raise serializers.ValidationError({'expires_at': 'expires_at must be in the future.'})
        return attrs


class DisasterApproveSerializer(serializers.Serializer):
    guidance = serializers.CharField(required=False, allow_blank=True, max_length=2000)
    expires_at = serializers.DateTimeField(required=False)
    expiry_minutes = serializers.IntegerField(required=False, min_value=1, max_value=10080)

    def validate_guidance(self, value):
        return value.strip()

    def validate(self, attrs):
        if 'expires_at' in attrs and 'expiry_minutes' in attrs:
            raise serializers.ValidationError('Provide either expires_at or expiry_minutes, not both.')
        if 'expires_at' in attrs and attrs['expires_at'] <= timezone.now():
            raise serializers.ValidationError({'expires_at': 'expires_at must be in the future.'})
        return attrs


class DisasterRejectOrWithdrawSerializer(serializers.Serializer):
    reason = serializers.CharField(required=False, allow_blank=True, max_length=500, default='')

    def validate_reason(self, value):
        return value.strip()


class DisasterEventSerializer(serializers.ModelSerializer):
    is_expired = serializers.SerializerMethodField()
    is_withdrawn = serializers.BooleanField(read_only=True)
    guidance_author_name = serializers.SerializerMethodField()

    class Meta:
        model = DisasterEvent
        fields = (
            'id',
            'source',
            'verification_status',
            'approval_status',
            'disaster_type',
            'description',
            'guidance',
            'guidance_author',
            'guidance_author_name',
            'guidance_updated_at',
            'origin_latitude',
            'origin_longitude',
            'location_name',
            'floor',
            'occurred_at',
            'reported_at',
            'expires_at',
            'is_expired',
            'is_withdrawn',
            'withdrawn_at',
            'withdrawal_reason',
            'reporter',
            'approver',
            'approved_at',
            'hop_limit',
            'recipient_limit',
            'origin_distance_limit_km',
            'hop_radius_m',
            'propagation_truncated',
            'propagation_cutoff_reasons',
            'last_propagated_at',
        )
        read_only_fields = fields

    def get_is_expired(self, obj) -> bool:
        return obj.is_expired()

    def get_guidance_author_name(self, obj):
        return obj.guidance_author.full_name if obj.guidance_author else None


class DisasterDeliverySerializer(serializers.ModelSerializer):
    """Coordinator-only delivery view. Never exposes push tokens or user coordinates."""

    device_platform = serializers.CharField(source='device.platform', read_only=True)

    class Meta:
        model = DisasterDelivery
        fields = (
            'id',
            'event_id',
            'device_id',
            'device_platform',
            'via_device_id',
            'hop_number',
            'distance_m',
            'origin_distance_m',
            'status',
            'attempts',
            'next_retry_at',
            'last_error',
            'queued_at',
            'sending_started_at',
            'sent_at',
            'completed_at',
            'updated_at',
        )
        read_only_fields = fields
