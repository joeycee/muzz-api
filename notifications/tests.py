import base64
import json
from datetime import date, time, timedelta
from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase, override_settings

from bookings.models import Booking, PerformanceOption
from notifications.models import NotificationLog
from notifications.services import (
    build_booking_alert_context,
    build_booking_receipt_context,
    build_order_alert_context,
    build_order_receipt_context,
    send_booking_alert_email,
    send_booking_confirmation_email,
    send_order_alert_email,
    send_order_confirmation_email,
)
from payments.models import Payment
from shop.models import Order, OrderItem, Product


class _MockHTTPResponse:
    def __init__(self, body: str = '{"data":{"failures":[]}}'):
        self.body = body

    def read(self):
        return self.body.encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


@override_settings(
    SMTP2GO_API_KEY="smtp2go-test-key",
    DEFAULT_FROM_EMAIL="no-reply@mitchmurraymusic.com",
    SMTP_TO="owner@example.com",
)
class NotificationServiceTests(TestCase):
    def setUp(self):
        self.performance_option = PerformanceOption.objects.create(
            name="Solo Set",
            slug="solo-set",
            description="Solo performance",
            price=Decimal("500.00"),
            duration=timedelta(hours=2),
            active=True,
        )
        self.booking = Booking.objects.create(
            customer_name="Alex Example",
            email="alex@example.com",
            phone="12345",
            event_date=date(2026, 4, 1),
            event_time=time(19, 0),
            venue="Town Hall",
            location="Auckland",
            performance_option=self.performance_option,
            total_price=Decimal("500.00"),
            deposit_amount=Decimal("300.00"),
            notes="Please arrive early",
            booking_status=Booking.BookingStatus.CONFIRMED,
            payment_status=Booking.PaymentStatus.PARTIALLY_PAID,
        )
        self.booking_payment = Payment.objects.create(
            booking=self.booking,
            amount=Decimal("300.00"),
            currency="usd",
            payment_type=Payment.PaymentType.BOOKING_DEPOSIT,
            status=Payment.Status.SUCCEEDED,
            receipt_number="BKG-2026-000001",
        )

        self.product = Product.objects.create(
            name="Tour Poster",
            slug="tour-poster",
            description="Limited edition poster",
            price=Decimal("25.00"),
            stock=10,
            active=True,
        )
        self.order = Order.objects.create(
            customer_name="Jordan Example",
            email="jordan@example.com",
            phone="555",
            shipping_address="1 Example Street",
            shipping_country="New Zealand",
            shipping_amount=Decimal("10.00"),
            total_amount=Decimal("60.00"),
            notes="Leave at the door",
            order_status=Order.OrderStatus.PROCESSING,
            payment_status=Order.PaymentStatus.PAID,
        )
        OrderItem.objects.create(
            order=self.order,
            product=self.product,
            quantity=2,
            unit_price=Decimal("25.00"),
            line_total=Decimal("50.00"),
        )
        self.order_payment = Payment.objects.create(
            order=self.order,
            amount=Decimal("60.00"),
            currency="usd",
            payment_type=Payment.PaymentType.PRODUCT_ORDER,
            status=Payment.Status.SUCCEEDED,
            receipt_number="ORD-2026-000002",
        )

    def test_booking_context_contains_confirmation_details(self):
        context = build_booking_receipt_context(booking=self.booking, payment=self.booking_payment)

        self.assertEqual(context["document_type"], "Booking Confirmation")
        self.assertEqual(context["balance_due"], Decimal("200.00"))
        self.assertEqual(context["resource_reference"], f"#{self.booking.id}")
        self.assertEqual(context["brand_logo_src"], "static/img/mmm-logo.svg")
        self.assertTrue(context["brand_logo_url"].endswith("/static/img/mmm-logo.svg"))

    def test_order_context_contains_shipping_and_items(self):
        context = build_order_receipt_context(order=self.order, payment=self.order_payment)

        self.assertEqual(context["document_type"], "Order Confirmation")
        self.assertEqual(context["subtotal_amount"], Decimal("50.00"))
        self.assertEqual(context["shipping_amount"], Decimal("10.00"))
        self.assertEqual(len(context["line_items"]), 2)
        self.assertEqual(context["line_items"][-1]["name"], "Shipping")

    def test_alert_contexts_switch_to_internal_congrats_copy(self):
        booking_context = build_booking_alert_context(booking=self.booking, payment=self.booking_payment)
        order_context = build_order_alert_context(order=self.order, payment=self.order_payment)

        self.assertEqual(booking_context["document_type"], "New Booking Received")
        self.assertIn("Congrats", booking_context["summary_text"])
        self.assertEqual(order_context["document_type"], "New Order Received")
        self.assertIn("sale", order_context["celebration_text"])

    @patch("notifications.services._render_pdf", return_value=b"%PDF-test%")
    @patch("notifications.services.request.urlopen", return_value=_MockHTTPResponse())
    def test_send_order_confirmation_uses_smtp2go_api(self, mock_urlopen, _mock_render_pdf):
        send_order_confirmation_email(order=self.order, payment=self.order_payment)

        self.assertEqual(NotificationLog.objects.count(), 1)
        self.assertEqual(NotificationLog.objects.get().status, "sent")
        request_obj = mock_urlopen.call_args.args[0]
        payload = json.loads(request_obj.data.decode("utf-8"))
        self.assertEqual(payload["api_key"], "smtp2go-test-key")
        self.assertEqual(payload["sender"], "no-reply@mitchmurraymusic.com")
        self.assertEqual(payload["to"], [self.order.email])
        self.assertEqual(payload["subject"], f"Order confirmation #{self.order.id}")
        self.assertEqual(payload["attachments"][0]["filename"], f"order-{self.order.id}-confirmation.pdf")
        self.assertEqual(base64.b64decode(payload["attachments"][0]["fileblob"]), b"%PDF-test%")

    @patch("notifications.services._render_pdf", return_value=b"%PDF-test%")
    @patch("notifications.services.request.urlopen", return_value=_MockHTTPResponse())
    def test_send_booking_confirmation_logs_success(self, _mock_urlopen, _mock_render_pdf):
        send_booking_confirmation_email(booking=self.booking, payment=self.booking_payment)

        log = NotificationLog.objects.get()
        self.assertEqual(log.recipient, self.booking.email)
        self.assertEqual(log.status, "sent")

    @patch("notifications.services._render_pdf", return_value=b"%PDF-test%")
    @patch("notifications.services.request.urlopen", return_value=_MockHTTPResponse())
    def test_send_order_alert_targets_internal_smtp_to_address(self, mock_urlopen, _mock_render_pdf):
        send_order_alert_email(order=self.order, payment=self.order_payment)

        request_obj = mock_urlopen.call_args.args[0]
        payload = json.loads(request_obj.data.decode("utf-8"))
        self.assertEqual(payload["to"], ["owner@example.com"])
        self.assertEqual(payload["subject"], f"New order received #{self.order.id}")
        self.assertEqual(payload["attachments"][0]["filename"], f"order-{self.order.id}-internal-alert.pdf")

    @patch("notifications.services._render_pdf", return_value=b"%PDF-test%")
    @patch("notifications.services.request.urlopen", return_value=_MockHTTPResponse())
    def test_send_booking_alert_targets_internal_smtp_to_address(self, mock_urlopen, _mock_render_pdf):
        send_booking_alert_email(booking=self.booking, payment=self.booking_payment)

        request_obj = mock_urlopen.call_args.args[0]
        payload = json.loads(request_obj.data.decode("utf-8"))
        self.assertEqual(payload["to"], ["owner@example.com"])
        self.assertIn("New booking received", payload["subject"])
