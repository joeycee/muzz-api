from datetime import date, time, timedelta
from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase
from rest_framework.test import APIClient

from bookings.models import Booking, PerformanceOption
from payments.models import Payment, StripeWebhookEvent
from shop.models import Order, OrderItem, Product


class StripeWebhookTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.performance_option = PerformanceOption.objects.create(
            name="Duo",
            slug="duo",
            description="Duo set",
            price=Decimal("600.00"),
            duration=timedelta(hours=1),
            active=True,
        )
        self.booking = Booking.objects.create(
            customer_name="Booking Customer",
            email="booking@example.com",
            phone="111",
            event_date=date(2026, 4, 2),
            event_time=time(12, 0),
            venue="Venue A",
            location="Auckland",
            performance_option=self.performance_option,
            total_price=Decimal("600.00"),
            deposit_amount=Decimal("360.00"),
            booking_status=Booking.BookingStatus.RESERVED,
            payment_status=Booking.PaymentStatus.PENDING,
        )
        self.booking_payment = Payment.objects.create(
            booking=self.booking,
            amount=Decimal("360.00"),
            currency="usd",
            payment_type=Payment.PaymentType.BOOKING_DEPOSIT,
            status=Payment.Status.PENDING,
            stripe_checkout_session_id="cs_booking",
            metadata={"payment_id": 1},
        )

        self.product = Product.objects.create(
            name="Shirt",
            slug="shirt",
            description="Tour shirt",
            price=Decimal("30.00"),
            stock=7,
            active=True,
        )
        self.order = Order.objects.create(
            customer_name="Order Customer",
            email="order@example.com",
            phone="222",
            shipping_address="2 Example Street",
            total_amount=Decimal("60.00"),
            order_status=Order.OrderStatus.PENDING,
            payment_status=Order.PaymentStatus.PENDING,
        )
        OrderItem.objects.create(
            order=self.order,
            product=self.product,
            quantity=2,
            unit_price=Decimal("30.00"),
            line_total=Decimal("60.00"),
        )
        self.order.stock_reserved_at = self.order.created_at
        self.order.save(update_fields=["stock_reserved_at", "updated_at"])
        self.product.stock = 5
        self.product.save(update_fields=["stock", "updated_at"])
        self.order_payment = Payment.objects.create(
            order=self.order,
            amount=Decimal("60.00"),
            currency="usd",
            payment_type=Payment.PaymentType.PRODUCT_ORDER,
            status=Payment.Status.PENDING,
            stripe_checkout_session_id="cs_order",
        )

    def post_webhook(self, event):
        with patch("payments.views.stripe.Webhook.construct_event", return_value=event):
            return self.client.post(
                "/api/payments/webhooks/stripe/",
                data=b"{}",
                content_type="application/json",
                HTTP_STRIPE_SIGNATURE="sig_test",
            )

    @patch("payments.services.send_booking_confirmation_email")
    def test_checkout_completed_marks_booking_paid_and_is_idempotent(self, mock_send_email):
        event = {
            "id": "evt_success_booking",
            "type": "checkout.session.completed",
            "data": {
                "object": {
                    "id": "cs_booking",
                    "payment_intent": "pi_booking",
                    "metadata": {"payment_id": self.booking_payment.id},
                }
            },
        }

        first = self.post_webhook(event)
        second = self.post_webhook(event)

        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        self.booking_payment.refresh_from_db()
        self.booking.refresh_from_db()
        self.assertEqual(self.booking_payment.status, Payment.Status.SUCCEEDED)
        self.assertEqual(self.booking.payment_status, Booking.PaymentStatus.PARTIALLY_PAID)
        self.assertEqual(self.booking.booking_status, Booking.BookingStatus.CONFIRMED)
        self.assertTrue(self.booking_payment.receipt_number.startswith("BKG-"))
        self.assertEqual(StripeWebhookEvent.objects.filter(stripe_event_id="evt_success_booking").count(), 1)
        self.assertEqual(mock_send_email.call_count, 1)

    def test_payment_failed_restores_order_stock_and_updates_order(self):
        event = {
            "id": "evt_failed_order",
            "type": "payment_intent.payment_failed",
            "data": {
                "object": {
                    "id": "pi_order_failed",
                    "metadata": {"payment_id": self.order_payment.id},
                }
            },
        }

        response = self.post_webhook(event)

        self.assertEqual(response.status_code, 200)
        self.order_payment.refresh_from_db()
        self.order.refresh_from_db()
        self.product.refresh_from_db()
        self.assertEqual(self.order_payment.status, Payment.Status.FAILED)
        self.assertEqual(self.order.payment_status, Order.PaymentStatus.FAILED)
        self.assertEqual(self.order.order_status, Order.OrderStatus.PENDING)
        self.assertEqual(self.product.stock, 7)
        self.assertFalse(self.order.stock_is_reserved)

    def test_checkout_expired_restores_order_stock(self):
        event = {
            "id": "evt_expired_order",
            "type": "checkout.session.expired",
            "data": {
                "object": {
                    "id": "cs_order",
                    "metadata": {"payment_id": self.order_payment.id},
                }
            },
        }

        response = self.post_webhook(event)

        self.assertEqual(response.status_code, 200)
        self.order_payment.refresh_from_db()
        self.order.refresh_from_db()
        self.product.refresh_from_db()
        self.assertEqual(self.order_payment.status, Payment.Status.EXPIRED)
        self.assertEqual(self.order.payment_status, Order.PaymentStatus.UNPAID)
        self.assertEqual(self.order.order_status, Order.OrderStatus.CANCELLED)
        self.assertEqual(self.product.stock, 7)

    def test_payment_intent_cancelled_marks_payment_cancelled(self):
        event = {
            "id": "evt_canceled_order",
            "type": "payment_intent.canceled",
            "data": {
                "object": {
                    "id": "pi_order_cancel",
                    "metadata": {"payment_id": self.order_payment.id},
                }
            },
        }

        response = self.post_webhook(event)

        self.assertEqual(response.status_code, 200)
        self.order_payment.refresh_from_db()
        self.order.refresh_from_db()
        self.product.refresh_from_db()
        self.assertEqual(self.order_payment.status, Payment.Status.CANCELED)
        self.assertEqual(self.order.payment_status, Order.PaymentStatus.UNPAID)
        self.assertEqual(self.product.stock, 7)

    def test_charge_refunded_updates_local_records(self):
        self.order_payment.status = Payment.Status.SUCCEEDED
        self.order_payment.stripe_payment_intent_id = "pi_refund"
        self.order_payment.save(update_fields=["status", "stripe_payment_intent_id", "updated_at"])
        event = {
            "id": "evt_refunded_order",
            "type": "charge.refunded",
            "data": {
                "object": {
                    "id": "ch_123",
                    "payment_intent": "pi_refund",
                    "metadata": {"payment_id": self.order_payment.id},
                }
            },
        }

        response = self.post_webhook(event)

        self.assertEqual(response.status_code, 200)
        self.order_payment.refresh_from_db()
        self.order.refresh_from_db()
        self.product.refresh_from_db()
        self.assertEqual(self.order_payment.status, Payment.Status.REFUNDED)
        self.assertEqual(self.order.payment_status, Order.PaymentStatus.REFUNDED)
        self.assertEqual(self.order.order_status, Order.OrderStatus.CANCELLED)
        self.assertEqual(self.product.stock, 7)

    @patch("payments.services.send_order_confirmation_email")
    def test_checkout_completed_marks_order_paid_and_unlocks_downloads(self, mock_send_email):
        digital_product = Product.objects.create(
            name="Download EP",
            slug="download-ep",
            description="Digital EP",
            price=Decimal("8.00"),
            stock=0,
            product_type=Product.ProductType.DIGITAL_ALBUM,
            active=True,
        )
        self.order.items.all().delete()
        OrderItem.objects.create(
            order=self.order,
            product=digital_product,
            quantity=1,
            unit_price=Decimal("8.00"),
            line_total=Decimal("8.00"),
        )
        self.order.total_amount = Decimal("8.00")
        self.order.shipping_amount = Decimal("0.00")
        self.order.save(update_fields=["total_amount", "shipping_amount", "updated_at"])
        self.order_payment.amount = Decimal("8.00")
        self.order_payment.save(update_fields=["amount", "updated_at"])

        event = {
            "id": "evt_success_order",
            "type": "checkout.session.completed",
            "data": {
                "object": {
                    "id": "cs_order",
                    "payment_intent": "pi_order_success",
                    "metadata": {"payment_id": self.order_payment.id},
                }
            },
        }

        response = self.post_webhook(event)

        self.assertEqual(response.status_code, 200)
        self.order_payment.refresh_from_db()
        self.order.refresh_from_db()
        self.assertEqual(self.order_payment.status, Payment.Status.SUCCEEDED)
        self.assertEqual(self.order.payment_status, Order.PaymentStatus.PAID)
        self.assertEqual(self.order.order_status, Order.OrderStatus.PROCESSING)
        self.assertTrue(self.order.download_access_granted)
        self.assertEqual(mock_send_email.call_count, 1)

        status_response = self.client.get(f"/api/shop/orders/{self.order.id}/payment-status/")
        self.assertEqual(status_response.status_code, 200)
        self.assertTrue(status_response.json()["download_access_granted"])
