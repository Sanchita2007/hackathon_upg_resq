from datetime import timedelta
import json
import math
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import IntegrityError
from django.test import TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework import status
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from accounts.models import Device
from security.utils import haversine_distance

from .dispatch import claim_delivery_row, dispatch_queued_deliveries
from .models import DeviceLocation, DisasterDelivery, DisasterEvent
from .permissions import COORDINATOR_GROUP_NAME
from .propagation import propagate_disaster_event
from .sender import BaseAlertSender, SendResult

User = get_user_model()


def _offset_lat(lat: float, meters: float) -> float:
    """Return latitude offset by `meters` North along a meridian using R=6371 km."""
    return lat + math.degrees(meters / 6371000.0)


def _create_user_and_device(email: str, token_suffix: str, *, role=User.Role.STUDENT, is_staff=False, is_active=True, device_active=True):
    user = User.objects.create_user(
        email=email,
        password='Password123!',
        full_name=email.split('@')[0],
        role=role,
        is_staff=is_staff,
        is_active=is_active,
    )
    device = Device.objects.create(
        user=user,
        token=f'ExponentPushToken[TEST_{token_suffix}]',
        platform=Device.Platform.ANDROID,
        is_active=device_active,
    )
    return user, device


class FailingSender(BaseAlertSender):
    calls = 0

    def send(self, delivery):
        type(self).calls += 1
        return SendResult(accepted=False, error='Simulated provider outage')


class RaisingSender(BaseAlertSender):
    def send(self, delivery):
        raise RuntimeError('Simulated network crash')


class DisasterApiAndPropagationTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.base_lat = 18.520400
        self.base_lon = 73.856700
        self.now = timezone.now()

        self.coord_group, _ = Group.objects.get_or_create(name=COORDINATOR_GROUP_NAME)
        self.coordinator = User.objects.create_user(
            email='coord@example.com',
            password='Password123!',
            full_name='Coordinator',
            role=User.Role.STUDENT,
            is_staff=False,
        )
        self.coordinator.groups.add(self.coord_group)
        self.coord_token = Token.objects.create(user=self.coordinator)

        self.reporter, self.device_a = _create_user_and_device('a@example.com', 'A')
        self.reporter_token = Token.objects.create(user=self.reporter)

    def _set_location(self, device, lat, lon, accuracy=10.0, captured_at=None):
        return DeviceLocation.objects.create(
            device=device,
            latitude=lat,
            longitude=lon,
            accuracy=accuracy,
            captured_at=captured_at or self.now,
            district_code='D1',
        )

    def _auth(self, token):
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {token.key}')

    def test_demo_topology_multi_hop_bfs_and_exclusions(self):
        """
        B and C at hop 1, D at hop 2 (via B), E at hop 3 (via D);
        A (reporter), F (inactive), G (far away) excluded; 4 records total.
        """
        _, dev_b = _create_user_and_device('b@example.com', 'B')
        _, dev_c = _create_user_and_device('c@example.com', 'C')
        _, dev_d = _create_user_and_device('d@example.com', 'D')
        _, dev_e = _create_user_and_device('e@example.com', 'E')
        _, dev_f = _create_user_and_device('f@example.com', 'F', device_active=False)
        _, dev_g = _create_user_and_device('g@example.com', 'G')

        self._set_location(self.device_a, self.base_lat, self.base_lon)
        self._set_location(dev_b, _offset_lat(self.base_lat, 300), self.base_lon)
        self._set_location(dev_c, _offset_lat(self.base_lat, -400), self.base_lon)
        self._set_location(dev_d, _offset_lat(self.base_lat, 700), self.base_lon)
        self._set_location(dev_e, _offset_lat(self.base_lat, 1100), self.base_lon)
        self._set_location(dev_f, _offset_lat(self.base_lat, 200), self.base_lon)
        self._set_location(dev_g, _offset_lat(self.base_lat, 6500), self.base_lon)

        self._auth(self.reporter_token)
        report_resp = self.client.post(
            '/api/disasters/events/',
            {
                'disaster_type': 'fire',
                'description': 'Smoke in block A',
                'origin_latitude': self.base_lat,
                'origin_longitude': self.base_lon,
                'location_name': 'Block A',
                'floor': '2',
                'reporting_device_id': self.device_a.id,
            },
            format='json',
        )
        self.assertEqual(report_resp.status_code, status.HTTP_201_CREATED)
        event_id = report_resp.data['id']
        self.assertEqual(report_resp.data['approval_status'], 'pending')
        self.assertEqual(report_resp.data['verification_status'], 'unverified')
        self.assertEqual(DisasterDelivery.objects.filter(event_id=event_id).count(), 0)

        self._auth(self.coord_token)
        with patch('disasters.sender.LoggingAlertSender.send') as mock_send:
            approve_resp = self.client.post(
                f'/api/disasters/events/{event_id}/approve/',
                {'guidance': 'Evacuate via stairs.'},
                format='json',
            )
            mock_send.assert_not_called()

        self.assertEqual(approve_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(approve_resp.data['propagation']['created_count'], 4)
        self.assertEqual(approve_resp.data['propagation']['total_deliveries'], 4)
        self.assertFalse(approve_resp.data['propagation']['truncated'])

        deliveries = {
            d.device_id: d
            for d in DisasterDelivery.objects.filter(event_id=event_id)
        }
        self.assertEqual(set(deliveries.keys()), {dev_b.id, dev_c.id, dev_d.id, dev_e.id})
        self.assertEqual(deliveries[dev_b.id].hop_number, 1)
        self.assertIsNone(deliveries[dev_b.id].via_device_id)
        self.assertEqual(deliveries[dev_c.id].hop_number, 1)
        self.assertIsNone(deliveries[dev_c.id].via_device_id)
        self.assertEqual(deliveries[dev_d.id].hop_number, 2)
        self.assertEqual(deliveries[dev_d.id].via_device_id, dev_b.id)
        self.assertEqual(deliveries[dev_e.id].hop_number, 3)
        self.assertEqual(deliveries[dev_e.id].via_device_id, dev_d.id)

        # Excluded devices: A (reporter), F (inactive), G (far)
        self.assertNotIn(self.device_a.id, deliveries)
        self.assertNotIn(dev_f.id, deliveries)
        self.assertNotIn(dev_g.id, deliveries)

    def test_rerun_no_duplicates_and_adds_only_new_devices(self):
        _, dev_b = _create_user_and_device('b2@example.com', 'B2')
        self._set_location(self.device_a, self.base_lat, self.base_lon)
        self._set_location(dev_b, _offset_lat(self.base_lat, 300), self.base_lon)

        event = DisasterEvent.objects.create(
            source=DisasterEvent.Source.CITIZEN,
            verification_status=DisasterEvent.VerificationStatus.CORROBORATED,
            approval_status=DisasterEvent.ApprovalStatus.APPROVED,
            disaster_type='flood',
            origin_latitude=self.base_lat,
            origin_longitude=self.base_lon,
            expires_at=self.now + timedelta(minutes=60),
            reporter=self.reporter,
            reporting_device=self.device_a,
        )

        res1 = propagate_disaster_event(event, now=self.now)
        self.assertEqual(res1.created_count, 1)
        first_delivery = DisasterDelivery.objects.get(event=event, device=dev_b)

        # Rerun with no changes -> 0 created, same row preserved
        res2 = propagate_disaster_event(event, now=self.now)
        self.assertEqual(res2.created_count, 0)
        self.assertEqual(res2.total_deliveries, 1)

        # New device C appears near B -> added at hop 2, B untouched
        _, dev_c = _create_user_and_device('c2@example.com', 'C2')
        self._set_location(dev_c, _offset_lat(self.base_lat, 650), self.base_lon)

        self._auth(self.coord_token)
        rerun_resp = self.client.post(f'/api/disasters/events/{event.id}/propagate/')
        self.assertEqual(rerun_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(rerun_resp.data['propagation']['created_count'], 1)
        self.assertEqual(rerun_resp.data['propagation']['total_deliveries'], 2)

        dev_c_delivery = DisasterDelivery.objects.get(event=event, device=dev_c)
        self.assertEqual(dev_c_delivery.hop_number, 2)
        self.assertEqual(dev_c_delivery.via_device_id, dev_b.id)
        first_delivery.refresh_from_db()
        self.assertEqual(first_delivery.hop_number, 1)

        # Database unique constraint prevents duplicates directly
        with self.assertRaises(IntegrityError):
            DisasterDelivery.objects.create(
                event=event,
                device=dev_b,
                hop_number=1,
                distance_m=300.0,
                origin_distance_m=300.0,
            )

    def test_exact_500m_boundary(self):
        _, dev_exact = _create_user_and_device('exact@example.com', 'EXACT')
        _, dev_over = _create_user_and_device('over@example.com', 'OVER')

        exact_lat = _offset_lat(self.base_lat, 500.0)
        # Place over-boundary device 501m South so it is >500m from origin AND >1000m from dev_exact.
        over_lat = _offset_lat(self.base_lat, -501.0)
        self.assertAlmostEqual(
            haversine_distance(self.base_lat, self.base_lon, exact_lat, self.base_lon) * 1000.0,
            500.0,
            places=6,
        )

        self._set_location(dev_exact, exact_lat, self.base_lon)
        self._set_location(dev_over, over_lat, self.base_lon)

        event = DisasterEvent.objects.create(
            source=DisasterEvent.Source.CITIZEN,
            verification_status=DisasterEvent.VerificationStatus.CORROBORATED,
            approval_status=DisasterEvent.ApprovalStatus.APPROVED,
            disaster_type='earthquake',
            origin_latitude=self.base_lat,
            origin_longitude=self.base_lon,
            expires_at=self.now + timedelta(minutes=60),
            reporter=self.reporter,
            reporting_device=self.device_a,
        )

        res = propagate_disaster_event(event, now=self.now)
        self.assertEqual(res.created_count, 1)
        self.assertTrue(DisasterDelivery.objects.filter(event=event, device=dev_exact).exists())
        self.assertFalse(DisasterDelivery.objects.filter(event=event, device=dev_over).exists())

    def test_cycles_and_overlaps(self):
        """
        B (300m N) and C (300m E? Wait: 300m N, 100m E) overlap each other and both reach D.
        D must appear only once at hop 2, with no infinite cycle between B and C.
        """
        _, dev_b = _create_user_and_device('cyc_b@example.com', 'CB')
        _, dev_c = _create_user_and_device('cyc_c@example.com', 'CC')
        _, dev_d = _create_user_and_device('cyc_d@example.com', 'CD')

        # B is 250m N of A; C is 300m N of A (so B & C are 50m apart and both hop 1);
        # D is 700m N of A (450m from B, 400m from C -> reachable by both B and C).
        self._set_location(dev_b, _offset_lat(self.base_lat, 250), self.base_lon)
        self._set_location(dev_c, _offset_lat(self.base_lat, 300), self.base_lon)
        self._set_location(dev_d, _offset_lat(self.base_lat, 700), self.base_lon)

        event = DisasterEvent.objects.create(
            source=DisasterEvent.Source.CITIZEN,
            verification_status=DisasterEvent.VerificationStatus.CORROBORATED,
            approval_status=DisasterEvent.ApprovalStatus.APPROVED,
            disaster_type='gas_leak',
            origin_latitude=self.base_lat,
            origin_longitude=self.base_lon,
            expires_at=self.now + timedelta(minutes=60),
            reporter=self.reporter,
            reporting_device=self.device_a,
        )

        res = propagate_disaster_event(event, now=self.now)
        self.assertEqual(res.created_count, 3)
        self.assertEqual(DisasterDelivery.objects.filter(event=event, device=dev_d).count(), 1)
        d_delivery = DisasterDelivery.objects.get(event=event, device=dev_d)
        self.assertEqual(d_delivery.hop_number, 2)
        self.assertIn(d_delivery.via_device_id, {dev_b.id, dev_c.id})

    def test_stale_and_invalid_locations(self):
        """
        Device.last_seen_at must NOT make a stale DeviceLocation eligible.
        Accuracy > 100m, stale captured_at (>=10m), and invalid coords are excluded.
        API rejects invalid coordinates, negative accuracy, and non-owner updates.
        """
        _, dev_stale = _create_user_and_device('stale@example.com', 'STALE')
        _, dev_coarse = _create_user_and_device('coarse@example.com', 'COARSE')
        _, dev_bad_coord = _create_user_and_device('bad@example.com', 'BAD')
        _, dev_fresh = _create_user_and_device('fresh@example.com', 'FRESH')

        # Touch Device.last_seen_at to now, while DeviceLocation.captured_at is 11 min old.
        Device.objects.filter(id=dev_stale.id).update(last_seen_at=self.now)
        self._set_location(
            dev_stale,
            _offset_lat(self.base_lat, 100),
            self.base_lon,
            accuracy=10.0,
            captured_at=self.now - timedelta(minutes=11),
        )
        self._set_location(
            dev_coarse,
            _offset_lat(self.base_lat, 100),
            self.base_lon,
            accuracy=100.1,
            captured_at=self.now,
        )
        self._set_location(
            dev_bad_coord,
            95.0,
            self.base_lon,
            accuracy=10.0,
            captured_at=self.now,
        )
        self._set_location(
            dev_fresh,
            _offset_lat(self.base_lat, 100),
            self.base_lon,
            accuracy=100.0,
            captured_at=self.now - timedelta(minutes=9),
        )

        event = DisasterEvent.objects.create(
            source=DisasterEvent.Source.CITIZEN,
            verification_status=DisasterEvent.VerificationStatus.CORROBORATED,
            approval_status=DisasterEvent.ApprovalStatus.APPROVED,
            disaster_type='fire',
            origin_latitude=self.base_lat,
            origin_longitude=self.base_lon,
            expires_at=self.now + timedelta(minutes=60),
            reporter=self.reporter,
            reporting_device=self.device_a,
        )

        res = propagate_disaster_event(event, now=self.now)
        self.assertEqual(res.created_count, 1)
        self.assertTrue(DisasterDelivery.objects.filter(event=event, device=dev_fresh).exists())

        # API validation checks: invalid coords, negative accuracy, non-owner update
        self._auth(self.reporter_token)
        bad_lat_resp = self.client.post(
            '/api/disasters/devices/location/',
            {
                'device_id': self.device_a.id,
                'latitude': 91.0,
                'longitude': self.base_lon,
                'accuracy': 10.0,
            },
            format='json',
        )
        self.assertEqual(bad_lat_resp.status_code, status.HTTP_400_BAD_REQUEST)

        bad_acc_resp = self.client.post(
            '/api/disasters/devices/location/',
            {
                'device_id': self.device_a.id,
                'latitude': self.base_lat,
                'longitude': self.base_lon,
                'accuracy': -5.0,
            },
            format='json',
        )
        self.assertEqual(bad_acc_resp.status_code, status.HTTP_400_BAD_REQUEST)

        non_owner_resp = self.client.post(
            '/api/disasters/devices/location/',
            {
                'device_id': dev_fresh.id,
                'latitude': self.base_lat,
                'longitude': self.base_lon,
                'accuracy': 10.0,
            },
            format='json',
        )
        self.assertEqual(non_owner_resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_pending_rejected_withdrawn_and_expired_events(self):
        _, dev_b = _create_user_and_device('b3@example.com', 'B3')
        self._set_location(dev_b, _offset_lat(self.base_lat, 100), self.base_lon)

        pending_ev = DisasterEvent.objects.create(
            source=DisasterEvent.Source.CITIZEN,
            approval_status=DisasterEvent.ApprovalStatus.PENDING,
            disaster_type='fire',
            origin_latitude=self.base_lat,
            origin_longitude=self.base_lon,
            expires_at=self.now + timedelta(minutes=60),
            reporter=self.reporter,
        )
        rejected_ev = DisasterEvent.objects.create(
            source=DisasterEvent.Source.CITIZEN,
            approval_status=DisasterEvent.ApprovalStatus.REJECTED,
            verification_status=DisasterEvent.VerificationStatus.REJECTED,
            disaster_type='fire',
            origin_latitude=self.base_lat,
            origin_longitude=self.base_lon,
            expires_at=self.now + timedelta(minutes=60),
            reporter=self.reporter,
        )
        expired_ev = DisasterEvent.objects.create(
            source=DisasterEvent.Source.CITIZEN,
            approval_status=DisasterEvent.ApprovalStatus.APPROVED,
            verification_status=DisasterEvent.VerificationStatus.CORROBORATED,
            disaster_type='fire',
            origin_latitude=self.base_lat,
            origin_longitude=self.base_lon,
            expires_at=self.now - timedelta(minutes=1),
            reporter=self.reporter,
        )
        official_ev = DisasterEvent.objects.create(
            source=DisasterEvent.Source.OFFICIAL,
            verification_status=DisasterEvent.VerificationStatus.OFFICIAL,
            approval_status=DisasterEvent.ApprovalStatus.APPROVED,
            disaster_type='cyclone',
            expires_at=self.now + timedelta(minutes=120),
            reporter=self.coordinator,
            approver=self.coordinator,
        )

        for ev in (pending_ev, rejected_ev, expired_ev, official_ev):
            res = propagate_disaster_event(ev, now=self.now)
            self.assertFalse(res.eligible)
            self.assertEqual(res.created_count, 0)

        # Dispatcher skips deliveries if event expires or gets withdrawn after queueing
        approved_ev = DisasterEvent.objects.create(
            source=DisasterEvent.Source.CITIZEN,
            verification_status=DisasterEvent.VerificationStatus.CORROBORATED,
            approval_status=DisasterEvent.ApprovalStatus.APPROVED,
            disaster_type='fire',
            origin_latitude=self.base_lat,
            origin_longitude=self.base_lon,
            expires_at=self.now + timedelta(minutes=30),
            reporter=self.reporter,
        )
        propagate_disaster_event(approved_ev, now=self.now)
        delivery = DisasterDelivery.objects.get(event=approved_ev, device=dev_b)

        # Expire and dispatch -> skipped
        approved_ev.expires_at = self.now - timedelta(seconds=1)
        approved_ev.save(update_fields=['expires_at'])
        summary = dispatch_queued_deliveries(event_id=approved_ev.id, now=self.now)
        delivery.refresh_from_db()
        self.assertEqual(summary.skipped, 1)
        self.assertEqual(delivery.status, DisasterDelivery.Status.SKIPPED)

        # Withdraw via API marks queued rows skipped
        approved_ev.expires_at = self.now + timedelta(minutes=30)
        approved_ev.save(update_fields=['expires_at'])
        delivery.status = DisasterDelivery.Status.QUEUED
        delivery.completed_at = None
        delivery.save(update_fields=['status', 'completed_at'])

        self._auth(self.coord_token)
        w_resp = self.client.post(
            f'/api/disasters/events/{approved_ev.id}/withdraw/',
            {'reason': 'False alarm'},
            format='json',
        )
        self.assertEqual(w_resp.status_code, status.HTTP_200_OK)
        delivery.refresh_from_db()
        self.assertEqual(delivery.status, DisasterDelivery.Status.SKIPPED)

    def test_unauthorized_approval_including_public_signup_admin_role(self):
        """
        A user signing up publicly with role='ADMIN' must NOT gain coordinator privileges.
        Only staff or 'disaster_coordinator' group members may approve/reject/withdraw/propagate/view deliveries.
        """
        signup_resp = self.client.post(
            '/api/auth/signup/',
            {
                'email': 'fakeadmin@example.com',
                'full_name': 'Fake Admin',
                'role': 'ADMIN',
                'password': 'Password123!',
                'password2': 'Password123!',
            },
            format='json',
        )
        self.assertEqual(signup_resp.status_code, status.HTTP_201_CREATED)
        fake_token = signup_resp.data['auth_token']

        event = DisasterEvent.objects.create(
            source=DisasterEvent.Source.CITIZEN,
            disaster_type='fire',
            origin_latitude=self.base_lat,
            origin_longitude=self.base_lon,
            expires_at=self.now + timedelta(minutes=60),
            reporter=self.reporter,
        )

        self.client.credentials(HTTP_AUTHORIZATION=f'Token {fake_token}')
        for method, path in [
            ('post', f'/api/disasters/events/{event.id}/approve/'),
            ('post', f'/api/disasters/events/{event.id}/reject/'),
            ('post', f'/api/disasters/events/{event.id}/withdraw/'),
            ('post', f'/api/disasters/events/{event.id}/propagate/'),
            ('get', f'/api/disasters/events/{event.id}/deliveries/'),
            ('post', '/api/disasters/events/official/'),
        ]:
            resp = getattr(self.client, method)(path, {}, format='json')
            self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN, msg=f'{path} did not return 403')

        # Staff user without group IS a coordinator
        staff_user, _ = _create_user_and_device('staff@example.com', 'STAFF', is_staff=True)
        staff_token = Token.objects.create(user=staff_user)
        self._auth(staff_token)
        ok_resp = self.client.post(f'/api/disasters/events/{event.id}/approve/', {}, format='json')
        self.assertEqual(ok_resp.status_code, status.HTTP_200_OK)

    @override_settings(DISASTER_MAX_HOPS=2, DISASTER_MAX_RECIPIENTS=10, DISASTER_MAX_ORIGIN_DISTANCE_KM=5.0)
    def test_hop_limit_cuts_off_and_records_truncation(self):
        _, dev_b = _create_user_and_device('hb@example.com', 'HB')
        _, dev_d = _create_user_and_device('hd@example.com', 'HD')
        _, dev_e = _create_user_and_device('he@example.com', 'HE')

        self._set_location(dev_b, _offset_lat(self.base_lat, 300), self.base_lon)
        self._set_location(dev_d, _offset_lat(self.base_lat, 700), self.base_lon)
        self._set_location(dev_e, _offset_lat(self.base_lat, 1100), self.base_lon)

        event = DisasterEvent.objects.create(
            source=DisasterEvent.Source.CITIZEN,
            verification_status=DisasterEvent.VerificationStatus.CORROBORATED,
            approval_status=DisasterEvent.ApprovalStatus.APPROVED,
            disaster_type='fire',
            origin_latitude=self.base_lat,
            origin_longitude=self.base_lon,
            expires_at=self.now + timedelta(minutes=60),
            reporter=self.reporter,
            reporting_device=self.device_a,
        )

        res = propagate_disaster_event(event, now=self.now)
        self.assertEqual(res.created_count, 2)
        self.assertTrue(res.truncated)
        self.assertIn('hop_limit', res.cutoff_reasons)
        self.assertFalse(DisasterDelivery.objects.filter(event=event, device=dev_e).exists())

    @override_settings(DISASTER_MAX_HOPS=10, DISASTER_MAX_RECIPIENTS=2, DISASTER_MAX_ORIGIN_DISTANCE_KM=5.0)
    def test_recipient_limit_and_distance_limit_recorded(self):
        _, dev_b = _create_user_and_device('rb@example.com', 'RB')
        _, dev_c = _create_user_and_device('rc@example.com', 'RC')
        _, dev_d = _create_user_and_device('rd@example.com', 'RD')

        self._set_location(dev_b, _offset_lat(self.base_lat, 100), self.base_lon)
        self._set_location(dev_c, _offset_lat(self.base_lat, 200), self.base_lon)
        self._set_location(dev_d, _offset_lat(self.base_lat, 300), self.base_lon)

        event = DisasterEvent.objects.create(
            source=DisasterEvent.Source.CITIZEN,
            verification_status=DisasterEvent.VerificationStatus.CORROBORATED,
            approval_status=DisasterEvent.ApprovalStatus.APPROVED,
            disaster_type='flood',
            origin_latitude=self.base_lat,
            origin_longitude=self.base_lon,
            expires_at=self.now + timedelta(minutes=60),
            reporter=self.reporter,
            reporting_device=self.device_a,
        )
        res = propagate_disaster_event(event, now=self.now)
        self.assertEqual(res.created_count, 2)
        self.assertTrue(res.truncated)
        self.assertIn('recipient_limit', res.cutoff_reasons)

        # Also test 5 km distance limit cutoff (device within 500m of chain, >5km from origin)
        with override_settings(DISASTER_MAX_RECIPIENTS=100, DISASTER_MAX_ORIGIN_DISTANCE_KM=0.6):
            event2 = DisasterEvent.objects.create(
                source=DisasterEvent.Source.CITIZEN,
                verification_status=DisasterEvent.VerificationStatus.CORROBORATED,
                approval_status=DisasterEvent.ApprovalStatus.APPROVED,
                disaster_type='flood',
                origin_latitude=self.base_lat,
                origin_longitude=self.base_lon,
                expires_at=self.now + timedelta(minutes=60),
                reporter=self.reporter,
                reporting_device=self.device_a,
            )
            # Add a device at 700m (within 500m of 300m dev_d, but >600m from origin)
            _, dev_far_chain = _create_user_and_device('rfc@example.com', 'RFC')
            self._set_location(dev_far_chain, _offset_lat(self.base_lat, 700), self.base_lon)
            res2 = propagate_disaster_event(event2, now=self.now)
            self.assertEqual(res2.created_count, 3)
            self.assertTrue(res2.truncated)
            self.assertIn('distance_limit', res2.cutoff_reasons)

    @override_settings(DISASTER_DISPATCH_MAX_RETRIES=3, DISASTER_DISPATCH_BACKOFF_BASE_SECONDS=30, DISASTER_STUCK_SENDING_TIMEOUT_SECONDS=300)
    def test_dispatch_retries_cap_stuck_recovery_and_provider_accepted_label(self):
        _, dev_b = _create_user_and_device('db@example.com', 'DB')
        self._set_location(dev_b, _offset_lat(self.base_lat, 100), self.base_lon)

        event = DisasterEvent.objects.create(
            source=DisasterEvent.Source.CITIZEN,
            verification_status=DisasterEvent.VerificationStatus.CORROBORATED,
            approval_status=DisasterEvent.ApprovalStatus.APPROVED,
            disaster_type='fire',
            origin_latitude=self.base_lat,
            origin_longitude=self.base_lon,
            expires_at=self.now + timedelta(minutes=120),
            reporter=self.reporter,
        )
        propagate_disaster_event(event, now=self.now)
        delivery = DisasterDelivery.objects.get(event=event, device=dev_b)

        # Initial attempt (1) + 3 retries (attempts 2, 3, 4) -> failed on attempt 4
        failing = FailingSender()
        t = self.now
        for expected_attempt in (1, 2, 3):
            summary = dispatch_queued_deliveries(event_id=event.id, sender=failing, now=t)
            delivery.refresh_from_db()
            self.assertEqual(summary.retried, 1)
            self.assertEqual(delivery.attempts, expected_attempt)
            self.assertEqual(delivery.status, DisasterDelivery.Status.QUEUED)
            self.assertIsNotNone(delivery.next_retry_at)
            self.assertGreater(delivery.next_retry_at, t)
            # Calling before next_retry_at does nothing
            early = dispatch_queued_deliveries(event_id=event.id, sender=failing, now=t + timedelta(seconds=1))
            self.assertEqual(early.claimed, 0)
            t = delivery.next_retry_at

        summary_cap = dispatch_queued_deliveries(event_id=event.id, sender=failing, now=t)
        delivery.refresh_from_db()
        self.assertEqual(summary_cap.failed, 1)
        self.assertEqual(delivery.attempts, 4)
        self.assertEqual(delivery.status, DisasterDelivery.Status.FAILED)
        self.assertIsNone(delivery.next_retry_at)

        # Further dispatches must not pick up FAILED rows
        after_cap = dispatch_queued_deliveries(event_id=event.id, sender=failing, now=t + timedelta(minutes=5))
        self.assertEqual(after_cap.claimed, 0)

        # Stuck-row recovery: row stuck in 'sending' for > 300s is recovered and dispatched
        _, dev_c = _create_user_and_device('dc@example.com', 'DC')
        stuck_delivery = DisasterDelivery.objects.create(
            event=event,
            device=dev_c,
            hop_number=1,
            distance_m=150.0,
            origin_distance_m=150.0,
            status=DisasterDelivery.Status.SENDING,
            attempts=1,
            sending_started_at=self.now - timedelta(minutes=10),
        )
        # Ensure event is still unexpired at recovery time
        event.expires_at = self.now + timedelta(minutes=120)
        event.save(update_fields=['expires_at'])

        rec_summary = dispatch_queued_deliveries(event_id=event.id, now=self.now)
        stuck_delivery.refresh_from_db()
        self.assertEqual(rec_summary.recovered, 1)
        self.assertEqual(rec_summary.provider_accepted, 1)
        self.assertEqual(stuck_delivery.status, DisasterDelivery.Status.PROVIDER_ACCEPTED)
        self.assertNotEqual(stuck_delivery.get_status_display().lower(), 'delivered')

    def test_original_details_preserved_and_client_status_ignored_and_rate_limit_and_privacy(self):
        self._auth(self.reporter_token)
        occurred = (self.now - timedelta(minutes=3)).replace(microsecond=0)

        # Client attempts to spoof status/source/expiry/guidance on report
        resp = self.client.post(
            '/api/disasters/events/',
            {
                'disaster_type': 'fire',
                'description': 'Kitchen fire',
                'origin_latitude': self.base_lat,
                'origin_longitude': self.base_lon,
                'location_name': 'Hostel Block C',
                'floor': '3F',
                'occurred_at': occurred.isoformat(),
                'source': 'official',
                'approval_status': 'approved',
                'verification_status': 'official',
                'guidance': 'Fake guidance',
                'expires_at': (self.now + timedelta(days=30)).isoformat(),
                'reporting_device_id': self.device_a.id,
            },
            format='json',
        )
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        ev = DisasterEvent.objects.get(id=resp.data['id'])
        self.assertEqual(ev.source, DisasterEvent.Source.CITIZEN)
        self.assertEqual(ev.approval_status, DisasterEvent.ApprovalStatus.PENDING)
        self.assertEqual(ev.verification_status, DisasterEvent.VerificationStatus.UNVERIFIED)
        self.assertEqual(ev.guidance, '')
        # Expiry must be ~60 minutes from reported_at (not 30 days)
        self.assertAlmostEqual((ev.expires_at - ev.reported_at).total_seconds(), 3600, delta=5)

        orig_lat = ev.origin_latitude
        orig_lon = ev.origin_longitude
        orig_loc = ev.location_name
        orig_floor = ev.floor
        orig_occurred = ev.occurred_at
        orig_reported = ev.reported_at

        # Approve with guidance and new expiry, then rerun propagation, then withdraw
        self._auth(self.coord_token)
        self.client.post(
            f'/api/disasters/events/{ev.id}/approve/',
            {'guidance': 'Stay clear of stairwell', 'expiry_minutes': 90},
            format='json',
        )
        self.client.post(f'/api/disasters/events/{ev.id}/propagate/', {}, format='json')
        ev.refresh_from_db()
        self.assertEqual(ev.origin_latitude, orig_lat)
        self.assertEqual(ev.origin_longitude, orig_lon)
        self.assertEqual(ev.location_name, orig_loc)
        self.assertEqual(ev.floor, orig_floor)
        self.assertEqual(ev.occurred_at, orig_occurred)
        self.assertEqual(ev.reported_at, orig_reported)

        # Privacy: push tokens and other users' locations never appear in event or delivery endpoints
        _, dev_b = _create_user_and_device('priv_b@example.com', 'SECRET_PUSH_TOKEN_XYZ')
        self._set_location(dev_b, _offset_lat(self.base_lat, 120), self.base_lon)
        self.client.post(f'/api/disasters/events/{ev.id}/propagate/', {}, format='json')

        deliv_resp = self.client.get(f'/api/disasters/events/{ev.id}/deliveries/')
        self.assertEqual(deliv_resp.status_code, status.HTTP_200_OK)
        body_text = deliv_resp.content.decode('utf-8')
        self.assertNotIn('SECRET_PUSH_TOKEN_XYZ', body_text)
        self.assertNotIn('ExponentPushToken', body_text)
        self.assertNotIn('latitude', body_text)
        self.assertNotIn('longitude', body_text)

        # Rate limit check
        self._auth(self.reporter_token)
        with override_settings(DISASTER_REPORT_RATE_LIMIT_COUNT=1, DISASTER_REPORT_RATE_LIMIT_WINDOW_SECONDS=300):
            rl_resp = self.client.post(
                '/api/disasters/events/',
                {
                    'disaster_type': 'fire',
                    'origin_latitude': self.base_lat,
                    'origin_longitude': self.base_lon,
                },
                format='json',
            )
            self.assertEqual(rl_resp.status_code, status.HTTP_429_TOO_MANY_REQUESTS)

    @override_settings(DEBUG=True)
    def test_seed_disaster_demo_command_debug_only_and_topology(self):
        call_command('seed_disaster_demo')
        coord = User.objects.get(email='coordinator@resq.local')
        reporter = User.objects.get(email='reporter@resq.local')
        self.assertTrue(coord.groups.filter(name=COORDINATOR_GROUP_NAME).exists())
        dev_a = Device.objects.get(token='ExponentPushToken[RESQ_DEMO_DEVICE_A]')
        self.assertEqual(dev_a.user_id, reporter.id)

        with override_settings(DEBUG=False):
            with self.assertRaises(CommandError):
                call_command('seed_disaster_demo')

    def test_visibility_rules_location_update_and_dispatch_command(self):
        """
        Users can list/view approved, official, or own events, but not others' pending/rejected/withdrawn events.
        Owner can update device location without exposing push token.
        Management command dispatch_disaster_alerts processes queued rows.
        """
        other_user, dev_b = _create_user_and_device('vis_b@example.com', 'VIS_B')
        other_token = Token.objects.create(user=other_user)

        self._auth(other_token)
        loc_resp = self.client.post(
            '/api/disasters/devices/location/',
            {
                'device_id': dev_b.id,
                'latitude': _offset_lat(self.base_lat, 200),
                'longitude': self.base_lon,
                'accuracy': 12.0,
                'district_code': 'WARD-4',
            },
            format='json',
        )
        self.assertEqual(loc_resp.status_code, status.HTTP_200_OK)
        self.assertNotIn('ExponentPushToken', loc_resp.content.decode('utf-8'))

        own_pending = DisasterEvent.objects.create(
            source=DisasterEvent.Source.CITIZEN,
            approval_status=DisasterEvent.ApprovalStatus.PENDING,
            disaster_type='fire',
            origin_latitude=self.base_lat,
            origin_longitude=self.base_lon,
            expires_at=self.now + timedelta(minutes=60),
            reporter=self.reporter,
        )
        other_pending = DisasterEvent.objects.create(
            source=DisasterEvent.Source.CITIZEN,
            approval_status=DisasterEvent.ApprovalStatus.PENDING,
            disaster_type='fire',
            origin_latitude=self.base_lat,
            origin_longitude=self.base_lon,
            expires_at=self.now + timedelta(minutes=60),
            reporter=other_user,
        )
        approved_ev = DisasterEvent.objects.create(
            source=DisasterEvent.Source.CITIZEN,
            verification_status=DisasterEvent.VerificationStatus.CORROBORATED,
            approval_status=DisasterEvent.ApprovalStatus.APPROVED,
            disaster_type='flood',
            origin_latitude=self.base_lat,
            origin_longitude=self.base_lon,
            expires_at=self.now + timedelta(minutes=60),
            reporter=self.reporter,
        )
        propagate_disaster_event(approved_ev, now=self.now)

        # Create official area alert (no coordinates)
        self._auth(self.coord_token)
        off_resp = self.client.post(
            '/api/disasters/events/official/',
            {
                'disaster_type': 'cyclone',
                'description': 'District-wide cyclone warning',
                'guidance': 'Stay indoors',
                'location_name': 'District 1',
            },
            format='json',
        )
        self.assertEqual(off_resp.status_code, status.HTTP_201_CREATED)
        official_id = off_resp.data['id']
        self.assertIsNone(off_resp.data['origin_latitude'])

        # Reporter sees own_pending, approved_ev, official_ev, NOT other_pending
        self._auth(self.reporter_token)
        list_resp = self.client.get('/api/disasters/events/')
        self.assertEqual(list_resp.status_code, status.HTTP_200_OK)
        visible_ids = {item['id'] for item in list_resp.data['results']}
        self.assertIn(str(own_pending.id), visible_ids)
        self.assertIn(str(approved_ev.id), visible_ids)
        self.assertIn(official_id, visible_ids)
        self.assertNotIn(str(other_pending.id), visible_ids)

        # Retrieve other_pending -> 404
        detail_hidden = self.client.get(f'/api/disasters/events/{other_pending.id}/')
        self.assertEqual(detail_hidden.status_code, status.HTTP_404_NOT_FOUND)

        # Run management command to dispatch queued deliveries
        call_command('dispatch_disaster_alerts', event_id=str(approved_ev.id))
        delivery = DisasterDelivery.objects.get(event=approved_ev, device=dev_b)
        self.assertEqual(delivery.status, DisasterDelivery.Status.PROVIDER_ACCEPTED)


class DisasterConcurrencyTests(TransactionTestCase):
    def test_concurrent_propagation_and_atomic_claim(self):
        from concurrent.futures import ThreadPoolExecutor

        base_lat, base_lon = 18.520400, 73.856700
        now = timezone.now()
        reporter, dev_a = _create_user_and_device('conc_a@example.com', 'CA')
        _, dev_b = _create_user_and_device('conc_b@example.com', 'CB2')
        _, dev_c = _create_user_and_device('conc_c@example.com', 'CC2')

        DeviceLocation.objects.create(device=dev_b, latitude=_offset_lat(base_lat, 200), longitude=base_lon, accuracy=10.0, captured_at=now)
        DeviceLocation.objects.create(device=dev_c, latitude=_offset_lat(base_lat, 300), longitude=base_lon, accuracy=10.0, captured_at=now)

        event = DisasterEvent.objects.create(
            source=DisasterEvent.Source.CITIZEN,
            verification_status=DisasterEvent.VerificationStatus.CORROBORATED,
            approval_status=DisasterEvent.ApprovalStatus.APPROVED,
            disaster_type='fire',
            origin_latitude=base_lat,
            origin_longitude=base_lon,
            expires_at=now + timedelta(minutes=60),
            reporter=reporter,
            reporting_device=dev_a,
        )

        # Concurrent propagation calls must produce exactly 2 rows with zero duplicates
        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(propagate_disaster_event, event, now)
            f2 = pool.submit(propagate_disaster_event, event, now)
            f1.result()
            f2.result()

        self.assertEqual(DisasterDelivery.objects.filter(event=event).count(), 2)

        # Atomic claim: two workers racing on the same delivery id -> at most one claims it
        delivery_id = DisasterDelivery.objects.filter(event=event).first().id
        with ThreadPoolExecutor(max_workers=2) as pool:
            c1 = pool.submit(claim_delivery_row, delivery_id, now)
            c2 = pool.submit(claim_delivery_row, delivery_id, now)
            results = [c1.result(), c2.result()]

        claimed = [r for r in results if r is not None]
        self.assertEqual(len(claimed), 1)
