from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone
from rest_framework.authtoken.models import Token

from accounts.models import Device
from disasters.models import DeviceLocation
from disasters.permissions import COORDINATOR_GROUP_NAME
from security.utils import haversine_distance

User = get_user_model()


class Command(BaseCommand):
    help = 'Debug-only command that seeds a coordinator, reporter, and devices A-G with fresh locations.'

    def handle(self, *args, **options):
        if not settings.DEBUG:
            raise CommandError('seed_disaster_demo can only run when DEBUG=True.')

        now = timezone.now()
        coord_group, _ = Group.objects.get_or_create(name=COORDINATOR_GROUP_NAME)

        coordinator, created = User.objects.get_or_create(
            email='coordinator@resq.local',
            defaults={
                'full_name': 'Demo Disaster Coordinator',
                'role': User.Role.ADMIN,
                'is_staff': True,
                'is_active': True,
            },
        )
        if created:
            coordinator.set_password('demo12345')
            coordinator.save()
        else:
            if not coordinator.is_staff or not coordinator.is_active:
                coordinator.is_staff = True
                coordinator.is_active = True
                coordinator.save(update_fields=['is_staff', 'is_active'])
        coordinator.groups.add(coord_group)
        coord_token, _ = Token.objects.get_or_create(user=coordinator)

        reporter, created = User.objects.get_or_create(
            email='reporter@resq.local',
            defaults={
                'full_name': 'Demo Citizen Reporter',
                'role': User.Role.STUDENT,
                'is_staff': False,
                'is_active': True,
            },
        )
        if created:
            reporter.set_password('demo12345')
            reporter.save()
        reporter_token, _ = Token.objects.get_or_create(user=reporter)

        base_lat = 18.520400
        base_lon = 73.856700

        device_specs = [
            ('A', reporter, base_lat, base_lon, True, 'Reporter device (origin)'),
            ('B', None, 18.523098, base_lon, True, 'Hop 1 (~300m N of A)'),
            ('C', None, 18.516803, base_lon, True, 'Hop 1 (~400m S of A)'),
            ('D', None, 18.526695, base_lon, True, 'Hop 2 (~400m N of B only)'),
            ('E', None, 18.530292, base_lon, True, 'Hop 3 (~400m N of D only)'),
            ('F', None, 18.522199, base_lon, False, 'Inactive (~200m N of A, excluded)'),
            ('G', None, 18.580400, base_lon, True, 'Far away (~6.67km N of A, excluded)'),
        ]

        seeded_devices = []
        for label, owner, lat, lon, is_active, note in device_specs:
            if owner is None:
                owner, u_created = User.objects.get_or_create(
                    email=f'demo_device_{label.lower()}@resq.local',
                    defaults={
                        'full_name': f'Demo User {label}',
                        'role': User.Role.STUDENT,
                        'is_staff': False,
                        'is_active': True,
                    },
                )
                if u_created:
                    owner.set_password('demo12345')
                    owner.save()
            owner_token, _ = Token.objects.get_or_create(user=owner)

            demo_push_token = f'ExponentPushToken[RESQ_DEMO_DEVICE_{label}]'
            device, _ = Device.objects.update_or_create(
                token=demo_push_token,
                defaults={
                    'user': owner,
                    'platform': Device.Platform.ANDROID,
                    'is_active': is_active,
                },
            )
            DeviceLocation.objects.update_or_create(
                device=device,
                defaults={
                    'latitude': lat,
                    'longitude': lon,
                    'accuracy': 10.0,
                    'captured_at': now,
                    'district_code': 'DEMO-01',
                },
            )
            dist_from_a_m = haversine_distance(base_lat, base_lon, lat, lon) * 1000.0
            seeded_devices.append((label, device, owner, owner_token, lat, lon, is_active, dist_from_a_m, note))

        self.stdout.write(self.style.SUCCESS('=== RESQ Disaster Demo Seed Complete ==='))
        self.stdout.write(
            f'Coordinator: user_id={coordinator.id} email={coordinator.email} auth_token={coord_token.key}'
        )
        self.stdout.write(
            f'Reporter:    user_id={reporter.id} email={reporter.email} auth_token={reporter_token.key}'
        )
        self.stdout.write('Devices:')
        for label, device, owner, owner_token, lat, lon, is_active, dist_m, note in seeded_devices:
            self.stdout.write(
                f'  {label}: device_id={device.id} owner_id={owner.id} active={is_active} '
                f'coords=({lat:.6f}, {lon:.6f}) dist_from_A={dist_m:.1f}m '
                f'owner_auth_token={owner_token.key} | {note}'
            )
