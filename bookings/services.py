import calendar
from collections import defaultdict
from dataclasses import dataclass
from datetime import date as date_type
from datetime import datetime, time, timedelta
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.urls import reverse

from bookings.models import AvailabilitySlot, Booking, PerformanceOption
from customers.models import Customer


@dataclass
class CalendarEntry:
    kind: str
    label: str
    starts_at: datetime | None
    ends_at: datetime | None
    admin_url: str
    obj: object


def get_or_create_customer(*, full_name: str, email: str, phone: str) -> Customer:
    customer, _ = Customer.objects.update_or_create(
        email=email,
        defaults={
            "full_name": full_name,
            "phone": phone,
        },
    )
    return customer


def booking_end_time(event_date, event_time, performance_option: PerformanceOption):
    start = datetime.combine(event_date, event_time)
    return start + performance_option.duration


def overlaps(*, start_a, end_a, start_b, end_b):
    return start_a < end_b and end_a > start_b


def get_booking_conflict_scope() -> str:
    scope = getattr(settings, "BOOKING_CONFLICT_SCOPE", "venue")
    if scope not in {"venue", "global", "both"}:
        return "venue"
    return scope


def get_manual_blocks_queryset():
    return AvailabilitySlot.objects.filter(is_available=False)


def get_calendar_blocking_bookings_queryset():
    return Booking.objects.select_related("performance_option").filter(
        booking_status__in=[Booking.BookingStatus.CONFIRMED, Booking.BookingStatus.COMPLETED],
        payment_status__in=[Booking.PaymentStatus.PARTIALLY_PAID, Booking.PaymentStatus.PAID],
    )


def block_window(block: AvailabilitySlot):
    if block.is_all_day:
        return datetime.combine(block.date, time.min), datetime.combine(block.date, time.max)
    return datetime.combine(block.date, block.start_time), datetime.combine(block.date, block.end_time)


def validate_booking_availability(*, event_date, event_time, performance_option, venue, booking_id=None):
    slot_start = datetime.combine(event_date, event_time)
    slot_end = booking_end_time(event_date, event_time, performance_option)

    manual_blocks = get_manual_blocks_queryset().filter(date=event_date)
    for manual_block in manual_blocks:
        blocked_start, blocked_end = block_window(manual_block)
        if overlaps(start_a=slot_start, end_a=slot_end, start_b=blocked_start, end_b=blocked_end):
            raise ValidationError("The selected date and time has been manually blocked in the calendar.")

    conflict_scope = get_booking_conflict_scope()
    blocking_bookings = get_calendar_blocking_bookings_queryset().exclude(pk=booking_id).filter(event_date=event_date)
    for booking in blocking_bookings:
        existing_start = datetime.combine(booking.event_date, booking.event_time)
        existing_end = booking.event_end
        same_venue = booking.venue.strip().lower() == venue.strip().lower()
        if conflict_scope == "venue" and not same_venue:
            continue
        if overlaps(
            start_a=slot_start,
            end_a=slot_end,
            start_b=existing_start,
            end_b=existing_end,
        ):
            if conflict_scope == "venue":
                raise ValidationError("This venue is already booked for the selected time.")
            raise ValidationError("Another confirmed booking already occupies the selected time.")


@transaction.atomic
def create_booking(*, validated_data):
    performance_option = validated_data["performance_option"]
    validate_booking_availability(
        event_date=validated_data["event_date"],
        event_time=validated_data["event_time"],
        performance_option=performance_option,
        venue=validated_data["venue"],
    )
    customer = get_or_create_customer(
        full_name=validated_data["customer_name"],
        email=validated_data["email"],
        phone=validated_data["phone"],
    )
    total_price = performance_option.price
    deposit_percentage = Decimal(settings.BOOKING_DEPOSIT_PERCENTAGE) / Decimal("100")
    deposit_amount = (total_price * deposit_percentage).quantize(Decimal("0.01"))
    booking = Booking(
        customer=customer,
        total_price=total_price,
        deposit_amount=deposit_amount,
        booking_status=Booking.BookingStatus.RESERVED,
        payment_status=Booking.PaymentStatus.PENDING,
        **validated_data,
    )
    booking.full_clean()
    booking.save()
    return booking


