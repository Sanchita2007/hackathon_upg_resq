from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from security.models import GuardProfile
from .models import Beacon, PhysicalDevice


class DefaultBeaconAndIncidentFlowTests(TestCase):
    def test_default_beacon_and_devices_are_seeded_active(self):
        beacon = Beacon.objects.get(beacon_id='ab907856-3412-3412-3412-341278563412')
        self.assertTrue(beacon.is_active)

        for device_id in ('ESP32-001', 'AI-AUDIO-001', 'AI-VISION-001'):
            device = PhysicalDevice.objects.get(device_id=device_id)
            self.assertTrue(device.is_active)
            self.assertEqual(device.beacon, beacon)

        for email in ('guard@gmail.com', 'teacher@gmail.com'):
            profile = GuardProfile.objects.get(user__email=email)
            self.assertTrue(profile.is_active)
            self.assertTrue(profile.is_available)
            self.assertEqual(profile.current_beacon, beacon)

    def test_seeded_student_can_submit_incident_to_default_beacon(self):
        User = get_user_model()
        student = User.objects.get(email='shivansh@gmail.com')
        token, _ = Token.objects.get_or_create(user=student)

        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f'Token {token.key}')
        response = client.post(
            '/api/incidents/report/',
            {
                'beacon_id': 'ab907856-3412-3412-3412-341278563412',
                'type': 'Safety Concern',
                'description': 'Test incident at default beacon',
            },
            format='multipart',
        )
        self.assertIn(response.status_code, (200, 201), response.content)
