"""Serializers for auth, JWT claims, invitations, and tenant user management."""

import logging
import secrets
from datetime import timedelta

from django.contrib.auth.password_validation import validate_password
from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.text import slugify
from rest_framework import serializers
from rest_framework.exceptions import AuthenticationFailed
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer, TokenRefreshSerializer
from rest_framework_simplejwt.settings import api_settings
from rest_framework_simplejwt.tokens import RefreshToken

from apps.accounts.models import Company, Invitation, User
from apps.audit.services import record_audit_log

logger = logging.getLogger(__name__)


def _build_unique_company_slug(company_name: str) -> str:
    base = slugify(company_name) or "company"
    slug = base[:150]
    if not Company.objects.filter(slug=slug).exists():
        return slug
    # Append a short random suffix if two tenants pick the same display name.
    return f"{base[:140]}-{secrets.token_hex(3)}"


class CompanySummarySerializer(serializers.ModelSerializer):
    class Meta:
        model = Company
        fields = ("id", "name", "slug", "allow_negative_stock", "currency")
        read_only_fields = fields


class CompanySettingsSerializer(serializers.ModelSerializer):
    class Meta:
        model = Company
        fields = ("id", "name", "slug", "currency", "allow_negative_stock")
        read_only_fields = ("id", "name", "slug", "currency")

    @transaction.atomic
    def update(self, instance: Company, validated_data):
        actor = self.context["request"].user
        old_allow_negative = instance.allow_negative_stock
        company = super().update(instance, validated_data)
        if old_allow_negative != company.allow_negative_stock:
            record_audit_log(
                company=company,
                actor=actor,
                action="COMPANY_SETTINGS_UPDATED",
                entity_type="Company",
                entity_id=company.id,
                changes={
                    "allow_negative_stock": {
                        "from": old_allow_negative,
                        "to": company.allow_negative_stock,
                    }
                },
            )
        return company


def _create_user_or_validation_error(**kwargs) -> User:
    try:
        # Savepoint ensures an IntegrityError does not poison the outer atomic block.
        with transaction.atomic():
            return User.objects.create_user(**kwargs)
    except IntegrityError as exc:
        raise serializers.ValidationError(
            {"email": ["An account with this email already exists."]}
        ) from exc


class UserSerializer(serializers.ModelSerializer):
    company = CompanySummarySerializer(read_only=True)

    class Meta:
        model = User
        fields = ("id", "email", "full_name", "role", "is_active", "date_joined", "company")
        read_only_fields = fields


class SignupSerializer(serializers.Serializer):
    company_name = serializers.CharField(max_length=150)
    full_name = serializers.CharField(max_length=150)
    email = serializers.EmailField()
    password = serializers.CharField(write_only=True, min_length=8)

    def validate_email(self, value: str) -> str:
        normalized = value.strip().lower()
        if User.objects.filter(email__iexact=normalized).exists():
            raise serializers.ValidationError("An account with this email already exists.")
        return normalized

    def validate_password(self, value: str) -> str:
        validate_password(value)
        return value

    @transaction.atomic
    def create(self, validated_data):
        company_name = validated_data["company_name"].strip()
        company = Company.objects.create(
            name=company_name,
            slug=_build_unique_company_slug(company_name),
        )
        user = _create_user_or_validation_error(
            email=validated_data["email"],
            password=validated_data["password"],
            full_name=validated_data["full_name"].strip(),
            company=company,
            role=User.Role.ADMIN,
        )
        return user


class CustomTokenObtainPairSerializer(TokenObtainPairSerializer):
    """Embed role and company_id directly into JWT claims."""

    @classmethod
    def get_token(cls, user: User):
        token = super().get_token(user)
        token["role"] = user.role
        token["company_id"] = user.company_id
        return token

    def validate(self, attrs):
        data = super().validate(attrs)
        if self.user.company_id is None:
            raise AuthenticationFailed("User is not associated with a company.")
        data["user"] = UserSerializer(self.user).data
        return data


class CustomTokenRefreshSerializer(TokenRefreshSerializer):
    """Reject refresh tokens belonging to deactivated or tenantless users."""

    def validate(self, attrs):
        refresh = self.token_class(attrs["refresh"])
        user_id = refresh.get(api_settings.USER_ID_CLAIM)
        user = User.objects.filter(id=user_id).first() if user_id is not None else None
        if user is None or not user.is_active or user.company_id is None:
            raise AuthenticationFailed("User account is inactive or disabled.")
        return super().validate(attrs)


def build_tokens_for_user(user: User) -> dict[str, str]:
    """Generate access + refresh pair carrying the same custom claims as login."""
    refresh = RefreshToken.for_user(user)
    refresh["role"] = user.role
    refresh["company_id"] = user.company_id
    return {
        "access": str(refresh.access_token),
        "refresh": str(refresh),
    }


