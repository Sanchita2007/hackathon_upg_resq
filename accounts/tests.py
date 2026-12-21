from django.contrib.auth import authenticate, get_user_model
from django.test import TestCase, override_settings

from .serializers import LoginSerializer


class TestBypassAuthBackendTests(TestCase):
    def test_seeded_test_accounts_exist_with_correct_roles(self):
        expected_roles = {
            'shivansh@gmail.com': 'STUDENT',
            'rudra@gmail.com': 'STUDENT',
            'sanchita@gmail.com': 'STUDENT',
            'student@gmail.com': 'STUDENT',
            'student2@gmail.com': 'STUDENT',
            'student3@gmail.com': 'STUDENT',
            'guard@gmail.com': 'GUARD',
            'teacher@gmail.com': 'GUARD',
            'admin@gmail.com': 'ADMIN',
        }
        User = get_user_model()
        for email, role in expected_roles.items():
            user = authenticate(username=email, password='123')
            self.assertIsNotNone(user, f'Expected login to succeed for {email}')
            self.assertEqual(user.role, role)
            self.assertTrue(User.objects.filter(email=email, role=role).exists())

            serializer = LoginSerializer(data={'email': email, 'password': '123'})
            self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_bypass_rejects_wrong_password(self):
        self.assertIsNone(authenticate(username='shivansh@gmail.com', password='wrong'))

    def test_bypass_rejects_non_test_email(self):
        self.assertIsNone(authenticate(username='other@gmail.com', password='123'))

    @override_settings(ENABLE_TEST_LOGIN_BYPASS=False)
    def test_seeded_accounts_still_work_via_model_backend_when_bypass_disabled(self):
        user = authenticate(username='rudra@gmail.com', password='123')
        self.assertIsNotNone(user)
        self.assertEqual(user.role, 'STUDENT')
