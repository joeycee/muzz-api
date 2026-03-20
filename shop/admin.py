from django.contrib import admin

from shop.models import DigitalTrack, Order, OrderItem, Product, ProductImage


class OrderItemInline(admin.TabularInline):
    model = OrderItem
    extra = 0
    autocomplete_fields = ("product",)
    fields = ("product", "quantity", "size", "unit_price", "line_total")


class ProductImageInline(admin.TabularInline):
    model = ProductImage
    extra = 1
    fields = ("image", "alt_text", "sort_order", "is_primary")


class DigitalTrackInline(admin.TabularInline):
    model = DigitalTrack
    extra = 1
    fields = ("track_number", "title", "file", "artwork", "duration_seconds", "notes")


@admin.register(Product)
class ProductAdmin(admin.ModelAdmin):
    list_display = ("name", "product_type", "size_profile", "price", "stock", "active")
    list_filter = ("active", "product_type", "size_profile")
    search_fields = ("name", "description")
    prepopulated_fields = {"slug": ("name",)}
    inlines = [ProductImageInline, DigitalTrackInline]


@admin.register(Order)
class OrderAdmin(admin.ModelAdmin):
    list_display = ("id", "customer_name", "total_amount", "order_status", "payment_status", "created_at")
    list_filter = ("order_status", "payment_status", "created_at")
    search_fields = ("customer_name", "email", "phone")
    inlines = [OrderItemInline]
    autocomplete_fields = ("customer",)