class InvitationSerializer(serializers.ModelSerializer):
    class Meta:
        model = Invitation
        fields = ("id", "email", "role", "token", "expires_at", "accepted_at", "created_at")
        read_only_fields = ("id", "token", "expires_at", "accepted_at", "created_at")

    def validate_email(self, value: str) -> str:
        normalized = value.strip().lower()
        if User.objects.filter(email__iexact=normalized).exists():
            raise serializers.ValidationError("A user with this email already exists.")

        request = self.context.get("request")
        company = getattr(getattr(request, "user", None), "company", None)
        if (
            company is not None
            and Invitation.objects.filter(
                company=company,
                email__iexact=normalized,
                accepted_at__isnull=True,
                expires_at__gt=timezone.now(),
            ).exists()
        ):
            raise serializers.ValidationError("An active invitation for this email already exists.")
        return normalized

    def create(self, validated_data):
        request = self.context["request"]
        invite = Invitation.objects.create(
            company=validated_data["company"],
            email=validated_data["email"],
            role=validated_data["role"],
            token=secrets.token_urlsafe(32),
            expires_at=timezone.now() + timedelta(days=7),
            invited_by=request.user,
        )
        # Log the invite link to console instead of sending email.
        invite_url = f"http://localhost:3000/accept-invite?token={invite.token}"
        logger.info("Invitation created for %s (%s): %s", invite.email, invite.role, invite_url)
        print(f"[INVITE] {invite.email} ({invite.role}) -> {invite_url}")
        return invite


class AcceptInviteSerializer(serializers.Serializer):
    token = serializers.CharField()
    password = serializers.CharField(write_only=True, min_length=8)
    full_name = serializers.CharField(max_length=150, required=False, allow_blank=True)

    def validate_password(self, value: str) -> str:
        validate_password(value)
        return value

    @transaction.atomic
    def save(self, **kwargs) -> User:
        token = self.validated_data["token"].strip()
        # Lock the invitation row so concurrent requests cannot reuse the same token.
        invite = (
            Invitation.objects.select_for_update()
            .select_related("company")
            .filter(token=token)
            .first()
        )
        if invite is None:
            raise serializers.ValidationError({"token": ["Invalid invitation token."]})
        if invite.accepted_at is not None:
            raise serializers.ValidationError({"token": ["This invitation has already been used."]})
        if invite.expires_at <= timezone.now():
            raise serializers.ValidationError({"token": ["This invitation has expired."]})
        if User.objects.filter(email__iexact=invite.email).exists():
            raise serializers.ValidationError({"email": ["A user with this email already exists."]})

        raw_name = (self.validated_data.get("full_name") or "").strip()
        full_name = raw_name or invite.email.split("@", 1)[0]

        user = _create_user_or_validation_error(
            email=invite.email,
            password=self.validated_data["password"],
            full_name=full_name,
            company=invite.company,
            role=invite.role,
        )
        invite.accepted_at = timezone.now()
        invite.save(update_fields=["accepted_at", "updated_at"])

        record_audit_log(
            company=invite.company,
            actor=user,
            action="INVITE_ACCEPTED",
            entity_type="User",
            entity_id=user.id,
            changes={"role": user.role, "email": user.email},
        )
        return user


def ensure_company_retains_admin(user: User, *, new_role: str, new_is_active: bool) -> None:
    """Prevent locking a company out of all active Admin accounts."""
    if user.role == User.Role.ADMIN and (new_role != User.Role.ADMIN or new_is_active is False):
        other_active_admins = (
            User.objects.filter(
                company=user.company,
                role=User.Role.ADMIN,
                is_active=True,
            )
            .exclude(id=user.id)
            .exists()
        )
        if not other_active_admins:
            raise serializers.ValidationError(
                {"role": ["Company must retain at least one active Admin."]}
            )


class UserUpdateSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        # Only role and is_active are editable; company can never be reassigned via PATCH.
        fields = ("role", "is_active")

    def validate(self, attrs):
        actor = self.context["request"].user
        instance: User = self.instance

        new_is_active = attrs.get("is_active", instance.is_active)
        new_role = attrs.get("role", instance.role)

        if instance.id == actor.id and new_is_active is False:
            raise serializers.ValidationError(
                {"is_active": ["You cannot deactivate your own account."]}
            )

        ensure_company_retains_admin(instance, new_role=new_role, new_is_active=new_is_active)
        return attrs

    @transaction.atomic
    def update(self, instance: User, validated_data):
        actor = self.context["request"].user
        old_role = instance.role
        old_active = instance.is_active

        user = super().update(instance, validated_data)

        if old_role != user.role:
            record_audit_log(
                company=user.company,
                actor=actor,
                action="USER_ROLE_CHANGED",
                entity_type="User",
                entity_id=user.id,
                changes={"role": {"from": old_role, "to": user.role}},
            )

        if old_active != user.is_active:
            action = "USER_DEACTIVATED" if not user.is_active else "USER_REACTIVATED"
            record_audit_log(
                company=user.company,
                actor=actor,
                action=action,
                entity_type="User",
                entity_id=user.id,
                changes={"is_active": {"from": old_active, "to": user.is_active}},
            )

        return user
