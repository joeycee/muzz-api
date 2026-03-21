from datetime import date, time, timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import Client
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from bookings.models import AvailabilitySlot, Booking, PerformanceOption
from bookings.services import build_admin_calendar_month
from payments.models import Payment
from payments.services import mark_payment_succeeded


class BookingApiTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.performance_option = PerformanceOption.objects.create(
            name="Solo",
            slug="solo",
            description="Solo set",
            price=Decimal("500.00"),
            duration=timedelta(hours=2),
            active=True,
        )
        self.event_date = date(2026, 4, 1)

    def booking_payload(self, **overrides):
        payload = {
            "customer_name": "Alex Example",
            "email": "alex@example.com",
            "phone": "12345",
            "event_date": self.event_date.isoformat(),
            "event_time": "19:00:00",
            "venue": "Example Address",
            "location": "Auckland",
            "performance_option_id": self.performance_option.id,
            "notes": "Test booking",
        }
        payload.update(overrides)
        return payload

    def create_confirmed_booking(self, **overrides):
        return Booking.objects.create(
            customer_name="Confirmed Customer",
            email=overrides.pop("email", "confirmed@example.com"),
            phone="9999",
            event_date=overrides.pop("event_date", self.event_date),
            event_time=overrides.pop("event_time", time(19, 0)),
            venue=overrides.pop("venue", "Example Address"),
            location="Auckland",
            performance_option=self.performance_option,
            total_price=Decimal("500.00"),
            deposit_amount=Decimal("300.00"),
            payment_status=Booking.PaymentStatus.PARTIALLY_PAID,
            booking_status=Booking.BookingStatus.CONFIRMED,
            **overrides,
        )

    def test_booking_creation_stays_pending_and_does_not_block_calendar(self):
        response = self.client.post("/api/bookings/", self.booking_payload(), format="json")

        self.assertEqual(response.status_code, 201)
        booking = Booking.objects.get()
        self.assertEqual(booking.booking_status, Booking.BookingStatus.RESERVED)
        self.assertEqual(booking.payment_status, Booking.PaymentStatus.PENDING)
        self.assertFalse(booking.blocks_calendar)

    def test_pending_booking_does_not_block_same_slot(self):
        response = self.client.post("/api/bookings/", self.booking_payload(), format="json")
        self.assertEqual(response.status_code, 201)

        second_response = self.client.post(
            "/api/bookings/",
            self.booking_payload(email="second@example.com"),
            format="json",
        )

        self.assertEqual(second_response.status_code, 201)

    def test_confirmed_booking_blocks_same_venue(self):
        self.create_confirmed_booking()

        response = self.client.post(
            "/api/bookings/",
            self.booking_payload(email="other@example.com"),
            format="json",
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn("already booked", str(response.json()))

    @override_settings(BOOKING_CONFLICT_SCOPE="global")
    def test_confirmed_booking_conflict_can_be_global(self):
        self.create_confirmed_booking()

        response = self.client.post(
            "/api/bookings/",
            self.booking_payload(email="global@example.com", venue="Different Venue"),
            format="json",
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn("confirmed booking already occupies", str(response.json()))

    def test_manual_block_blocks_booking(self):
        AvailabilitySlot.objects.create(
            date=self.event_date,
            start_time=time(18, 30),
            end_time=time(20, 30),
            notes="Travel blackout",
        )

        response = self.client.post("/api/bookings/", self.booking_payload(), format="json")

        self.assertEqual(response.status_code, 400)
        self.assertIn("manually blocked", str(response.json()))

    def test_all_day_manual_block_blocks_booking(self):
        AvailabilitySlot.objects.create(
            date=self.event_date,
            is_all_day=True,
            notes="Unavailable all day",
        )

        response = self.client.post("/api/bookings/", self.booking_payload(), format="json")

        self.assertEqual(response.status_code, 400)
        self.assertIn("manually blocked", str(response.json()))

    def test_availability_lookup_returns_only_confirmed_bookings_and_blocks(self):
        self.client.post("/api/bookings/", self.booking_payload(), format="json")
        self.create_confirmed_booking(email="paid@example.com", event_time=time(21, 0))
        AvailabilitySlot.objects.create(
            date=self.event_date,
            start_time=time(9, 0),
            end_time=time(12, 0),
            notes="Admin block",
        )

        response = self.client.get(f"/api/bookings/availability/?date={self.event_date.isoformat()}")

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["default_rule"], "available_by_default")
        self.assertEqual(body["conflict_scope"], "venue")
        self.assertEqual(len(body["blocks"]), 1)
        self.assertEqual(len(body["bookings"]), 1)

    @override_settings(CORS_ALLOWED_ORIGINS=["https://mitchmurraymusic.com"])
    def test_availability_lookup_returns_cors_header_for_apex_domain(self):
        response = self.client.get(
            f"/api/bookings/availability/?date={self.event_date.isoformat()}",
            HTTP_ORIGIN="https://mitchmurraymusic.com",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["access-control-allow-origin"], "https://mitchmurraymusic.com")

    @patch("payments.services.stripe.checkout.Session.create")
    def test_duplicate_booking_checkout_session_reuses_pending_payment(self, mock_session_create):
        booking = Booking.objects.create(
            customer_name="Alex Example",
            email="alex@example.com",
            phone="12345",
            event_date=self.event_date,
            event_time=time(19, 0),
            venue="Example Address",
            location="Auckland",
            performance_option=self.performance_option,
            total_price=Decimal("500.00"),
            deposit_amount=Decimal("300.00"),
            booking_status=Booking.BookingStatus.RESERVED,
            payment_status=Booking.PaymentStatus.PENDING,
        )
        mock_session_create.return_value = type(
            "StripeSession",
            (),
            {"id": "cs_test_1", "url": "https://checkout.test/1", "expires_at": 1_900_000_000},
        )()

        first = self.client.post(f"/api/bookings/{booking.id}/checkout-session/", format="json")
        second = self.client.post(f"/api/bookings/{booking.id}/checkout-session/", format="json")

        self.assertEqual(first.status_code, 201)
        self.assertEqual(second.status_code, 201)
        self.assertEqual(Payment.objects.count(), 1)
        self.assertTrue(second.json()["reused"])
        self.assertEqual(mock_session_create.call_count, 1)
        payment = Payment.objects.get()
        self.assertEqual(payment.currency, "nzd")
        self.assertEqual(mock_session_create.call_args.kwargs["line_items"][0]["price_data"]["currency"], "nzd")

    @patch("payments.services.send_booking_confirmation_email")
    def test_paid_booking_appears_as_calendar_blocker(self, mock_send):
        booking = Booking.objects.create(
            customer_name="Alex Example",
            email="alex@example.com",
            phone="12345",
            event_date=self.event_date,
            event_time=time(19, 0),
            venue="Example Address",
            location="Auckland",
            performance_option=self.performance_option,
            total_price=Decimal("500.00"),
            deposit_amount=Decimal("300.00"),
            booking_status=Booking.BookingStatus.RESERVED,
            payment_status=Booking.PaymentStatus.PENDING,
        )
        payment = Payment.objects.create(
            booking=booking,
            amount=Decimal("300.00"),
            currency="usd",
            payment_type=Payment.PaymentType.BOOKING_DEPOSIT,
            status=Payment.Status.PENDING,
        )

        mark_payment_succeeded(payment, event_id="evt_paid")
        response = self.client.get(f"/api/bookings/availability/?date={self.event_date.isoformat()}")

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(len(body["bookings"]), 1)
        booking.refresh_from_db()
        self.assertTrue(booking.blocks_calendar)

    @patch("payments.services.send_booking_confirmation_email")
    @patch("bookings.views.retrieve_checkout_session")
    def test_verify_checkout_session_fallback_marks_booking_confirmed(self, mock_retrieve_session, mock_send_email):
        booking = Booking.objects.create(
            customer_name="Alex Example",
            email="alex@example.com",
            phone="12345",
            event_date=self.event_date,
            event_time=time(19, 0),
            venue="Example Address",
            location="Auckland",
            performance_option=self.performance_option,
            total_price=Decimal("500.00"),
            deposit_amount=Decimal("300.00"),
            booking_status=Booking.BookingStatus.RESERVED,
            payment_status=Booking.PaymentStatus.PENDING,
        )
        payment = Payment.objects.create(
            booking=booking,
            amount=Decimal("300.00"),
            currency="usd",
            payment_type=Payment.PaymentType.BOOKING_DEPOSIT,
            status=Payment.Status.PENDING,
            stripe_checkout_session_id="cs_verify_booking",
        )
        mock_retrieve_session.return_value = {
            "id": "cs_verify_booking",
            "status": "complete",
            "payment_status": "paid",
            "payment_intent": "pi_verify_booking",
            "metadata": {"payment_id": str(payment.id), "booking_id": str(booking.id)},
        }

        response = self.client.post(
            f"/api/bookings/{booking.id}/verify-checkout-session/",
            {"checkout_session_id": "cs_verify_booking"},
            format="json",
        )

        self.assertEqual(response.status_code, 200)
        booking.refresh_from_db()
        payment.refresh_from_db()
        self.assertTrue(response.json()["verified"])
        self.assertEqual(payment.status, Payment.Status.SUCCEEDED)
        self.assertEqual(booking.payment_status, Booking.PaymentStatus.PARTIALLY_PAID)
        self.assertEqual(booking.booking_status, Booking.BookingStatus.CONFIRMED)
        self.assertTrue(booking.blocks_calendar)
        self.assertEqual(mock_send_email.call_count, 1)

    @patch("bookings.views.retrieve_checkout_session")
    def test_verify_checkout_session_requires_session_id(self, mock_retrieve_session):
        booking = Booking.objects.create(
            customer_name="Alex Example",
            email="alex@example.com",
            phone="12345",
            event_date=self.event_date,
            event_time=time(19, 0),
            venue="Example Address",
            location="Auckland",
            performance_option=self.performance_option,
            total_price=Decimal("500.00"),
            deposit_amount=Decimal("300.00"),
            booking_status=Booking.BookingStatus.RESERVED,
            payment_status=Booking.PaymentStatus.PENDING,
        )

        response = self.client.post(
            f"/api/bookings/{booking.id}/verify-checkout-session/",
            {},
            format="json",
        )

        self.assertEqual(response.status_code, 400)
        self.assertFalse(mock_retrieve_session.called)

    @patch("payments.services.send_booking_confirmation_email")
    @patch("bookings.views.retrieve_checkout_session")
    def test_verify_checkout_session_is_idempotent(self, mock_retrieve_session, mock_send_email):
        booking = Booking.objects.create(
            customer_name="Alex Example",
            email="alex@example.com",
            phone="12345",
            event_date=self.event_date,
            event_time=time(19, 0),
            venue="Example Address",
            location="Auckland",
            performance_option=self.performance_option,
            total_price=Decimal("500.00"),
            deposit_amount=Decimal("300.00"),
            booking_status=Booking.BookingStatus.RESERVED,
            payment_status=Booking.PaymentStatus.PENDING,
        )
        payment = Payment.objects.create(
            booking=booking,
            amount=Decimal("300.00"),
            currency="usd",
            payment_type=Payment.PaymentType.BOOKING_DEPOSIT,
            status=Payment.Status.PENDING,
            stripe_checkout_session_id="cs_verify_booking_repeat",
        )
        mock_retrieve_session.return_value = {
            "id": "cs_verify_booking_repeat",
            "status": "complete",
            "payment_status": "paid",
            "payment_intent": "pi_verify_booking_repeat",
            "metadata": {"payment_id": str(payment.id), "booking_id": str(booking.id)},
        }

        first = self.client.post(
            f"/api/bookings/{booking.id}/verify-checkout-session/",
            {"checkout_session_id": "cs_verify_booking_repeat"},
            format="json",
        )
        second = self.client.post(
            f"/api/bookings/{booking.id}/verify-checkout-session/",
            {"checkout_session_id": "cs_verify_booking_repeat"},
            format="json",
        )

        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        booking.refresh_from_db()
        payment.refresh_from_db()
        self.assertEqual(payment.status, Payment.Status.SUCCEEDED)
        self.assertEqual(booking.booking_status, Booking.BookingStatus.CONFIRMED)
        self.assertEqual(mock_send_email.call_count, 1)


class BookingAdminCalendarTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.user = get_user_model().objects.create_superuser(
            username="admin",
            email="admin@example.com",
            password="password123",
        )
        self.performance_option = PerformanceOption.objects.create(
            name="Duo",
            slug="duo",
            description="Duo set",
            price=Decimal("900.00"),
            duration=timedelta(hours=2),
            active=True,
        )
        self.target_date = date(2026, 4, 10)
        Booking.objects.create(
            customer_name="Booked Customer",
            email="booked@example.com",
            phone="111",
            event_date=self.target_date,
            event_time=time(19, 0),
            venue="Example Address",
            location="Auckland",
            performance_option=self.performance_option,
            total_price=Decimal("900.00"),
            deposit_amount=Decimal("540.00"),
            payment_status=Booking.PaymentStatus.PARTIALLY_PAID,
            booking_status=Booking.BookingStatus.CONFIRMED,
        )
        AvailabilitySlot.objects.create(
            date=self.target_date,
            start_time=time(9, 0),
            end_time=time(11, 0),
            notes="Admin hold",
        )

    def test_calendar_month_builder_marks_day_as_mixed(self):
        payload = build_admin_calendar_month(year=2026, month=4)
        target_day = next(day for week in payload["weeks"] for day in week if day["date"] == self.target_date)

        self.assertEqual(target_day["status"], "mixed")
        self.assertEqual(len(target_day["entries"]), 2)

    def test_admin_calendar_view_renders(self):
        self.client.logout()
        self.client.login(username="admin", password="password123")

        response = self.client.get("/admin/bookings/booking/calendar/2026/4/")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Bookings calendar")
        self.assertContains(response, "Booked 7:00pm-9:00pm at Example Address")

    def test_admin_calendar_day_view_renders_entries(self):
        self.client.logout()
        self.client.login(username="admin", password="password123")

        response = self.client.get("/admin/bookings/booking/calendar/day/2026/4/10/")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Blocked 9:00am-11:00am")
        self.assertContains(response, "Booked 7:00pm-9:00pm at Example Address")
