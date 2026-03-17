from datetime import datetime, time
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models

from core.models import TimeStampedModel
from customers.models import Customer


class PerformanceOption(TimeStampedModel):
    name = models.CharField(max_length=255)
    slug = models.SlugField(unique=True)
    description = models.TextField(blank=True)
    price = models.DecimalField(max_digits=10, decimal_places=2)
    duration = models.DurationField()
    active = models.BooleanField(default=True)

    image = models.ImageField(upload_to="performance_options/", blank=True, null=True)


    class Meta:
        ordering = ["price", "name"]

    def __str__(self) -> str:
        return self.name


class AvailabilitySlot(TimeStampedModel):
    date = models.DateField()
    start_time = models.TimeField(blank=True, null=True)
    end_time = models.TimeField(blank=True, null=True)
    is_all_day = models.BooleanField(default=False)
    is_available = models.BooleanField(default=False)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["date", "start_time"]
        verbose_name = "Manual unavailable slot"
        verbose_name_plural = "Manual unavailable slots"
        constraints = [
            models.UniqueConstraint(
                fields=["date", "start_time", "end_time", "is_all_day"],
                name="unique_availability_window",
            )
        ]

    def __str__(self) -> str:
        if self.is_all_day:
            return f"{self.date} (blocked all day)"
        return f"{self.date} {self.start_time}-{self.end_time} (blocked)"

    @property
    def display_window(self) -> str:
        if self.is_all_day:
            return "All day"
        return f"{self.start_time.strftime('%-I:%M%p').lower()}-{self.end_time.strftime('%-I:%M%p').lower()}"

    def clean(self):
        self.is_available = False
        if self.is_all_day:
            self.start_time = None
            self.end_time = None
            return
        if not self.start_time or not self.end_time:
            raise ValidationError("Start and end time are required unless the block is all day.")
        if self.end_time <= self.start_time:
            raise ValidationError("End time must be after start time.")

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)


class Booking(TimeStampedModel):
    class PaymentStatus(models.TextChoices):
        UNPAID = "unpaid", "Unpaid"
        PENDING = "pending", "Pending"
        PARTIALLY_PAID = "partially_paid", "Partially paid"
        PAID = "paid", "Paid"
        FAILED = "failed", "Failed"
        REFUNDED = "refunded", "Refunded"

    class BookingStatus(models.TextChoices):
        INQUIRY = "inquiry", "Inquiry"
        RESERVED = "reserved", "Reserved"
        CONFIRMED = "confirmed", "Confirmed"
        COMPLETED = "completed", "Completed"
        CANCELLED = "cancelled", "Cancelled"

    customer = models.ForeignKey(
        Customer,
        on_delete=models.PROTECT,
        related_name="bookings",
        blank=True,
        null=True,
    )
    customer_name = models.CharField(max_length=255)
    email = models.EmailField()
    phone = models.CharField(max_length=50)
    event_date = models.DateField()
    event_time = models.TimeField()
    venue = models.CharField(max_length=255)
    location = models.CharField(max_length=255, blank=True)
    performance_option = models.ForeignKey(
        PerformanceOption,
        on_delete=models.PROTECT,
        related_name="bookings",
    )
    notes = models.TextField(blank=True)
    total_price = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0.00"), blank=True)
    deposit_amount = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0.00"), blank=True)
    payment_status = models.CharField(
        max_length=20,
        choices=PaymentStatus.choices,
        default=PaymentStatus.UNPAID,
    )
    booking_status = models.CharField(
        max_length=20,
        choices=BookingStatus.choices,
        default=BookingStatus.INQUIRY,
    )

    class Meta:
        ordering = ["event_date", "event_time"]

    def __str__(self) -> str:
        return f"{self.customer_name} - {self.performance_option.name} on {self.event_date}"

    @property
    def event_start(self):
        return datetime.combine(self.event_date, self.event_time)

    @property
    def event_end(self):
        return self.event_start + self.performance_option.duration

    @property
    def blocks_calendar(self) -> bool:
        return (
            self.booking_status in {self.BookingStatus.CONFIRMED, self.BookingStatus.COMPLETED}
            and self.payment_status in {self.PaymentStatus.PARTIALLY_PAID, self.PaymentStatus.PAID}
        )

    @property
    def calendar_summary(self) -> str:
        return (
            f"Booked {self.event_start.strftime('%-I:%M%p').lower()}-"
            f"{self.event_end.strftime('%-I:%M%p').lower()} at {self.venue}"
        )

    def calculate_deposit_amount(self) -> Decimal:
        deposit_percent = Decimal(settings.BOOKING_DEPOSIT_PERCENTAGE) / Decimal("100")
        return (self.total_price * deposit_percent).quantize(Decimal("0.01"))

    def save(self, *args, **kwargs):
        self.total_price = self.total_price or self.performance_option.price
        if not self.deposit_amount:
            self.deposit_amount = self.calculate_deposit_amount()
        super().save(*args, **kwargs)

    def clean(self):
        from bookings.services import validate_booking_availability

        validate_booking_availability(
            event_date=self.event_date,
            event_time=self.event_time,
            performance_option=self.performance_option,
            venue=self.venue,
            booking_id=self.pk,
        )
