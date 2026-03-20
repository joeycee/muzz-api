from decimal import Decimal
from datetime import datetime, timezone as dt_timezone
import logging

from django.conf import settings
from django.db import transaction
from django.utils import timezone

import stripe

from bookings.models import Booking
from notifications.services import (
    send_booking_alert_email,
    send_booking_confirmation_email,
    send_order_alert_email,
    send_order_confirmation_email,
)
from payments.models import Payment, StripeWebhookEvent
from shop.models import Order
from shop.services import reserve_order_stock, restore_order_stock

logger = logging.getLogger(__name__)


def _stripe_client():
    stripe.api_key = settings.STRIPE_SECRET_KEY
    return stripe


def _money_to_cents(amount: Decimal) -> int:
    return int((amount * Decimal("100")).quantize(Decimal("1")))


def _build_success_url(resource_type: str, resource_id: int) -> str:
    return (
        f"{settings.FRONTEND_BASE_URL}/{resource_type}/{resource_id}"
        "?payment=success&session_id={CHECKOUT_SESSION_ID}"
    )


def _build_cancel_url(resource_type: str, resource_id: int) -> str:
    return f"{settings.FRONTEND_BASE_URL}/{resource_type}/{resource_id}?payment=cancelled"


def generate_receipt_number(payment: Payment) -> str:
    prefix = "BKG" if payment.payment_type == Payment.PaymentType.BOOKING_DEPOSIT else "ORD"
    year = payment.created_at.year if payment.created_at else timezone.now().year
    return f"{prefix}-{year}-{payment.pk:06d}"


def ensure_receipt_number(payment: Payment) -> Payment:
    if payment.receipt_number:
        return payment
    payment.receipt_number = generate_receipt_number(payment)
    payment.save(update_fields=["receipt_number", "updated_at"])
    return payment


def get_reusable_pending_payment(*, booking=None, order=None):
    filters = {"status__in": [Payment.Status.CREATED, Payment.Status.PENDING]}
    if booking is not None:
        filters["booking"] = booking
        filters["payment_type"] = Payment.PaymentType.BOOKING_DEPOSIT
    if order is not None:
        filters["order"] = order
        filters["payment_type"] = Payment.PaymentType.PRODUCT_ORDER

    return (
        Payment.objects.filter(**filters)
        .exclude(stripe_checkout_session_id="")
        .order_by("-created_at")
        .first()
    )


def _create_checkout_session_for_payment(*, payment: Payment, customer_email: str, success_url: str, cancel_url: str, line_items: list[dict]):
    session = _stripe_client().checkout.Session.create(
        mode="payment",
        payment_method_types=["card"],
        success_url=success_url,
        cancel_url=cancel_url,
        customer_email=customer_email,
        payment_intent_data={
            "metadata": {
                "payment_id": payment.id,
                "payment_type": payment.payment_type,
                "booking_id": payment.booking_id or "",
                "order_id": payment.order_id or "",
            }
        },
        metadata={
            "payment_id": payment.id,
            "payment_type": payment.payment_type,
            "booking_id": payment.booking_id or "",
            "order_id": payment.order_id or "",
        },
        line_items=line_items,
    )
    payment.status = Payment.Status.PENDING
    payment.stripe_checkout_session_id = session.id
    payment.stripe_checkout_url = session.url or ""
    payment.metadata = {
        **payment.metadata,
        "checkout_expires_at": session.expires_at,
    }
    payment.save(
        update_fields=[
            "status",
            "stripe_checkout_session_id",
            "stripe_checkout_url",
            "metadata",
            "updated_at",
        ]
    )
    return {
        "checkout_session_id": session.id,
        "checkout_url": session.url,
        "payment_id": payment.id,
        "reused": False,
        "expires_at": datetime.fromtimestamp(session.expires_at, tz=dt_timezone.utc)
        if getattr(session, "expires_at", None)
        else None,
    }


@transaction.atomic
def create_booking_checkout_session(*, booking: Booking):
    if booking.payment_status in {Booking.PaymentStatus.PARTIALLY_PAID, Booking.PaymentStatus.PAID}:
        raise ValueError("This booking deposit has already been paid.")

    existing_payment = get_reusable_pending_payment(booking=booking)
    if existing_payment:
        return {
            "checkout_session_id": existing_payment.stripe_checkout_session_id,
            "checkout_url": existing_payment.stripe_checkout_url,
            "payment_id": existing_payment.id,
            "reused": True,
            "expires_at": None,
        }

    payment = Payment.objects.create(
        booking=booking,
        amount=booking.deposit_amount,
        currency=settings.STRIPE_CURRENCY,
        payment_type=Payment.PaymentType.BOOKING_DEPOSIT,
        status=Payment.Status.CREATED,
        metadata={"booking_id": booking.id},
    )
    return _create_checkout_session_for_payment(
        payment=payment,
        customer_email=booking.email,
        success_url=_build_success_url("bookings", booking.id),
        cancel_url=_build_cancel_url("bookings", booking.id),
        line_items=[
            {
                "quantity": 1,
                "price_data": {
                    "currency": settings.STRIPE_CURRENCY,
                    "unit_amount": _money_to_cents(booking.deposit_amount),
                    "product_data": {
                        "name": f"{booking.performance_option.name} deposit",
                        "description": f"Deposit for booking #{booking.id}",
                    },
                },
            }
        ],
    )


