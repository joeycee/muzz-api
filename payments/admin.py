from django.contrib import admin

from payments.models import Payment


@admin.register(Payment)
class PaymentAdmin(admin.ModelAdmin):
    list_display = ("id", "payment_type", "amount", "currency", "status", "booking", "order", "created_at")
    list_filter = ("payment_type", "status", "currency")
    search_fields = ("stripe_payment_intent_id", "stripe_checkout_session_id", "webhook_event_id")
    autocomplete_fields = ("booking", "order")
