"""Auth and account business logic (Day 15).

Views only read the request and return the response. The rules live here, so
they are written once, can be tested without HTTP, and are easy to find.

    register_user         create an account (the signal creates its profile)
    resolve_login_email   make the login email case-insensitive
    logout                blacklist the caller's own refresh token
    set_user_active       block / unblock a user (admin action)
"""
import logging

from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken, OutstandingToken
from rest_framework_simplejwt.tokens import RefreshToken

from apps.core.exceptions import BadRequestError

from .models import User

logger = logging.getLogger("security")


def check_password_strength(password, email="", phone=""):
    """Django's rules, including "not too similar to the email"."""
    try:
        validate_password(password, user=User(email=email, phone=phone))
    except DjangoValidationError as exc:
        raise ValidationError({"password": list(exc.messages)})


def register_user(validated_data):
    user = User.objects.create_user(**validated_data)
    logger.info("account created: user=%s role=%s", user.email, user.role)
    return user


def resolve_login_email(email):
    """Emails are stored in lower case, so Manu@x.com and manu@x.com are one login."""
    email = (email or "").strip()
    match = User.objects.filter(email__iexact=email).first()
    return match.email if match else email


def logout(user, refresh):
    """Blacklist the refresh token. A user can only log out their own token."""
    if not refresh:
        raise ValidationError({"refresh": ["This field is required."]})
    try:
        token = RefreshToken(refresh)
    except TokenError:
        raise ValidationError({"refresh": ["Invalid or expired token."]})
    if str(token.get("user_id")) != str(user.pk):
        raise PermissionDenied("This token does not belong to you.")
    try:
        token.blacklist()
    except TokenError:
        raise ValidationError({"refresh": ["Invalid or expired token."]})


def blacklist_all_tokens(user):
    """Cancel every refresh token the user still holds (all devices)."""
    for outstanding in OutstandingToken.objects.filter(user=user):
        BlacklistedToken.objects.get_or_create(token=outstanding)


def set_user_active(actor, target, is_active):
    """Admin blocks or unblocks an account.

    Blocking also cancels all refresh tokens. Without this, the old tokens
    would work again the moment the account is unblocked.
    """
    if target.pk == actor.pk:
        raise BadRequestError("You cannot block your own account.")
    target.is_active = is_active
    target.save(update_fields=["is_active"])
    if not is_active:
        blacklist_all_tokens(target)
    logger.warning("account %s: target=%s by admin=%s",
                   "unblocked" if is_active else "blocked", target.email, actor.email)
    return target
