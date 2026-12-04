"""Tenant-scoped inventory report and dashboard summary views using DB aggregation."""

from decimal import ROUND_HALF_UP, Decimal

from django.db.models import Case, DecimalField, ExpressionWrapper, F, Sum, Value, When
from django.db.models.functions import Coalesce
from django_filters.rest_framework import DjangoFilterBackend
from drf_spectacular.utils import extend_schema
from rest_framework import filters, generics, permissions, status
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.permissions import IsManagerOrAbove, IsStaffOrAbove
from apps.core.views import TenantMixin
from apps.inventory.filters import (
    LowStockFilter,
    MovementReportFilter,
    StockSummaryFilter,
    ValuationFilter,
)
from apps.inventory.models import Product, StockLevel, StockMovement
from apps.inventory.report_serializers import (
    DashboardSummarySerializer,
    LowStockResponseSerializer,
    LowStockRowSerializer,
    StockSummaryResponseSerializer,
    StockSummaryRowSerializer,
    ValuationResponseSerializer,
    ValuationRowSerializer,
    WarehouseTotalSerializer,
)
from apps.inventory.serializers import StockMovementSerializer

ZERO_QTY = Decimal("0.000")
ZERO_COST = Decimal("0.0000")
ZERO_VALUE = Decimal("0.000000")
MONEY_QUANT = Decimal("0.01")

VALUE_EXPR = ExpressionWrapper(
    F("quantity") * F("avg_cost"),
    output_field=DecimalField(max_digits=18, decimal_places=6),
)


class StockSummaryReportView(TenantMixin, generics.ListAPIView):
    """Per-warehouse stock breakdown with DB-computed row values and warehouse totals."""

    serializer_class = StockSummaryRowSerializer
    permission_classes = [permissions.IsAuthenticated, IsManagerOrAbove]
    filterset_class = StockSummaryFilter
    ordering_fields = ["quantity", "avg_cost", "value", "warehouse__name", "product__sku"]
    ordering = ["warehouse__name", "product__sku"]

    def get_queryset(self):
        return (
            StockLevel.objects.filter(company=self.get_company())
            .select_related("product", "product__category", "warehouse")
            .annotate(value=VALUE_EXPR)
        )

    @extend_schema(responses=StockSummaryResponseSerializer)
    def get(self, request, *args, **kwargs):
        filtered_qs = self.filter_queryset(self.get_queryset())
        page = self.paginate_queryset(filtered_qs)
        items = page if page is not None else filtered_qs
        rows = self.get_serializer(items, many=True).data

        warehouse_totals_qs = (
            filtered_qs.values("warehouse_id", "warehouse__name", "warehouse__code")
            .annotate(
                total_quantity=Coalesce(Sum("quantity"), Value(ZERO_QTY)),
                total_value=Coalesce(Sum(VALUE_EXPR), Value(ZERO_VALUE)),
            )
            .order_by("warehouse__name")
        )
        warehouse_totals = WarehouseTotalSerializer(warehouse_totals_qs, many=True).data

        if page is not None:
            response = self.get_paginated_response(rows)
            response.data["warehouse_totals"] = warehouse_totals
            return response

        return Response(
            {
                "count": len(rows),
                "next": None,
                "previous": None,
                "results": rows,
                "warehouse_totals": warehouse_totals,
            }
        )


class LowStockReportView(TenantMixin, generics.ListAPIView):
    """Active products whose total on-hand quantity across all warehouses <= reorder_level."""

    serializer_class = LowStockRowSerializer
    permission_classes = [permissions.IsAuthenticated, IsManagerOrAbove]
    filterset_class = LowStockFilter
    ordering_fields = ["shortfall", "total_quantity", "reorder_level", "sku", "name"]
    ordering = ["-shortfall", "sku"]

    def get_queryset(self):
        return (
            Product.objects.filter(company=self.get_company(), is_active=True)
            .select_related("category")
            .annotate(
                total_quantity=Coalesce(Sum("stock_levels__quantity"), Value(ZERO_QTY)),
            )
            .annotate(
                shortfall=ExpressionWrapper(
                    F("reorder_level") - F("total_quantity"),
                    output_field=DecimalField(max_digits=14, decimal_places=3),
                )
            )
            .filter(total_quantity__lte=F("reorder_level"))
        )

    @extend_schema(responses=LowStockResponseSerializer)
    def get(self, request, *args, **kwargs):
        return super().get(request, *args, **kwargs)


