from datetime import date as date_type

from django.contrib import admin
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils.html import format_html
from django.utils.http import urlencode

from bookings.models import AvailabilitySlot, Booking, PerformanceOption
from bookings.services import build_admin_calendar_month, get_day_calendar_entries


@admin.register(PerformanceOption)
class PerformanceOptionAdmin(admin.ModelAdmin):
    list_display = ("name", "price", "duration", "active")
    list_filter = ("active",)
    prepopulated_fields = {"slug": ("name",)}
    search_fields = ("name", "description")


@admin.register(AvailabilitySlot)
class AvailabilitySlotAdmin(admin.ModelAdmin):
    list_display = ("date", "display_block_window", "is_all_day", "notes")
    list_filter = ("is_all_day", "date")
    search_fields = ("notes",)
    exclude = ("is_available",)

    def display_block_window(self, obj):
        return obj.display_window

    display_block_window.short_description = "Blocked window"

    def get_changeform_initial_data(self, request):
        initial = super().get_changeform_initial_data(request)
        initial_date = request.GET.get("date")
        if initial_date:
            initial["date"] = initial_date
        return initial


@admin.register(Booking)
class BookingAdmin(admin.ModelAdmin):
    change_list_template = "admin/bookings/booking/change_list.html"
    list_display = (
        "customer_name",
        "performance_option",
        "event_date",
        "event_time",
        "venue",
        "booking_status",
        "payment_status",
        "calendar_state",
    )
    list_filter = ("booking_status", "payment_status", "event_date")
    search_fields = ("customer_name", "email", "phone", "venue", "location")
    autocomplete_fields = ("customer",)

    def calendar_state(self, obj):
        if obj.blocks_calendar:
            return format_html(
                '<span style="color:{};font-weight:600;">{}</span>',
                "#6ecb7f",
                "Blocking calendar",
            )
        return format_html(
            '<span style="color:{};">{}</span>',
            "#d2c7a0",
            "Pending only",
        )

    calendar_state.short_description = "Calendar effect"

    def get_urls(self):
        urls = super().get_urls()
        custom_urls = [
            path(
                "calendar/",
                self.admin_site.admin_view(self.calendar_view),
                name="bookings_booking_calendar",
            ),
            path(
                "calendar/<int:year>/<int:month>/",
                self.admin_site.admin_view(self.calendar_view),
                name="bookings_booking_calendar_month",
            ),
            path(
                "calendar/day/<int:year>/<int:month>/<int:day>/",
                self.admin_site.admin_view(self.calendar_day_view),
                name="bookings_booking_calendar_day",
            ),
        ]
        return custom_urls + urls

    def changelist_view(self, request, extra_context=None):
        extra_context = extra_context or {}
        extra_context["calendar_url"] = reverse("admin:bookings_booking_calendar")
        return super().changelist_view(request, extra_context=extra_context)

    def calendar_view(self, request, year=None, month=None):
        today = date_type.today()
        target_year = year or today.year
        target_month = month or today.month
        calendar_context = build_admin_calendar_month(year=target_year, month=target_month)
        context = {
            **self.admin_site.each_context(request),
            "title": "Bookings calendar",
            "opts": self.model._meta,
            "calendar": calendar_context,
            "has_view_permission": self.has_view_permission(request),
            "add_block_url": f"{reverse('admin:bookings_availabilityslot_add')}?{urlencode({'date': today.isoformat()})}",
        }
        return TemplateResponse(request, "admin/bookings/calendar.html", context)

    def calendar_day_view(self, request, year, month, day):
        target_date = date_type(year, month, day)
        entries = get_day_calendar_entries(target_date)
        context = {
            **self.admin_site.each_context(request),
            "title": f"Calendar details for {target_date.strftime('%B %-d, %Y')}",
            "opts": self.model._meta,
            "target_date": target_date,
            "entries": entries,
            "calendar_url": reverse("admin:bookings_booking_calendar_month", args=[year, month]),
            "add_block_url": f"{reverse('admin:bookings_availabilityslot_add')}?{urlencode({'date': target_date.isoformat()})}",
        }
        return TemplateResponse(request, "admin/bookings/calendar_day.html", context)
