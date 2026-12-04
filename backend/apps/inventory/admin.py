from django.contrib import admin

from apps.inventory.models import Category, Product, Supplier, Warehouse

admin.site.register(Category)
admin.site.register(Product)
admin.site.register(Warehouse)
admin.site.register(Supplier)
