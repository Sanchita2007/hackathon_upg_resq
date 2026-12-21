from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.backends import ModelBackend

TEST_BYPASS_ACCOUNTS = {
    'shivansh@gmail.com': 'Shivansh',
    'rudra@gmail.com': 'Rudra',
    'sanchita@gmail.com': 'Sanchita',
}
TEST_BYPASS_PASSWORD = '123'


class TestBypassAuthBackend(ModelBackend):
    """
    Hackathon/testing authentication bypass for specific test accounts.

    Allows logging in with email in TEST_BYPASS_ACCOUNTS and password '123',
    creating the account as an active admin user if it does not yet exist.
    """

    def authenticate(self, request, username=None, password=None, **kwargs):
        if not getattr(settings, 'ENABLE_TEST_LOGIN_BYPASS', True):
            return None

        email = (username or kwargs.get('email') or '').strip().lower()
        if email not in TEST_BYPASS_ACCOUNTS or password != TEST_BYPASS_PASSWORD:
            return None

        User = get_user_model()
        user = User.objects.filter(email__iexact=email).first()
        if user is None:
            user = User.objects.create_superuser(
                email=email,
                password=TEST_BYPASS_PASSWORD,
                full_name=TEST_BYPASS_ACCOUNTS[email],
            )
        if not self.user_can_authenticate(user):
            return None
        return user
