"""Profile rules shared by the candidate and the employer (Day 15).

Before, the candidate resume views and the profile views each had their own
copy of "find my profile, or 404 if it is deleted".
"""
from rest_framework.exceptions import NotFound, PermissionDenied

from apps.core.exceptions import BadRequestError


def get_profile(model, user):
    """The user's profile row, deleted or not (None if it does not exist)."""
    return model.objects.filter(user=user).first()


def get_active_profile(model, user):
    """The user's profile, or 404 when it is missing or soft deleted."""
    profile = get_profile(model, user)
    if profile is None or profile.is_deleted:
        raise NotFound("Profile not found.")
    return profile


def check_can_create(profile, user):
    """Rules for POST on the own profile (create / complete / restore)."""
    if profile is not None and profile.is_deleted:
        if profile.deleted_by_id not in (None, user.id):
            raise PermissionDenied("This profile was deactivated by an administrator.")
    elif profile is not None and profile.is_complete:
        raise BadRequestError("Profile already exists. Use PATCH to update it.")
