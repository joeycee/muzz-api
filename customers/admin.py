from django.contrib import admin

from customers.models import Customer


@admin.register(Customer)
class CustomerAdmin(admin.ModelAdmin):
    list_display = ("full_name", "email", "phone", "company_name", "created_at")
    search_fields = ("full_name", "email", "phone", "company_name")
    list_filter = ("created_at",)
