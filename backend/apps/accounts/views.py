"""API views for signup, JWT auth, invitations, and tenant user management."""

from django.db import transaction
from rest_framework import generics, permissions, status
from rest_framework.decorators import action
from rest_framework.exceptions import MethodNotAllowed, PermissionDenied, ValidationError
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView

from apps.accounts.models import Invitation, User
from apps.accounts.serializers import (
    AcceptInviteSerializer,
    CompanySettingsSerializer,
    CustomTokenObtainPairSerializer,
    CustomTokenRefreshSerializer,
    InvitationSerializer,
    SignupSerializer,
    UserSerializer,
    UserUpdateSerializer,
    build_tokens_for_user,
    ensure_company_retains_admin,
)
from apps.audit.services import record_audit_log
from apps.core.permissions import IsAdmin, IsStaffOrAbove
from apps.core.views import TenantViewSet


class SignupView(APIView):
    """Public endpoint to register a new Company + its initial Admin user."""

    permission_classes = [permissions.AllowAny]
    authentication_classes = []
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "auth"

    def post(self, request):
        serializer = SignupSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = serializer.save()
        tokens = build_tokens_for_user(user)
        return Response(
            {
                "user": UserSerializer(user).data,
                **tokens,
            },
            status=status.HTTP_201_CREATED,
        )


class LoginView(TokenObtainPairView):
    """Issue 15-min access + refresh JWTs with role and company_id claims."""

    serializer_class = CustomTokenObtainPairSerializer
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "auth"


class RefreshView(TokenRefreshView):
    """Refresh an access JWT using a valid refresh token (blocks deactivated users)."""

    serializer_class = CustomTokenRefreshSerializer


class AcceptInviteView(APIView):
    """Accept an invitation token + password to join that invitation's company."""

    permission_classes = [permissions.AllowAny]
    authentication_classes = []
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "auth"

    def post(self, request):
        serializer = AcceptInviteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = serializer.save()
        tokens = build_tokens_for_user(user)
        return Response(
            {
                "user": UserSerializer(user).data,
                **tokens,
            },
            status=status.HTTP_201_CREATED,
        )


class MeView(APIView):
    """Return the currently authenticated user's profile and company info."""

    permission_classes = [permissions.IsAuthenticated, IsStaffOrAbove]

    def get(self, request):
        return Response(UserSerializer(request.user).data, status=status.HTTP_200_OK)


class CompanySettingsView(generics.RetrieveUpdateAPIView):
    """Admin-only, tenant-scoped endpoint to read and update company settings."""

    serializer_class = CompanySettingsSerializer
    permission_classes = [permissions.IsAuthenticated, IsAdmin]
    http_method_names = ["get", "patch", "head", "options"]

    def get_object(self):
        company = getattr(self.request.user, "company", None)
        if company is None:
            raise PermissionDenied("User is not associated with a company.")
        return company


class InvitationViewSet(TenantViewSet):
    """Admin-only, tenant-scoped list and creation of company invitations."""

    queryset = Invitation.objects.all()
    serializer_class = InvitationSerializer
    permission_classes = [permissions.IsAuthenticated, IsAdmin]
    http_method_names = ["get", "post", "head", "options"]
    filterset_fields = ["role"]
    search_fields = ["email"]
    ordering_fields = ["created_at", "expires_at", "email"]


class UserViewSet(TenantViewSet):
    """Admin-only, tenant-scoped user listing, role changes, and deactivation."""

    queryset = User.objects.select_related("company").all()
    permission_classes = [permissions.IsAuthenticated, IsAdmin]
    http_method_names = ["get", "patch", "post", "head", "options"]
    filterset_fields = ["role", "is_active"]
    search_fields = ["email", "full_name"]
    ordering_fields = ["full_name", "email", "date_joined", "role"]

    def get_serializer_class(self):
        if self.action in ("partial_update", "update"):
            return UserUpdateSerializer
        return UserSerializer

    def create(self, request, *args, **kwargs):
        raise MethodNotAllowed("POST", detail="Use /api/v1/invitations/ to add users.")

    def destroy(self, request, *args, **kwargs):
        raise MethodNotAllowed("DELETE", detail="Use deactivate instead of deleting users.")

    def partial_update(self, request, *args, **kwargs):
        instance = self.get_object()
        serializer = self.get_serializer(instance, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        user = serializer.save()
        return Response(UserSerializer(user).data, status=status.HTTP_200_OK)

    @action(detail=True, methods=["post"])
    @transaction.atomic
    def deactivate(self, request, pk=None):
        user = self.get_object()
        if user.id == request.user.id:
            raise ValidationError({"is_active": ["You cannot deactivate your own account."]})

        ensure_company_retains_admin(user, new_role=user.role, new_is_active=False)

        if user.is_active:
            user.is_active = False
            user.save(update_fields=["is_active"])
            record_audit_log(
                company=user.company,
                actor=request.user,
                action="USER_DEACTIVATED",
                entity_type="User",
                entity_id=user.id,
                changes={"is_active": {"from": True, "to": False}},
            )

        return Response(UserSerializer(user).data, status=status.HTTP_200_OK)
