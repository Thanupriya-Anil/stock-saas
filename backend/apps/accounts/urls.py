"""URL routes for accounts: auth, invitations, and tenant users."""

from django.urls import include, path
from rest_framework.routers import DefaultRouter

from apps.accounts.views import (
    AcceptInviteView,
    CompanySettingsView,
    InvitationViewSet,
    LoginView,
    MeView,
    RefreshView,
    SignupView,
    UserViewSet,
)

router = DefaultRouter()
router.register("invitations", InvitationViewSet, basename="invitation")
router.register("users", UserViewSet, basename="user")

urlpatterns = [
    path("auth/signup/", SignupView.as_view(), name="auth-signup"),
    path("auth/login/", LoginView.as_view(), name="auth-login"),
    path("auth/refresh/", RefreshView.as_view(), name="auth-refresh"),
    path("auth/accept-invite/", AcceptInviteView.as_view(), name="auth-accept-invite"),
    path("auth/me/", MeView.as_view(), name="auth-me"),
    path("company/settings/", CompanySettingsView.as_view(), name="company-settings"),
    path("", include(router.urls)),
]
