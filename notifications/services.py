import base64
import json
import logging
from decimal import Decimal
from urllib import error, request

from django.conf import settings
from django.core.mail import EmailMessage
from django.template.loader import render_to_string
from django.utils import timezone
from weasyprint import HTML

from notifications.models import NotificationLog

logger = logging.getLogger(__name__)


def _quantize_money(amount: Decimal) -> Decimal:
    return (amount or Decimal("0.00")).quantize(Decimal("0.01"))


def _logo_src() -> str:
    return "static/img/mmm-logo.svg"


def _render_pdf(template_name: str, context: dict) -> bytes:
    html = render_to_string(template_name, context)
    return HTML(string=html, base_url=str(settings.BASE_DIR)).write_pdf()


def _build_base_context(*, payment, customer_name: str, customer_email: str, document_type: str, resource_label: str, resource_reference: str):
    issued_at = timezone.localtime(payment.updated_at or payment.created_at or timezone.now())
    return {
        "brand_name": "Mitch Murray Music",
        "brand_logo_src": _logo_src(),
        "brand_logo_url": f"{settings.BACKEND_BASE_URL.rstrip('/')}/{_logo_src()}",
        "document_number": payment.receipt_number,
        "document_type": document_type,
        "customer_name": customer_name,
        "customer_email": customer_email,
        "currency": payment.currency.upper(),
        "issued_at": issued_at,
        "issued_on": issued_at.date(),
        "resource_label": resource_label,
        "resource_reference": resource_reference,
        "payment": payment,
    }


def build_booking_receipt_context(*, booking, payment):
    balance_due = _quantize_money(booking.total_price - payment.amount)
    context = _build_base_context(
        payment=payment,
        customer_name=booking.customer_name,
        customer_email=booking.email,
        document_type="Booking Confirmation",
        resource_label="Booking Reference",
        resource_reference=f"#{booking.id}",
    )
    context.update(
        {
            "headline": "Your booking is confirmed",
            "summary_text": (
                f"We've received your deposit for {booking.performance_option.name}. "
                "Your confirmation PDF is attached for your records."
            ),
            "line_items": [
                {
                    "name": f"{booking.performance_option.name} deposit",
                    "description": f"Deposit received for the {booking.performance_option.name} performance package.",
                    "quantity": 1,
                    "unit_price": payment.amount,
                    "line_total": payment.amount,
                }
            ],
            "subtotal_amount": _quantize_money(booking.total_price),
            "paid_amount": _quantize_money(payment.amount),
            "total_amount": _quantize_money(payment.amount),
            "balance_due": balance_due,
            "booking": booking,
        }
    )
    return context


def build_order_receipt_context(*, order, payment):
    order_items = [
        {
            "name": item.product.name,
            "description": (
                f"{item.product.get_product_type_display()} | Size {item.get_size_display()}"
                if item.size
                else item.product.get_product_type_display()
            ),
            "quantity": item.quantity,
            "unit_price": item.unit_price,
            "line_total": item.line_total,
        }
        for item in order.items.select_related("product")
    ]
    subtotal_amount = _quantize_money(sum((item["line_total"] for item in order_items), Decimal("0.00")))
    line_items = [*order_items]
    if order.shipping_amount > 0:
        line_items.append(
            {
                "name": "Shipping",
                "description": f"Shipping to {order.shipping_country}",
                "quantity": 1,
                "unit_price": order.shipping_amount,
                "line_total": order.shipping_amount,
            }
        )

    context = _build_base_context(
        payment=payment,
        customer_name=order.customer_name,
        customer_email=order.email,
        document_type="Order Confirmation",
        resource_label="Order Reference",
        resource_reference=f"#{order.id}",
    )
    context.update(
        {
            "headline": "Your order has been confirmed",
            "summary_text": "Thanks for your purchase. Your PDF confirmation is attached for your records.",
            "line_items": line_items,
            "subtotal_amount": subtotal_amount,
            "shipping_amount": _quantize_money(order.shipping_amount),
            "paid_amount": _quantize_money(payment.amount),
            "total_amount": _quantize_money(payment.amount),
            "order": order,
        }
    )
    return context


def build_booking_alert_context(*, booking, payment):
    context = build_booking_receipt_context(booking=booking, payment=payment)
    context.update(
        {
            "document_type": "New Booking Received",
            "headline": "New booking received",
            "summary_text": (
                f"Congrats, a new paid booking for {booking.performance_option.name} has come through Stripe."
            ),
            "celebration_text": "Another event just landed in the calendar.",
        }
    )
    return context


def build_order_alert_context(*, order, payment):
    context = build_order_receipt_context(order=order, payment=payment)
    context.update(
        {
            "document_type": "New Order Received",
            "headline": "New order received",
            "summary_text": "Congrats, a new paid store order has just been received through Stripe.",
            "celebration_text": "Another sale is in and ready for fulfilment.",
        }
    )
    return context


