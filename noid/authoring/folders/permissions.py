from rest_framework.permissions import BasePermission

from .services import is_manager


class IsManager(BasePermission):
    """Signed-in users whose platform role (accounts.Profile.role) is manager."""

    message = 'Only managers can use the management tool.'

    def has_permission(self, request, view):
        return is_manager(request.user)
