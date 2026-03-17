from django.db import models

from bookings.models import Booking
from core.models import TimeStampedModel
from shop.models import Order


class Payment(TimeStampedModel):
    class PaymentType(models.TextChoices):
        BOOKING_DEPOSIT = "booking_deposit", "Booking deposit"
        PRODUCT_ORDER = "product_order", "Product order"

    class Status(models.TextChoices):
        CREATED = "created", "Created"
        PENDING = "pending", "Pending"
        SUCCEEDED = "succeeded", "Succeeded"
        FAILED = "failed", "Failed"
        EXPIRED = "expired", "Expired"
        REFUNDED = "refunded", "Refunded"
        CANCELED = "canceled", "Canceled"

    stripe_payment_intent_id = models.CharField(max_length=255, blank=True)
    stripe_checkout_session_id = models.CharField(max_length=255, blank=True)
    stripe_checkout_url = models.URLField(blank=True)
    receipt_number = models.CharField(max_length=50, blank=True)
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    currency = models.CharField(max_length=10, default="usd")
    payment_type = models.CharField(max_length=30, choices=PaymentType.choices)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.CREATED)
    booking = models.ForeignKey(
        Booking,
        on_delete=models.CASCADE,
        related_name="payments",
        blank=True,
        null=True,
    )
    order = models.ForeignKey(
        Order,
        on_delete=models.CASCADE,
        related_name="payments",
        blank=True,
        null=True,
    )
    webhook_event_id = models.CharField(max_length=255, blank=True)
    metadata = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.CheckConstraint(
                condition=(
                    (models.Q(booking__isnull=False) & models.Q(order__isnull=True))
                    | (models.Q(booking__isnull=True) & models.Q(order__isnull=False))
                ),
                name="payment_has_single_target",
            ),
            models.UniqueConstraint(
                fields=["stripe_payment_intent_id"],
                condition=~models.Q(stripe_payment_intent_id=""),
                name="payment_unique_payment_intent_id",
            ),
            models.UniqueConstraint(
                fields=["stripe_checkout_session_id"],
                condition=~models.Q(stripe_checkout_session_id=""),
                name="payment_unique_checkout_session_id",
            ),
            models.UniqueConstraint(
                fields=["receipt_number"],
                condition=~models.Q(receipt_number=""),
                name="payment_unique_receipt_number",
            ),
        ]

    def __str__(self) -> str:
        target = self.booking_id or self.order_id
        return f"{self.payment_type} #{target} ({self.status})"


class StripeWebhookEvent(TimeStampedModel):
    stripe_event_id = models.CharField(max_length=255, unique=True)
    event_type = models.CharField(max_length=255)
    payment = models.ForeignKey(
        Payment,
        on_delete=models.SET_NULL,
        related_name="webhook_events",
        blank=True,
        null=True,
    )
    processed = models.BooleanField(default=False)
    payload = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"{self.event_type} ({self.stripe_event_id})"
