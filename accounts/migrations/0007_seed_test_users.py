from django.contrib.auth.hashers import make_password
from django.db import migrations


TEST_USERS = [
    # (email, full_name, role, is_staff, is_superuser)
    ('shivansh@gmail.com', 'Shivansh', 'STUDENT', False, False),
    ('rudra@gmail.com', 'Rudra', 'STUDENT', False, False),
    ('sanchita@gmail.com', 'Sanchita', 'STUDENT', False, False),
    ('student@gmail.com', 'Student One', 'STUDENT', False, False),
    ('student2@gmail.com', 'Student Two', 'STUDENT', False, False),
    ('student3@gmail.com', 'Student Three', 'STUDENT', False, False),
    ('guard@gmail.com', 'Guard', 'GUARD', False, False),
    ('teacher@gmail.com', 'Teacher', 'GUARD', False, False),
    ('admin@gmail.com', 'Admin', 'ADMIN', True, True),
]


def seed_test_users(apps, schema_editor):
    User = apps.get_model('accounts', 'User')
    GuardProfile = apps.get_model('security', 'GuardProfile')
    hashed_password = make_password('123')

    for email, full_name, role, is_staff, is_superuser in TEST_USERS:
        user, _ = User.objects.update_or_create(
            email=email,
            defaults={
                'full_name': full_name,
                'role': role,
                'is_active': True,
                'is_staff': is_staff,
                'is_superuser': is_superuser,
                'password': hashed_password,
            },
        )
        if role == 'GUARD':
            GuardProfile.objects.get_or_create(
                user=user,
                defaults={'is_active': True, 'is_available': True},
            )


def unseed_test_users(apps, schema_editor):
    # Keep existing users intact on reverse migration to avoid accidental data loss.
    pass


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0006_remove_broadcastnotificationlog_broadcast_and_more'),
        ('security', '0008_add_one_active_assignment_per_guard'),
    ]

    operations = [
        migrations.RunPython(seed_test_users, unseed_test_users),
    ]
