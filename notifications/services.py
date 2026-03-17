from django.conf import settings
from django.core.mail import EmailMessage
from django.template.loader import render_to_string

from notifications.models import NotificationLog

from weasyprint import HTML


def _render_pdf(template_name: str, context: dict) -> bytes:
    html = render_to_string(template_name, context)
    return HTML(string=html, base_url=settings.WEASYPRINT_BASE_URL).write_pdf()


def build_booking_receipt_context(*, booking, payment):
    return {
        "document_number": payment.receipt_number,
        "document_type": "Booking Deposit Receipt",
        "customer_name": booking.customer_name,
        "customer_email": booking.email,
        "line_items": [
            {
                "name": f"{booking.performance_option.name} deposit",
                "quantity": 1,
                "unit_price": payment.amount,
                "line_total": payment.amount,
            }
        ],
        "total_amount": payment.amount,
        "currency": payment.currency.upper(),
        "payment": payment,
        "booking": booking,
    }


def build_order_receipt_context(*, order, payment):
    return {
        "document_number": payment.receipt_number,
        "document_type": "Order Receipt",
        "customer_name": order.customer_name,
        "customer_email": order.email,
        "line_items": [
            {
                "name": item.product.name,
                "quantity": item.quantity,
                "unit_price": item.unit_price,
                "line_total": item.line_total,
            }
            for item in order.items.select_related("product")
        ],
        "total_amount": payment.amount,
        "currency": payment.currency.upper(),
        "payment": payment,
        "order": order,
    }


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
        message = EmailMessage(
            subject=subject,
            body=email_body,
            from_email=settings.DEFAULT_FROM_EMAIL,
            to=[recipient],
        )
        message.content_subtype = "html"
        message.attach(pdf_filename, pdf_bytes, "application/pdf")
        message.send()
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
        subject=f"Booking deposit received for {booking.performance_option.name}",
        body_template="emails/booking_confirmation.html",
        pdf_template="receipts/booking_receipt.html",
        context=context,
        pdf_filename=f"booking-{booking.id}-deposit-receipt.pdf",
    )


def send_order_confirmation_email(*, order, payment):
    context = build_order_receipt_context(order=order, payment=payment)
    _send_email_with_pdf(
        recipient=order.email,
        subject=f"Order confirmation #{order.id}",
        body_template="emails/order_confirmation.html",
        pdf_template="receipts/order_receipt.html",
        context=context,
        pdf_filename=f"order-{order.id}-receipt.pdf",
    )
