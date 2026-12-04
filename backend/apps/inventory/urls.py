"""URL routing for inventory resources under /api/v1/."""

from django.urls import include, path
from rest_framework.routers import SimpleRouter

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
]
