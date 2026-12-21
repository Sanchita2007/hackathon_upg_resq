from django.contrib import admin
from .models import DeviceLocation, DisasterEvent, DisasterDelivery


@admin.register(DeviceLocation)
class DeviceLocationAdmin(admin.ModelAdmin):
    list_display = ('id', 'device_id', 'accuracy', 'district_code', 'captured_at', 'updated_at')
    list_filter = ('district_code', 'captured_at')
    search_fields = ('device__id', 'district_code')
    readonly_fields = ('created_at', 'updated_at')


@admin.register(DisasterEvent)
class DisasterEventAdmin(admin.ModelAdmin):
    list_display = (
        'id',
        'disaster_type',
        'source',
        'verification_status',
        'approval_status',
        'reported_at',
        'expires_at',
        'propagation_truncated',
    )
    list_filter = ('source', 'verification_status', 'approval_status', 'propagation_truncated')
    search_fields = ('id', 'disaster_type', 'location_name', 'description')
    readonly_fields = ('id', 'created_at', 'updated_at', 'last_propagated_at')


@admin.register(DisasterDelivery)
class DisasterDeliveryAdmin(admin.ModelAdmin):
    list_display = (
        'id',
        'event_id',
        'device_id',
        'via_device_id',
        'hop_number',
        'distance_m',
        'status',
        'attempts',
        'next_retry_at',
    )
    list_filter = ('status', 'hop_number')
    search_fields = ('event__id', 'device__id')
    readonly_fields = ('queued_at', 'updated_at')
