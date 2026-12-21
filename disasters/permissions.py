from rest_framework.permissions import BasePermission


COORDINATOR_GROUP_NAME = 'disaster_coordinator'


def is_disaster_coordinator(user) -> bool:
    """
    A coordinator is a staff/superuser or a member of the 'disaster_coordinator' group.
    Never trusts the self-selected public signup User.role field.
    """
    if not user or not user.is_authenticated or not user.is_active:
        return False
    if user.is_staff or user.is_superuser:
        return True
    return user.groups.filter(name=COORDINATOR_GROUP_NAME).exists()


class IsDisasterCoordinator(BasePermission):
    """Allow access only to staff users or members of 'disaster_coordinator'."""

    message = 'Only disaster coordinators may perform this action.'

    def has_permission(self, request, view):
        return is_disaster_coordinator(request.user)