def _send_via_smtp2go(*, recipient, subject, html_body, pdf_bytes, pdf_filename):
    payload = {
        "api_key": settings.SMTP2GO_API_KEY,
        "to": [recipient],
        "sender": settings.DEFAULT_FROM_EMAIL,
        "subject": subject,
        "html_body": html_body,
        "attachments": [
            {
                "filename": pdf_filename,
                "fileblob": base64.b64encode(pdf_bytes).decode("ascii"),
                "mimetype": "application/pdf",
            }
        ],
    }
    http_request = request.Request(
        settings.SMTP2GO_API_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "Accept": "application/json"},
        method="POST",
    )
    try:
        with request.urlopen(http_request, timeout=settings.SMTP2GO_TIMEOUT) as response:
            response_body = response.read().decode("utf-8")
    except error.HTTPError as exc:
        response_body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"SMTP2GO request failed with status {exc.code}: {response_body}") from exc
    except error.URLError as exc:
        raise RuntimeError(f"SMTP2GO request failed: {exc.reason}") from exc

    if not response_body:
        return

    try:
        parsed_body = json.loads(response_body)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"SMTP2GO returned a non-JSON response: {response_body}") from exc

    failures = parsed_body.get("data", {}).get("failures", [])
    if failures:
        raise RuntimeError(f"SMTP2GO reported delivery failures: {failures}")


def _send_via_django_email(*, recipient, subject, html_body, pdf_bytes, pdf_filename):
    message = EmailMessage(
        subject=subject,
        body=html_body,
        from_email=settings.DEFAULT_FROM_EMAIL,
        to=[recipient],
    )
    message.content_subtype = "html"
    message.attach(pdf_filename, pdf_bytes, "application/pdf")
    message.send()


def _send_email_with_pdf(*, recipient, subject, body_template, pdf_template, context, pdf_filename):
    log = NotificationLog.objects.create(
        recipient=recipient,
        subject=subject,
        template_name=body_template,
        status="queued",
    )
    try:
        email_body = render_to_string(body_template, context)
        pdf_bytes = _render_pdf(pdf_template, context)
        if settings.SMTP2GO_API_KEY:
            _send_via_smtp2go(
                recipient=recipient,
                subject=subject,
                html_body=email_body,
                pdf_bytes=pdf_bytes,
                pdf_filename=pdf_filename,
            )
        else:
            logger.warning("SMTP2GO_API_KEY not set; falling back to Django email backend.")
            _send_via_django_email(
                recipient=recipient,
                subject=subject,
                html_body=email_body,
                pdf_bytes=pdf_bytes,
                pdf_filename=pdf_filename,
            )
        log.status = "sent"
        log.save(update_fields=["status", "updated_at"])
    except Exception as exc:
        log.status = "failed"
        log.error_message = str(exc)
        log.save(update_fields=["status", "error_message", "updated_at"])
        raise


def send_booking_confirmation_email(*, booking, payment):
    context = build_booking_receipt_context(booking=booking, payment=payment)
    _send_email_with_pdf(
        recipient=booking.email,
        subject=f"Booking confirmed: {booking.performance_option.name} on {booking.event_date}",
        body_template="emails/booking_confirmation.html",
        pdf_template="receipts/booking_receipt.html",
        context=context,
        pdf_filename=f"booking-{booking.id}-confirmation.pdf",
    )


def send_order_confirmation_email(*, order, payment):
    context = build_order_receipt_context(order=order, payment=payment)
    _send_email_with_pdf(
        recipient=order.email,
        subject=f"Order confirmation #{order.id}",
        body_template="emails/order_confirmation.html",
        pdf_template="receipts/order_receipt.html",
        context=context,
        pdf_filename=f"order-{order.id}-confirmation.pdf",
    )


def send_booking_alert_email(*, booking, payment):
    if not settings.SMTP_TO:
        logger.info("Skipping internal booking alert because SMTP_TO is not configured.")
        return

    context = build_booking_alert_context(booking=booking, payment=payment)
    _send_email_with_pdf(
        recipient=settings.SMTP_TO,
        subject=f"New booking received: {booking.performance_option.name} for {booking.event_date}",
        body_template="emails/internal_booking_alert.html",
        pdf_template="receipts/internal_booking_alert.html",
        context=context,
        pdf_filename=f"booking-{booking.id}-internal-alert.pdf",
    )


def send_order_alert_email(*, order, payment):
    if not settings.SMTP_TO:
        logger.info("Skipping internal order alert because SMTP_TO is not configured.")
        return

    context = build_order_alert_context(order=order, payment=payment)
    _send_email_with_pdf(
        recipient=settings.SMTP_TO,
        subject=f"New order received #{order.id}",
        body_template="emails/internal_order_alert.html",
        pdf_template="receipts/internal_order_alert.html",
        context=context,
        pdf_filename=f"order-{order.id}-internal-alert.pdf",
    )
