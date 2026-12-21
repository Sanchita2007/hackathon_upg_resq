from datetime import timedelta, timezone as dt_timezone
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from accounts.models import Device
from disasters.models import DeviceLocation, DisasterDelivery, DisasterEvent
from security.models import GuardProfile
from .models import Beacon, Incident, PhysicalDevice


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


class Phase2SOSAndActiveAlertTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.student = User.objects.get(email='shivansh@gmail.com')
        self.other_student = User.objects.get(email='rudra@gmail.com')
        self.guard = User.objects.get(email='guard@gmail.com')
        self.admin = User.objects.get(email='admin@gmail.com')

        self.student_token = Token.objects.get_or_create(user=self.student)[0].key
        self.other_student_token = Token.objects.get_or_create(user=self.other_student)[0].key
        self.guard_token = Token.objects.get_or_create(user=self.guard)[0].key
        self.admin_token = Token.objects.get_or_create(user=self.admin)[0].key

        self.client = APIClient()

    def _auth(self, token):
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {token}')

    def test_sos_with_valid_coordinates_and_missing_beacon_id(self):
        nearby_device = Device.objects.create(
            user=self.other_student,
            token='ExponentPushToken[PHASE2_NEARBY_1]',
            platform=Device.Platform.ANDROID,
            is_active=True,
        )
        DeviceLocation.objects.create(
            device=nearby_device,
            latitude=28.614000,
            longitude=77.209021,
            accuracy=15.0,
            captured_at=timezone.now(),
        )

        self._auth(self.student_token)
        response = self.client.post(
            '/api/incidents/report_sos/',
            {
                'description': 'SOS Alert triggered at 12:10 PM',
                'latitude': 28.613912,
                'longitude': 77.209021,
            },
            format='json',
        )
        self.assertEqual(response.status_code, 201, response.content)
        data = response.json()
        incident_id = data['incident_id']
        self.assertTrue(incident_id)
        self.assertLessEqual(len(incident_id), 40)
        self.assertEqual(data['incident']['status'], 'CREATED')

        incident = Incident.objects.get(id=incident_id)
        self.assertIsNone(incident.beacon)
        self.assertEqual(incident.latitude, Decimal('28.613912'))
        self.assertEqual(incident.longitude, Decimal('77.209021'))

        event = DisasterEvent.objects.get(id=incident_id)
        self.assertEqual(event.disaster_type, 'DISASTER_SOS')
        self.assertAlmostEqual(event.origin_latitude, 28.613912, places=6)
        self.assertAlmostEqual(event.origin_longitude, 77.209021, places=6)
        # Coordinates exist -> Phase 1 500m BFS queues delivery for nearby device
        self.assertEqual(DisasterDelivery.objects.filter(event=event).count(), 1)

    def test_voice_alert_with_photos_and_live_location(self):
        import tempfile
        from io import BytesIO
        from django.core.files.uploadedfile import SimpleUploadedFile
        from django.test import override_settings
        from PIL import Image

        def photo(name):
            buffer = BytesIO()
            Image.new('RGB', (20, 20), 'red').save(buffer, 'JPEG')
            return SimpleUploadedFile(name, buffer.getvalue(), 'image/jpeg')

        self._auth(self.student_token)
        with override_settings(
            MEDIA_ROOT=tempfile.mkdtemp(),
            STORAGES={
                'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
                'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
            },
        ):
            response = self.client.post(
                '/api/incidents/report_sos/',
                {
                    'description': 'Voice alert', 'type': 'FIRE',
                    'location': 'Mithibai College, Vile Parle West', 'spoken_location': 'Samta Nagar',
                    'latitude': '19.103000', 'longitude': '72.837000',
                    'occurred_at': '2026-01-01T10:00:00Z',
                    'images': [photo('1.jpg'), SimpleUploadedFile('bad.jpg', b'not an image'), photo('2.jpg')],
                },
                format='multipart',
            )
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(response.json()['images_saved'], 2)
        incident = Incident.objects.get(id=response.json()['incident_id'])
        self.assertEqual(incident.images.count(), 2)
        self.assertEqual(incident.location, 'Mithibai College, Vile Parle West')
        self.assertEqual(incident.sos_details['spoken_location'], 'Samta Nagar')
        self.assertEqual(incident.happened_at.year, 2026)
        self.assertEqual(float(incident.latitude), 19.103)

    def test_voice_alert_keeps_its_type_and_place(self):
        self._auth(self.student_token)
        response = self.client.post(
            '/api/incidents/report_sos/',
            {'description': 'Heard: aag lagi hai', 'type': 'FIRE', 'location': 'Samta Nagar, Kandivali East'},
            format='json',
        )
        self.assertEqual(response.status_code, 201, response.content)
        incident = Incident.objects.get(id=response.json()['incident_id'])
        self.assertEqual((incident.report_type, incident.location), ('FIRE', 'Samta Nagar, Kandivali East'))
        self.assertEqual(DisasterEvent.objects.get(id=incident.id).disaster_type, 'FIRE')
        self.assertEqual(self.client.get('/api/alerts/active/').json()['incident']['type'], 'FIRE')

    def test_sos_without_gps_coordinates_does_not_fabricate_or_run_bfs(self):
        nearby_device = Device.objects.create(
            user=self.other_student,
            token='ExponentPushToken[PHASE2_NEARBY_2]',
            platform=Device.Platform.ANDROID,
            is_active=True,
        )
        DeviceLocation.objects.create(
            device=nearby_device,
            latitude=28.614000,
            longitude=77.209021,
            accuracy=15.0,
            captured_at=timezone.now(),
        )

        self._auth(self.student_token)
        beacon_count_before = Beacon.objects.count()
        response = self.client.post(
            '/api/incidents/report_sos/',
            {'description': 'SOS without GPS'},
            format='json',
        )
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(Beacon.objects.count(), beacon_count_before)

        incident_id = response.json()['incident_id']
        incident = Incident.objects.get(id=incident_id)
        self.assertIsNone(incident.beacon)
        self.assertIsNone(incident.latitude)
        self.assertIsNone(incident.longitude)

        event = DisasterEvent.objects.get(id=incident_id)
        self.assertIsNone(event.origin_latitude)
        self.assertIsNone(event.origin_longitude)
        self.assertEqual(DisasterDelivery.objects.filter(event=event).count(), 0)

        # Also accept explicit null coordinates
        response_null = self.client.post(
            '/api/incidents/report_sos/',
            {
                'description': 'SOS with null GPS',
                'latitude': None,
                'longitude': None,
            },
            format='json',
        )
        self.assertEqual(response_null.status_code, 201, response_null.content)

    def test_sos_backward_compatible_with_beacon_id(self):
        self._auth(self.student_token)
        response = self.client.post(
            '/api/incidents/report_sos/',
            {
                'beacon_id': 'ab907856-3412-3412-3412-341278563412',
                'description': 'Beacon SOS still works',
            },
            format='json',
        )
        self.assertEqual(response.status_code, 201, response.content)
        incident_id = response.json()['incident_id']
        incident = Incident.objects.get(id=incident_id)
        self.assertIsNotNone(incident.beacon)
        self.assertEqual(incident.beacon.beacon_id, 'ab907856-3412-3412-3412-341278563412')

    def test_sos_rejects_invalid_coordinates(self):
        self._auth(self.student_token)
        invalid_payloads = [
            {'latitude': -90.000001, 'longitude': 77.209021},
            {'latitude': 90.000001, 'longitude': 77.209021},
            {'latitude': 28.613912, 'longitude': -180.000001},
            {'latitude': 28.613912, 'longitude': 180.000001},
            {'latitude': 28.6139123, 'longitude': 77.209021},
            {'latitude': 'not-a-number', 'longitude': 77.209021},
        ]
        for payload in invalid_payloads:
            response = self.client.post('/api/incidents/report_sos/', payload, format='json')
            self.assertEqual(response.status_code, 400, f'Expected 400 for {payload}: {response.content}')

    def test_sos_rejects_incomplete_coordinate_pairs(self):
        self._auth(self.student_token)
        incomplete_payloads = [
            {'latitude': 28.613912},
            {'longitude': 77.209021},
            {'latitude': 28.613912, 'longitude': None},
            {'latitude': None, 'longitude': 77.209021},
        ]
        for payload in incomplete_payloads:
            response = self.client.post('/api/incidents/report_sos/', payload, format='json')
            self.assertEqual(response.status_code, 400, f'Expected 400 for {payload}: {response.content}')

    def test_active_alerts_when_none_exist(self):
        self._auth(self.student_token)
        response = self.client.get('/api/alerts/active/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {'active': False})
        self.assertIs(response.json()['active'], False)

    def test_active_alert_shared_across_all_authenticated_users_and_matches_sos_id(self):
        self._auth(self.student_token)
        sos_resp = self.client.post(
            '/api/incidents/report_sos/',
            {
                'description': 'Emergency reported nearby',
                'latitude': 28.613912,
                'longitude': 77.209021,
            },
            format='json',
        )
        self.assertEqual(sos_resp.status_code, 201)
        sos_id = sos_resp.json()['incident_id']

        for token in (self.student_token, self.other_student_token, self.guard_token, self.admin_token):
            self._auth(token)
            poll_resp = self.client.get('/api/alerts/active/')
            self.assertEqual(poll_resp.status_code, 200)
            payload = poll_resp.json()
            self.assertIs(payload['active'], True)
            inc = payload['incident']
            self.assertEqual(inc['id'], sos_id)
            self.assertLessEqual(len(inc['id']), 40)
            self.assertEqual(inc['type'], 'DISASTER_SOS')
            self.assertEqual(inc['description'], 'Emergency reported nearby')
            self.assertEqual(inc['latitude'], 28.613912)
            self.assertEqual(inc['longitude'], 77.209021)
            self.assertTrue(inc['timestamp'].endswith('Z'))

    def test_active_alert_returns_latest_incident_only(self):
        self._auth(self.student_token)
        first = self.client.post(
            '/api/incidents/report_sos/',
            {'description': 'Older SOS'},
            format='json',
        )
        self.assertEqual(first.status_code, 201)

        second = self.client.post(
            '/api/incidents/report_sos/',
            {'description': 'Latest SOS'},
            format='json',
        )
        self.assertEqual(second.status_code, 201)
        latest_id = second.json()['incident_id']

        poll_resp = self.client.get('/api/alerts/active/')
        self.assertEqual(poll_resp.status_code, 200)
        payload = poll_resp.json()
        self.assertIs(payload['active'], True)
        self.assertEqual(payload['incident']['id'], latest_id)
        self.assertEqual(payload['incident']['description'], 'Latest SOS')
        self.assertIsNone(payload['incident']['latitude'])
        self.assertIsNone(payload['incident']['longitude'])

    def test_resolved_alert_becomes_inactive(self):
        self._auth(self.student_token)
        sos_resp = self.client.post(
            '/api/incidents/report_sos/',
            {'description': 'SOS to resolve'},
            format='json',
        )
        sos_id = sos_resp.json()['incident_id']

        self._auth(self.admin_token)
        resolve_resp = self.client.post(
            f'/api/incidents/{sos_id}/resolve/',
            {'resolution_notes': 'Situation handled safely'},
            format='json',
        )
        self.assertEqual(resolve_resp.status_code, 200, resolve_resp.content)

        self._auth(self.other_student_token)
        poll_resp = self.client.get('/api/alerts/active/')
        self.assertEqual(poll_resp.status_code, 200)
        self.assertEqual(poll_resp.json(), {'active': False})

    def test_withdrawn_alert_becomes_inactive(self):
        self._auth(self.student_token)
        sos_resp = self.client.post(
            '/api/incidents/report_sos/',
            {'description': 'SOS to withdraw'},
            format='json',
        )
        sos_id = sos_resp.json()['incident_id']

        self._auth(self.admin_token)
        withdraw_resp = self.client.post(
            f'/api/disasters/events/{sos_id}/withdraw/',
            {'reason': 'False alarm'},
            format='json',
        )
        self.assertEqual(withdraw_resp.status_code, 200, withdraw_resp.content)

        self._auth(self.other_student_token)
        poll_resp = self.client.get('/api/alerts/active/')
        self.assertEqual(poll_resp.status_code, 200)
        self.assertEqual(poll_resp.json(), {'active': False})

    @override_settings(SOS_ACTIVE_ALERT_LIFETIME_MINUTES=10)
    def test_expired_alert_becomes_inactive(self):
        self._auth(self.student_token)
        sos_resp = self.client.post(
            '/api/incidents/report_sos/',
            {'description': 'SOS that expires'},
            format='json',
        )
        sos_id = sos_resp.json()['incident_id']

        # Case 1: reported_at older than polling lifetime window
        past = timezone.now() - timedelta(minutes=11)
        DisasterEvent.objects.filter(id=sos_id).update(reported_at=past)
        poll_resp = self.client.get('/api/alerts/active/')
        self.assertEqual(poll_resp.status_code, 200)
        self.assertEqual(poll_resp.json(), {'active': False})

        # Case 2: expires_at in the past
        DisasterEvent.objects.filter(id=sos_id).update(
            reported_at=timezone.now(),
            expires_at=timezone.now() - timedelta(seconds=1),
        )
        poll_resp_2 = self.client.get('/api/alerts/active/')
        self.assertEqual(poll_resp_2.status_code, 200)
        self.assertEqual(poll_resp_2.json(), {'active': False})

    @override_settings(SOS_ACTIVE_ALERT_REQUIRES_APPROVAL=True)
    def test_configurable_approval_policy_holds_alert_until_approved(self):
        self._auth(self.student_token)
        sos_resp = self.client.post(
            '/api/incidents/report_sos/',
            {'description': 'Requires coordinator approval'},
            format='json',
        )
        self.assertEqual(sos_resp.status_code, 201)
        sos_id = sos_resp.json()['incident_id']

        self.assertEqual(self.client.get('/api/alerts/active/').json(), {'active': False})

        self._auth(self.admin_token)
        approve_resp = self.client.post(
            f'/api/disasters/events/{sos_id}/approve/',
            {},
            format='json',
        )
        self.assertEqual(approve_resp.status_code, 200, approve_resp.content)

        self._auth(self.other_student_token)
        poll_resp = self.client.get('/api/alerts/active/').json()
        self.assertIs(poll_resp['active'], True)
        self.assertEqual(poll_resp['incident']['id'], sos_id)

    def test_unauthorized_requests_and_guard_alert_routing_preserved(self):
        self.client.credentials()  # No token
        self.assertEqual(self.client.get('/api/alerts/active/').status_code, 401)
        self.assertEqual(self.client.post('/api/incidents/report_sos/', {}, format='json').status_code, 401)

        self.client.credentials(HTTP_AUTHORIZATION='Token invalid_token_123')
        self.assertEqual(self.client.get('/api/alerts/active/').status_code, 401)

        # Non-student role cannot trigger student SOS
        self._auth(self.guard_token)
        self.assertEqual(self.client.post('/api/incidents/report_sos/', {}, format='json').status_code, 403)

        # Existing guard alert route /api/alerts/ remains unaffected
        guard_alerts_resp = self.client.get('/api/alerts/')
        self.assertEqual(guard_alerts_resp.status_code, 200)