class MovementReportView(TenantMixin, generics.ListAPIView):
    """Paginated movement history report with date_from/date_to, type, product, warehouse."""

    serializer_class = StockMovementSerializer
    permission_classes = [permissions.IsAuthenticated, IsManagerOrAbove]
    filterset_class = MovementReportFilter
    search_fields = ["reference_no"]
    ordering_fields = ["created_at"]
    ordering = ["-created_at", "-id"]

    def get_queryset(self):
        return StockMovement.objects.filter(company=self.get_company()).select_related(
            "product",
            "from_warehouse",
            "to_warehouse",
            "supplier",
            "created_by",
        )


class ValuationReportView(TenantMixin, generics.ListAPIView):
    """Inventory valuation by product across warehouses using weighted average cost."""

    serializer_class = ValuationRowSerializer
    permission_classes = [permissions.IsAuthenticated, IsManagerOrAbove]
    filter_backends = [DjangoFilterBackend]
    filterset_class = ValuationFilter
    ordering_fields = ["total_quantity", "weighted_avg_cost", "total_value", "product__sku"]
    ordering = ["product__sku"]

    def get_queryset(self):
        return StockLevel.objects.filter(company=self.get_company())

    @extend_schema(responses=ValuationResponseSerializer)
    def get(self, request, *args, **kwargs):
        filtered_qs = self.filter_queryset(self.get_queryset())

        grouped_qs = (
            filtered_qs.values(
                "product_id",
                "product__sku",
                "product__name",
                "product__category_id",
                "product__category__name",
            )
            .annotate(
                total_quantity=Coalesce(Sum("quantity"), Value(ZERO_QTY)),
                raw_total_value=Coalesce(Sum(VALUE_EXPR), Value(ZERO_VALUE)),
            )
            .annotate(
                weighted_avg_cost=Case(
                    When(total_quantity=ZERO_QTY, then=Value(ZERO_COST)),
                    default=ExpressionWrapper(
                        F("raw_total_value") / F("total_quantity"),
                        output_field=DecimalField(max_digits=14, decimal_places=4),
                    ),
                    output_field=DecimalField(max_digits=14, decimal_places=4),
                ),
                total_value=ExpressionWrapper(
                    F("raw_total_value"),
                    output_field=DecimalField(max_digits=18, decimal_places=2),
                ),
            )
        )
        grouped_qs = filters.OrderingFilter().filter_queryset(request, grouped_qs, self)

        page = self.paginate_queryset(grouped_qs)
        items = page if page is not None else grouped_qs
        rows = self.get_serializer(items, many=True).data

        grand = filtered_qs.aggregate(
            grand_total_quantity=Coalesce(Sum("quantity"), Value(ZERO_QTY)),
            grand_total_value=Coalesce(Sum(VALUE_EXPR), Value(ZERO_VALUE)),
        )
        grand_qty = grand["grand_total_quantity"].quantize(ZERO_QTY, rounding=ROUND_HALF_UP)
        grand_val = grand["grand_total_value"].quantize(MONEY_QUANT, rounding=ROUND_HALF_UP)

        if page is not None:
            response = self.get_paginated_response(rows)
            response.data["grand_total_quantity"] = str(grand_qty)
            response.data["grand_total_value"] = str(grand_val)
            return response

        return Response(
            {
                "count": len(rows),
                "next": None,
                "previous": None,
                "results": rows,
                "grand_total_quantity": str(grand_qty),
                "grand_total_value": str(grand_val),
            }
        )


class DashboardSummaryView(TenantMixin, APIView):
    """Lightweight operations overview accessible to all authenticated company roles."""

    permission_classes = [permissions.IsAuthenticated, IsStaffOrAbove]

    @extend_schema(responses=DashboardSummarySerializer)
    def get(self, request):
        company = self.get_company()

        total_skus = Product.objects.filter(company=company, is_active=True).count()

        total_stock_value_raw = StockLevel.objects.filter(company=company).aggregate(
            total=Coalesce(Sum(VALUE_EXPR), Value(ZERO_VALUE))
        )["total"]
        total_stock_value = total_stock_value_raw.quantize(MONEY_QUANT, rounding=ROUND_HALF_UP)

        low_stock_count = (
            Product.objects.filter(company=company, is_active=True)
            .annotate(total_quantity=Coalesce(Sum("stock_levels__quantity"), Value(ZERO_QTY)))
            .filter(total_quantity__lte=F("reorder_level"))
            .count()
        )

        recent_movements = (
            StockMovement.objects.filter(company=company)
            .select_related("product", "from_warehouse", "to_warehouse", "supplier", "created_by")
            .order_by("-created_at", "-id")[:10]
        )

        serializer = DashboardSummarySerializer(
            {
                "total_skus": total_skus,
                "total_stock_value": total_stock_value,
                "low_stock_count": low_stock_count,
                "recent_movements": recent_movements,
            }
        )
        return Response(serializer.data, status=status.HTTP_200_OK)
