from django.contrib import admin

from core.models import Testimonial

admin.site.site_header = "Mitch Backend Admin"
admin.site.site_title = "Mitch Admin"
admin.site.index_title = "Operations"


@admin.register(Testimonial)
class TestimonialAdmin(admin.ModelAdmin):
    list_display = ("name", "rating", "active", "sort_order", "created_at")
    list_filter = ("active", "rating", "created_at")
    search_fields = ("name", "description")
    list_editable = ("active", "sort_order")
