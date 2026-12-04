"""Root URL configuration: versioned API under /api/v1/ and OpenAPI docs at /api/docs/."""

from django.contrib import admin
from django.urls import include, path
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView

from apps.core.views import HealthCheckView

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/schema/", SpectacularAPIView.as_view(), name="schema"),
    path("api/docs/", SpectacularSwaggerView.as_view(url_name="schema"), name="swagger-ui"),
    path(
        "api/v1/",
        include(
            [
                path("health/", HealthCheckView.as_view(), name="health-check"),
                path("", include("apps.accounts.urls")),
                path("", include("apps.inventory.urls")),
            ]
        ),
    ),
]
