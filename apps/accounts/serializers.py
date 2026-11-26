import re

from rest_framework import serializers
from rest_framework.exceptions import AuthenticationFailed
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer
import logging

from . import services
from .models import Role, User

logger = logging.getLogger("security")


class RegisterSerializer(serializers.ModelSerializer):
    password = serializers.CharField(write_only=True)
    role = serializers.ChoiceField(
        choices=[(Role.EMPLOYER, "Employer"), (Role.CANDIDATE, "Candidate")])

    class Meta:
        model = User
        fields = ["id", "email", "phone", "role", "password"]

    def validate_email(self, value):
        value = value.lower()
        if User.objects.filter(email__iexact=value).exists():
            raise serializers.ValidationError("This email is already registered.")
        return value

    def validate_phone(self, value):
        if not value:
            return value
        value = re.sub(r"[\s\-()]", "", value)             # allow 98765 43210 or 98765-43210
        if not re.fullmatch(r"\+?[0-9]{7,15}", value):
            raise serializers.ValidationError(
                "Enter a valid phone number: 7 to 15 digits, with an optional + at the start.")
        if User.objects.filter(phone=value).exists():
            raise serializers.ValidationError("This phone number is already registered.")
        return value

    def validate(self, attrs):
        # needs the email too, so it checks "password too similar to the email"
        services.check_password_strength(
            attrs["password"], email=attrs.get("email", ""), phone=attrs.get("phone", ""))
        return attrs

    def create(self, validated_data):
        return services.register_user(validated_data)


class UserSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = ["id", "email", "phone", "role", "is_verified", "created_at"]


class ActiveStatusSerializer(serializers.Serializer):
    """Body of the block/unblock request. is_active is REQUIRED and must be a real
    boolean (true/false, also "true"/"false" from a form). A missing value no
    longer means "unblock"."""
    is_active = serializers.BooleanField()


class LoginSerializer(TokenObtainPairSerializer):
    @classmethod
    def get_token(cls, user):
        token = super().get_token(user)
        token["email"] = user.email
        token["role"] = user.role          # for the frontend. The server never trusts it:
        return token                       # the role is always read from the database.

    def validate(self, attrs):
        attrs["email"] = services.resolve_login_email(attrs.get("email"))
        try:
            data = super().validate(attrs)
        except AuthenticationFailed:
            logger.warning("login failed: email=%s", attrs["email"])
            raise
        data["user"] = UserSerializer(self.user).data
        return data
