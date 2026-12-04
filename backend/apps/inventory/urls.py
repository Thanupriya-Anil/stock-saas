"""URL routing for inventory, reports, and dashboard endpoints under /api/v1/."""

from django.urls import include, path
from rest_framework.routers import SimpleRouter

from apps.inventory.report_views import (
    DashboardSummaryView,
    LowStockReportView,
    MovementReportView,
    StockSummaryReportView,
    ValuationReportView,
)
from apps.inventory.views import (
    CategoryViewSet,
    ProductViewSet,
    StockLevelViewSet,
    StockMovementViewSet,
    SupplierViewSet,
    WarehouseViewSet,
)

router = SimpleRouter()
router.register("categories", CategoryViewSet, basename="category")
router.register("products", ProductViewSet, basename="product")
router.register("warehouses", WarehouseViewSet, basename="warehouse")
router.register("suppliers", SupplierViewSet, basename="supplier")
router.register("movements", StockMovementViewSet, basename="movement")
router.register("stock-levels", StockLevelViewSet, basename="stock-level")

urlpatterns = [
    path("", include(router.urls)),
    path("reports/stock-summary/", StockSummaryReportView.as_view(), name="report-stock-summary"),
    path("reports/low-stock/", LowStockReportView.as_view(), name="report-low-stock"),
    path("reports/movements/", MovementReportView.as_view(), name="report-movements"),
    path("reports/valuation/", ValuationReportView.as_view(), name="report-valuation"),
    path("dashboard/summary/", DashboardSummaryView.as_view(), name="dashboard-summary"),
]