@transaction.atomic
def create_order_checkout_session(*, order: Order):
    if order.payment_status == Order.PaymentStatus.PAID:
        raise ValueError("This order has already been paid.")

    existing_payment = get_reusable_pending_payment(order=order)
    if existing_payment:
        return {
            "checkout_session_id": existing_payment.stripe_checkout_session_id,
            "checkout_url": existing_payment.stripe_checkout_url,
            "payment_id": existing_payment.id,
            "reused": True,
            "expires_at": None,
        }

    reserve_order_stock(order)
    payment = Payment.objects.create(
        order=order,
        amount=order.total_amount,
        currency=settings.STRIPE_CURRENCY,
        payment_type=Payment.PaymentType.PRODUCT_ORDER,
        status=Payment.Status.CREATED,
        metadata={"order_id": order.id},
    )
    return _create_checkout_session_for_payment(
        payment=payment,
        customer_email=order.email,
        success_url=_build_success_url("orders", order.id),
        cancel_url=_build_cancel_url("orders", order.id),
        line_items=[
            {
                "quantity": item.quantity,
                "price_data": {
                    "currency": settings.STRIPE_CURRENCY,
                    "unit_amount": _money_to_cents(item.unit_price),
                    "product_data": {
                        "name": item.product.name,
                        "description": item.product.description[:250],
                    },
                },
            }
            for item in order.items.select_related("product")
        ]
        + (
            [
                {
                    "quantity": 1,
                    "price_data": {
                        "currency": settings.STRIPE_CURRENCY,
                        "unit_amount": _money_to_cents(order.shipping_amount),
                        "product_data": {
                            "name": "Shipping",
                            "description": f"Flat-rate shipping within New Zealand for order #{order.id}",
                        },
                    },
                }
            ]
            if order.shipping_amount > 0
            else []
        ),
    )


def _save_payment_identifiers(payment: Payment, *, event_id: str = "", payment_intent_id: str = "", checkout_session_id: str = ""):
    update_fields = ["updated_at"]
    if event_id and payment.webhook_event_id != event_id:
        payment.webhook_event_id = event_id
        update_fields.append("webhook_event_id")
    if payment_intent_id and payment.stripe_payment_intent_id != payment_intent_id:
        payment.stripe_payment_intent_id = payment_intent_id
        update_fields.append("stripe_payment_intent_id")
    if checkout_session_id and payment.stripe_checkout_session_id != checkout_session_id:
        payment.stripe_checkout_session_id = checkout_session_id
        update_fields.append("stripe_checkout_session_id")
    if len(update_fields) > 1:
        payment.save(update_fields=update_fields)


def retrieve_checkout_session(*, checkout_session_id: str):
    return _stripe_client().checkout.Session.retrieve(checkout_session_id)


@transaction.atomic
def mark_payment_succeeded(payment: Payment, *, event_id: str = "", payment_intent_id: str = "", checkout_session_id: str = ""):
    _save_payment_identifiers(
        payment,
        event_id=event_id,
        payment_intent_id=payment_intent_id,
        checkout_session_id=checkout_session_id,
    )
    if payment.status == Payment.Status.SUCCEEDED:
        return payment

    payment.status = Payment.Status.SUCCEEDED
    payment.save(update_fields=["status", "updated_at"])
    ensure_receipt_number(payment)

    if payment.booking:
        booking = payment.booking
        booking.payment_status = Booking.PaymentStatus.PARTIALLY_PAID
        booking.booking_status = Booking.BookingStatus.CONFIRMED
        booking.save(update_fields=["payment_status", "booking_status", "updated_at"])
        try:
            send_booking_confirmation_email(booking=booking, payment=payment)
        except Exception:
            pass
        try:
            send_booking_alert_email(booking=booking, payment=payment)
        except Exception:
            pass

    if payment.order:
        order = payment.order
        order.payment_status = Order.PaymentStatus.PAID
        order.order_status = Order.OrderStatus.PROCESSING
        order.save(update_fields=["payment_status", "order_status", "updated_at"])
        logger.info(
            "Stripe payment succeeded for order %s via payment %s; downloads_available=%s",
            order.id,
            payment.id,
            order.download_access_granted,
        )
        try:
            send_order_confirmation_email(order=order, payment=payment)
        except Exception:
            pass
        try:
            send_order_alert_email(order=order, payment=payment)
        except Exception:
            pass
    return payment