def get_day_calendar_entries(target_date: date_type):
    entries: list[CalendarEntry] = []
    bookings = list(get_calendar_blocking_bookings_queryset().filter(event_date=target_date).order_by("event_time"))
    blocks = list(get_manual_blocks_queryset().filter(date=target_date).order_by("start_time", "created_at"))

    for booking in bookings:
        entries.append(
            CalendarEntry(
                kind="booking",
                label=booking.calendar_summary,
                starts_at=booking.event_start,
                ends_at=booking.event_end,
                admin_url=reverse("admin:bookings_booking_change", args=[booking.pk]),
                obj=booking,
            )
        )
    for block in blocks:
        block_start, block_end = block_window(block)
        window_label = "Blocked all day" if block.is_all_day else (
            f"Blocked {block_start.strftime('%-I:%M%p').lower()}-{block_end.strftime('%-I:%M%p').lower()}"
        )
        suffix = f" ({block.notes})" if block.notes else ""
        entries.append(
            CalendarEntry(
                kind="block",
                label=f"{window_label}{suffix}",
                starts_at=None if block.is_all_day else block_start,
                ends_at=None if block.is_all_day else block_end,
                admin_url=reverse("admin:bookings_availabilityslot_change", args=[block.pk]),
                obj=block,
            )
        )

    entries.sort(key=lambda entry: (entry.starts_at or datetime.combine(target_date, time.min), entry.kind))
    return entries


def get_availability_for_date(target_date):
    bookings = list(get_calendar_blocking_bookings_queryset().filter(event_date=target_date).order_by("event_time"))
    blocks = list(get_manual_blocks_queryset().filter(date=target_date).order_by("start_time", "created_at"))
    return {
        "date": target_date,
        "blocks": blocks,
        "bookings": bookings,
        "conflict_scope": get_booking_conflict_scope(),
        "default_rule": "available_by_default",
    }


def _month_bounds(year: int, month: int):
    first_day = date_type(year, month, 1)
    _, last_day_number = calendar.monthrange(year, month)
    last_day = date_type(year, month, last_day_number)
    return first_day, last_day


def build_admin_calendar_month(*, year: int, month: int):
    first_day, last_day = _month_bounds(year, month)
    calendar_dates = calendar.Calendar(firstweekday=0).monthdatescalendar(year, month)
    booking_map = defaultdict(list)
    block_map = defaultdict(list)

    bookings = get_calendar_blocking_bookings_queryset().filter(event_date__range=(first_day, last_day))
    blocks = get_manual_blocks_queryset().filter(date__range=(first_day, last_day))

    for booking in bookings:
        booking_map[booking.event_date].append(booking)
    for block in blocks:
        block_map[block.date].append(block)

    weeks = []
    for week in calendar_dates:
        days = []
        for day in week:
            day_bookings = sorted(booking_map.get(day, []), key=lambda booking: booking.event_time)
            day_blocks = sorted(
                block_map.get(day, []),
                key=lambda block: (block.start_time or time.min, block.created_at),
            )
            has_all_day_block = any(block.is_all_day for block in day_blocks)
            if has_all_day_block:
                status = "blocked"
            elif day_bookings and day_blocks:
                status = "mixed"
            elif day_bookings:
                status = "booked"
            elif day_blocks:
                status = "partial"
            else:
                status = "available"

            entries = [
                {
                    "kind": "booking",
                    "label": booking.calendar_summary,
                    "admin_url": reverse("admin:bookings_booking_change", args=[booking.pk]),
                }
                for booking in day_bookings
            ]
            entries += [
                {
                    "kind": "block",
                    "label": "Blocked all day" if block.is_all_day else f"Blocked {block.display_window}",
                    "admin_url": reverse("admin:bookings_availabilityslot_change", args=[block.pk]),
                }
                for block in day_blocks
            ]

            days.append(
                {
                    "date": day,
                    "in_month": day.month == month,
                    "status": status,
                    "bookings": day_bookings,
                    "blocks": day_blocks,
                    "entries": entries,
                    "detail_url": reverse(
                        "admin:bookings_booking_calendar_day",
                        kwargs={"year": day.year, "month": day.month, "day": day.day},
                    ),
                }
            )
        weeks.append(days)

    previous_month = (first_day - timedelta(days=1)).replace(day=1)
    next_month = (last_day + timedelta(days=1)).replace(day=1)
    return {
        "month_label": first_day.strftime("%B %Y"),
        "year": year,
        "month": month,
        "weeks": weeks,
        "today": date_type.today(),
        "previous_month": previous_month,
        "next_month": next_month,
    }
