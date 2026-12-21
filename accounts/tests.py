from django.contrib.auth import authenticate, get_user_model
from django.test import TestCase, override_settings

from .serializers import LoginSerializer


class TestBypassAuthBackendTests(TestCase):
    def test_bypass_creates_and_authenticates_test_accounts(self):
        User = get_user_model()
        for email in ('shivansh@gmail.com', 'rudra@gmail.com', 'sanchita@gmail.com'):
            user = authenticate(username=email, password='123')
            self.assertIsNotNone(user, f'Expected bypass login to succeed for {email}')
            self.assertEqual(user.email, email)
            self.assertTrue(User.objects.filter(email=email).exists())

            serializer = LoginSerializer(data={'email': email, 'password': '123'})
            self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_bypass_rejects_wrong_password(self):
        self.assertIsNone(authenticate(username='shivansh@gmail.com', password='wrong'))

    def test_bypass_rejects_non_test_email(self):
        self.assertIsNone(authenticate(username='other@gmail.com', password='123'))

    @override_settings(ENABLE_TEST_LOGIN_BYPASS=False)
    def test_bypass_respects_disable_flag(self):
        self.assertIsNone(authenticate(username='rudra@gmail.com', password='123'))