@transaction.atomic
def mark_payment_failed(payment: Payment, *, event_id: str = "", payment_intent_id: str = "", checkout_session_id: str = ""):
    _save_payment_identifiers(
        payment,
        event_id=event_id,
        payment_intent_id=payment_intent_id,
        checkout_session_id=checkout_session_id,
    )
    if payment.status == Payment.Status.FAILED:
        return payment

    payment.status = Payment.Status.FAILED
    payment.save(update_fields=["status", "updated_at"])

    if payment.booking:
        booking = payment.booking
        booking.payment_status = Booking.PaymentStatus.FAILED
        booking.booking_status = Booking.BookingStatus.RESERVED
        booking.save(update_fields=["payment_status", "booking_status", "updated_at"])

    if payment.order:
        restore_order_stock(payment.order)
        order = payment.order
        order.payment_status = Order.PaymentStatus.FAILED
        order.order_status = Order.OrderStatus.PENDING
        order.save(update_fields=["payment_status", "order_status", "updated_at"])
    return payment


@transaction.atomic
def mark_payment_expired(payment: Payment, *, event_id: str = "", payment_intent_id: str = "", checkout_session_id: str = ""):
    _save_payment_identifiers(
        payment,
        event_id=event_id,
        payment_intent_id=payment_intent_id,
        checkout_session_id=checkout_session_id,
    )
    if payment.status == Payment.Status.EXPIRED:
        return payment

    payment.status = Payment.Status.EXPIRED
    payment.save(update_fields=["status", "updated_at"])

    if payment.booking:
        booking = payment.booking
        booking.payment_status = Booking.PaymentStatus.UNPAID
        booking.booking_status = Booking.BookingStatus.RESERVED
        booking.save(update_fields=["payment_status", "booking_status", "updated_at"])

    if payment.order:
        restore_order_stock(payment.order)
        order = payment.order
        order.payment_status = Order.PaymentStatus.UNPAID
        order.order_status = Order.OrderStatus.CANCELLED
        order.save(update_fields=["payment_status", "order_status", "updated_at"])
    return payment


@transaction.atomic
def mark_payment_canceled(payment: Payment, *, event_id: str = "", payment_intent_id: str = "", checkout_session_id: str = ""):
    _save_payment_identifiers(
        payment,
        event_id=event_id,
        payment_intent_id=payment_intent_id,
        checkout_session_id=checkout_session_id,
    )
    if payment.status == Payment.Status.CANCELED:
        return payment

    payment.status = Payment.Status.CANCELED
    payment.save(update_fields=["status", "updated_at"])

    if payment.booking:
        booking = payment.booking
        booking.payment_status = Booking.PaymentStatus.UNPAID
        booking.booking_status = Booking.BookingStatus.CANCELLED
        booking.save(update_fields=["payment_status", "booking_status", "updated_at"])

    if payment.order:
        restore_order_stock(payment.order)
        order = payment.order
        order.payment_status = Order.PaymentStatus.UNPAID
        order.order_status = Order.OrderStatus.CANCELLED
        order.save(update_fields=["payment_status", "order_status", "updated_at"])
    return payment


@transaction.atomic
def mark_payment_refunded(payment: Payment, *, event_id: str = "", payment_intent_id: str = "", checkout_session_id: str = ""):
    _save_payment_identifiers(
        payment,
        event_id=event_id,
        payment_intent_id=payment_intent_id,
        checkout_session_id=checkout_session_id,
    )
    if payment.status == Payment.Status.REFUNDED:
        return payment

    payment.status = Payment.Status.REFUNDED
    payment.save(update_fields=["status", "updated_at"])

    if payment.booking:
        booking = payment.booking
        booking.payment_status = Booking.PaymentStatus.REFUNDED
        booking.booking_status = Booking.BookingStatus.CANCELLED
        booking.save(update_fields=["payment_status", "booking_status", "updated_at"])

    if payment.order:
        restore_order_stock(payment.order)
        order = payment.order
        order.payment_status = Order.PaymentStatus.REFUNDED
        order.order_status = Order.OrderStatus.CANCELLED
        order.save(update_fields=["payment_status", "order_status", "updated_at"])
    return payment


def find_payment_for_event(*, checkout_session_id: str = "", payment_intent_id: str = "", metadata: dict | None = None):
    metadata = metadata or {}
    payment = None
    if checkout_session_id:
        payment = Payment.objects.filter(stripe_checkout_session_id=checkout_session_id).first()
    if not payment and payment_intent_id:
        payment = Payment.objects.filter(stripe_payment_intent_id=payment_intent_id).first()
    if not payment:
        payment_id = metadata.get("payment_id")
        if payment_id:
            payment = Payment.objects.filter(pk=payment_id).first()
    return payment


@transaction.atomic
def record_webhook_event(*, stripe_event_id: str, event_type: str, payload: dict, payment: Payment | None = None):
    event, created = StripeWebhookEvent.objects.get_or_create(
        stripe_event_id=stripe_event_id,
        defaults={
            "event_type": event_type,
            "payload": payload,
            "payment": payment,
            "processed": False,
        },
    )
    if payment and event.payment_id != payment.id:
        event.payment = payment
        event.save(update_fields=["payment", "updated_at"])
    return event, created


@transaction.atomic
def mark_webhook_event_processed(event: StripeWebhookEvent):
    if not event.processed:
        event.processed = True
        event.save(update_fields=["processed", "updated_at"])
    return event
