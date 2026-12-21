from django.db import migrations
from django.utils import timezone


MAIN_BEACON_ID = 'ab907856-3412-3412-3412-341278563412'
FALLBACK_BEACON_ID = '550e8400-e29b-41d4-a716-446655441111'


def _upsert_beacon(Beacon, beacon_id, defaults):
    beacon = Beacon.objects.filter(beacon_id=beacon_id).first()
    if beacon is None:
        beacon = Beacon.objects.filter(
            major=defaults['major'],
            minor=defaults['minor'],
        ).first()
    if beacon is None:
        return Beacon.objects.create(beacon_id=beacon_id, **defaults)

    beacon.beacon_id = beacon_id
    for field, value in defaults.items():
        setattr(beacon, field, value)
    beacon.save()
    return beacon


def seed_defaults(apps, schema_editor):
    Beacon = apps.get_model('incidents', 'Beacon')
    BeaconProximity = apps.get_model('incidents', 'BeaconProximity')
    PhysicalDevice = apps.get_model('incidents', 'PhysicalDevice')
    GuardProfile = apps.get_model('security', 'GuardProfile')
    User = apps.get_model('accounts', 'User')
    Group = apps.get_model('auth', 'Group')

    main_beacon = _upsert_beacon(
        Beacon,
        MAIN_BEACON_ID,
        {
            'uuid': MAIN_BEACON_ID,
            'major': 12,
            'minor': 1,
            'location_name': 'LAB 7, Washroom Side',
            'building': 'Old building, Thakur Polytechnic',
            'floor': 2,
            'latitude': 19.214006546962416,
            'longitude': 72.86485941208093,
            'is_active': True,
        },
    )

    fallback_beacon = _upsert_beacon(
        Beacon,
        FALLBACK_BEACON_ID,
        {
            'uuid': FALLBACK_BEACON_ID,
            'major': 5,
            'minor': 1,
            'location_name': 'Fallback Campus Zone',
            'building': 'Main Campus',
            'floor': 1,
            'latitude': 19.214006546962416,
            'longitude': 72.86485941208093,
            'is_active': True,
        },
    )

    BeaconProximity.objects.get_or_create(
        from_beacon=main_beacon,
        to_beacon=fallback_beacon,
        defaults={'priority': 1},
    )
    BeaconProximity.objects.get_or_create(
        from_beacon=fallback_beacon,
        to_beacon=main_beacon,
        defaults={'priority': 1},
    )

    devices = [
        ('ESP32-001', 'PANIC_BUTTON', 'ESP32 Panic Button - Lab 7'),
        ('AI-AUDIO-001', 'AI_AUDIO', 'Generic H2 (Embedded)'),
        ('AI-VISION-001', 'AI_VISION', 'CCTV CAMERA Rudra'),
    ]
    for device_id, device_type, name in devices:
        PhysicalDevice.objects.update_or_create(
            device_id=device_id,
            defaults={
                'device_type': device_type,
                'beacon': main_beacon,
                'name': name,
                'is_active': True,
            },
        )

    now = timezone.now()
    for guard_email in ('guard@gmail.com', 'teacher@gmail.com'):
        guard_user = User.objects.filter(email=guard_email).first()
        if guard_user:
            profile, _ = GuardProfile.objects.get_or_create(
                user=guard_user,
                defaults={
                    'is_active': True,
                    'is_available': True,
                    'current_beacon': main_beacon,
                    'last_beacon_update': now,
                    'last_active_at': now,
                },
            )
            if profile.current_beacon is None:
                profile.current_beacon = main_beacon
                profile.last_beacon_update = now
                profile.is_active = True
                profile.is_available = True
                profile.save()

    coord_group, _ = Group.objects.get_or_create(name='disaster_coordinator')
    admin_user = User.objects.filter(email='admin@gmail.com').first()
    if admin_user:
        admin_user.groups.add(coord_group)


def unseed_defaults(apps, schema_editor):
    pass


class Migration(migrations.Migration):

    dependencies = [
        ('incidents', '0013_incident_buzzer_last_updated_incident_buzzer_status'),
        ('accounts', '0007_seed_test_users'),
        ('security', '0008_add_one_active_assignment_per_guard'),
        ('auth', '0012_alter_user_first_name_max_length'),
    ]

    operations = [
        migrations.RunPython(seed_defaults, unseed_defaults),
    ]
