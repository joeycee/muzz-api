from decimal import Decimal
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from payments.models import Payment
from payments.services import create_order_checkout_session, mark_payment_canceled, mark_payment_refunded, mark_payment_succeeded
from shop.models import DigitalTrack, Order, Product, ProductImage


@override_settings(MEDIA_ROOT="/tmp/muzz-api-test-media")
class ShopFlowTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.product = Product.objects.create(
            name="Poster",
            slug="poster",
            description="Signed poster",
            price=Decimal("25.00"),
            stock=10,
            active=True,
        )
        self.shirt = Product.objects.create(
            name="Tour Tee",
            slug="tour-tee",
            description="Black tour t-shirt",
            price=Decimal("45.00"),
            stock=12,
            product_type=Product.ProductType.PHYSICAL,
            size_profile=Product.SizeProfile.CLOTHING,
            active=True,
        )
        self.digital_single = Product.objects.create(
            name="Roots Anthem",
            slug="roots-anthem",
            description="Digital single",
            price=Decimal("5.00"),
            stock=0,
            product_type=Product.ProductType.DIGITAL_SINGLE,
            active=True,
        )
        self.digital_album = Product.objects.create(
            name="Dub Nights",
            slug="dub-nights",
            description="Digital album",
            price=Decimal("12.00"),
            stock=0,
            product_type=Product.ProductType.DIGITAL_ALBUM,
            active=True,
        )
        self.single_track = DigitalTrack.objects.create(
            product=self.digital_single,
            title="Roots Anthem",
            track_number=1,
            file=SimpleUploadedFile("roots-anthem.mp3", b"single-audio", content_type="audio/mpeg"),
        )
        self.album_track_1 = DigitalTrack.objects.create(
            product=self.digital_album,
            title="Dub Intro",
            track_number=1,
            file=SimpleUploadedFile("dub-intro.mp3", b"album-audio-1", content_type="audio/mpeg"),
        )
        self.album_track_2 = DigitalTrack.objects.create(
            product=self.digital_album,
            title="Bassline River",
            track_number=2,
            file=SimpleUploadedFile("bassline-river.mp3", b"album-audio-2", content_type="audio/mpeg"),
        )

    def order_payload(self, **overrides):
        payload = {
            "customer_name": "Jordan Example",
            "email": "jordan@example.com",
            "phone": "999",
            "shipping_address": "1 Example Street",
            "shipping_country": "New Zealand",
            "notes": "Leave at front desk",
            "items": [{"product_id": self.product.id, "quantity": 2}],
        }
        payload.update(overrides)
        return payload

    def test_order_creation_does_not_deduct_stock(self):
        response = self.client.post("/api/shop/orders/", self.order_payload(), format="json")

        self.assertEqual(response.status_code, 201)
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock, 10)
        order = Order.objects.get()
        self.assertFalse(order.stock_is_reserved)
        self.assertEqual(order.shipping_amount, Decimal("10.00"))
        self.assertEqual(order.total_amount, Decimal("60.00"))

    def test_digital_products_do_not_need_stock_to_be_ordered(self):
        response = self.client.post(
            "/api/shop/orders/",
            self.order_payload(
                shipping_country="Australia",
                items=[
                    {"product_id": self.digital_single.id, "quantity": 1},
                    {"product_id": self.digital_album.id, "quantity": 1},
                ]
            ),
            format="json",
        )

        self.assertEqual(response.status_code, 201)
        order = Order.objects.get(pk=response.json()["id"])
        self.assertTrue(order.has_downloadable_items)
        self.assertFalse(order.stock_is_reserved)
        self.assertEqual(order.shipping_amount, Decimal("0.00"))
        self.assertEqual(order.total_amount, Decimal("17.00"))

    def test_physical_products_cannot_ship_internationally(self):
        response = self.client.post(
            "/api/shop/orders/",
            self.order_payload(shipping_country="Australia"),
            format="json",
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn(
            "Sorry, we currently only ship physical products within New Zealand.",
            str(response.json()),
        )

    def test_mixed_order_applies_nz_shipping_rule(self):
        response = self.client.post(
            "/api/shop/orders/",
            self.order_payload(
                items=[
                    {"product_id": self.product.id, "quantity": 1},
                    {"product_id": self.digital_single.id, "quantity": 1},
                ]
            ),
            format="json",
        )

        self.assertEqual(response.status_code, 201)
        order = Order.objects.get(pk=response.json()["id"])
        self.assertEqual(order.shipping_amount, Decimal("10.00"))
        self.assertEqual(order.total_amount, Decimal("40.00"))

    @patch("payments.services.stripe.checkout.Session.create")
    def test_checkout_reserves_stock_and_reuses_pending_session(self, mock_session_create):
        order_response = self.client.post("/api/shop/orders/", self.order_payload(), format="json")
        order = Order.objects.get(pk=order_response.json()["id"])
        mock_session_create.return_value = type(
            "StripeSession",
            (),
            {"id": "cs_test_order", "url": "https://checkout.test/order", "expires_at": 1_900_000_000},
        )()

        first = self.client.post(f"/api/shop/orders/{order.id}/checkout-session/", format="json")
        second = self.client.post(f"/api/shop/orders/{order.id}/checkout-session/", format="json")

        self.assertEqual(first.status_code, 201)
        self.assertEqual(second.status_code, 201)
        self.product.refresh_from_db()
        order.refresh_from_db()
        self.assertEqual(self.product.stock, 8)
        self.assertTrue(order.stock_is_reserved)
        self.assertTrue(second.json()["reused"])
        self.assertEqual(mock_session_create.call_count, 1)
        kwargs = mock_session_create.call_args.kwargs
        self.assertEqual(len(kwargs["line_items"]), 2)
        self.assertEqual(kwargs["line_items"][0]["price_data"]["currency"], "nzd")
        self.assertEqual(kwargs["line_items"][-1]["price_data"]["product_data"]["name"], "Shipping")
        payment = order.payments.get()
        self.assertEqual(payment.currency, "nzd")

    @patch("payments.services.stripe.checkout.Session.create")
    def test_cancelled_payment_restores_reserved_stock(self, mock_session_create):
        order_response = self.client.post("/api/shop/orders/", self.order_payload(), format="json")
        order = Order.objects.get(pk=order_response.json()["id"])
        mock_session_create.return_value = type(
            "StripeSession",
            (),
            {"id": "cs_test_cancel", "url": "https://checkout.test/cancel", "expires_at": 1_900_000_000},
        )()

        create_order_checkout_session(order=order)
        payment = order.payments.get()
        mark_payment_canceled(payment, event_id="evt_cancel", checkout_session_id="cs_test_cancel")

        self.product.refresh_from_db()
        order.refresh_from_db()
        payment.refresh_from_db()
        self.assertEqual(self.product.stock, 10)
        self.assertFalse(order.stock_is_reserved)
        self.assertEqual(payment.status, payment.Status.CANCELED)

    def test_product_can_have_multiple_images_in_api(self):
        ProductImage.objects.create(product=self.product, sort_order=1, is_primary=True, image="products/gallery/poster-1.jpg")
        ProductImage.objects.create(product=self.product, sort_order=2, image="products/gallery/poster-2.jpg")

        response = self.client.get("/api/shop/products/")

        self.assertEqual(response.status_code, 200)
        body = next(item for item in response.json() if item["slug"] == self.product.slug)
        self.assertEqual(len(body["images"]), 2)
        self.assertTrue(body["primary_image"].endswith("products/gallery/poster-1.jpg"))

    def test_clothing_product_exposes_available_sizes_in_api(self):
        response = self.client.get(f"/api/shop/products/{self.shirt.slug}/")

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["size_profile"], Product.SizeProfile.CLOTHING)
        self.assertTrue(body["has_size_options"])
        self.assertEqual(body["available_sizes"], ["2XL", "XL", "L", "M", "S", "XS", "XXS"])

    def test_clothing_order_requires_size(self):
        response = self.client.post(
            "/api/shop/orders/",
            self.order_payload(items=[{"product_id": self.shirt.id, "quantity": 1}]),
            format="json",
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn("Size is required for clothing products.", str(response.json()))

    def test_clothing_order_accepts_valid_size_and_returns_it(self):
        response = self.client.post(
            "/api/shop/orders/",
            self.order_payload(items=[{"product_id": self.shirt.id, "quantity": 1, "size": "M"}]),
            format="json",
        )

        self.assertEqual(response.status_code, 201)
        order = Order.objects.get(pk=response.json()["id"])
        item = order.items.get()
        self.assertEqual(item.size, "M")
        self.assertEqual(response.json()["items"][0]["size"], "M")

    def test_non_clothing_order_rejects_size(self):
        response = self.client.post(
            "/api/shop/orders/",
            self.order_payload(items=[{"product_id": self.product.id, "quantity": 1, "size": "M"}]),
            format="json",
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn("Size can only be selected for clothing products.", str(response.json()))

    def test_digital_product_metadata_is_exposed_without_raw_file_urls(self):
        response = self.client.get(f"/api/shop/products/{self.digital_album.slug}/")

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["product_type"], Product.ProductType.DIGITAL_ALBUM)
        self.assertTrue(body["has_downloadable_files"])
        self.assertEqual(len(body["digital_tracks"]), 2)
        self.assertNotIn("file", body["digital_tracks"][0])

    def test_paid_order_can_list_downloadable_tracks(self):
        response = self.client.post(
            "/api/shop/orders/",
            self.order_payload(
                items=[
                    {"product_id": self.digital_single.id, "quantity": 1},
                    {"product_id": self.digital_album.id, "quantity": 1},
                    {"product_id": self.product.id, "quantity": 1},
                ]
            ),
            format="json",
        )
        order = Order.objects.get(pk=response.json()["id"])
        payment = Payment.objects.create(
            order=order,
            amount=order.total_amount,
            currency="usd",
            payment_type=Payment.PaymentType.PRODUCT_ORDER,
            status=Payment.Status.PENDING,
        )

        mark_payment_succeeded(payment, event_id="evt_paid_downloads")
        download_response = self.client.get(f"/api/shop/orders/{order.id}/downloads/?token={order.download_token}")

        self.assertEqual(download_response.status_code, 200)
        body = download_response.json()
        self.assertTrue(body["download_access_granted"])
        self.assertEqual(len(body["tracks"]), 3)
        self.assertIn(f"/api/shop/orders/{order.id}/downloads/", body["tracks"][0]["download_url"])

    def test_paid_order_can_download_track_file(self):
        response = self.client.post(
            "/api/shop/orders/",
            self.order_payload(items=[{"product_id": self.digital_single.id, "quantity": 1}]),
            format="json",
        )
        order = Order.objects.get(pk=response.json()["id"])
        payment = Payment.objects.create(
            order=order,
            amount=order.total_amount,
            currency="usd",
            payment_type=Payment.PaymentType.PRODUCT_ORDER,
            status=Payment.Status.PENDING,
        )

        mark_payment_succeeded(payment, event_id="evt_paid_file")
        download_response = self.client.get(
            f"/api/shop/orders/{order.id}/downloads/{self.single_track.id}/?token={order.download_token}"
        )

        self.assertEqual(download_response.status_code, 200)
        self.assertIn('attachment; filename="roots-anthem', download_response["Content-Disposition"])

    @patch("payments.services.send_order_confirmation_email")
    @patch("shop.views.retrieve_checkout_session")
    def test_verify_checkout_session_fallback_marks_order_paid(self, mock_retrieve_session, mock_send_email):
        order_response = self.client.post(
            "/api/shop/orders/",
            self.order_payload(items=[{"product_id": self.digital_single.id, "quantity": 1}]),
            format="json",
        )
        order = Order.objects.get(pk=order_response.json()["id"])
        payment = Payment.objects.create(
            order=order,
            amount=order.total_amount,
            currency="usd",
            payment_type=Payment.PaymentType.PRODUCT_ORDER,
            status=Payment.Status.PENDING,
            stripe_checkout_session_id="cs_verify_paid",
        )
        mock_retrieve_session.return_value = {
            "id": "cs_verify_paid",
            "status": "complete",
            "payment_status": "paid",
            "payment_intent": "pi_verify_paid",
            "metadata": {"payment_id": str(payment.id), "order_id": str(order.id)},
        }

        response = self.client.post(
            f"/api/shop/orders/{order.id}/verify-checkout-session/",
            {"checkout_session_id": "cs_verify_paid"},
            format="json",
        )

        self.assertEqual(response.status_code, 200)
        order.refresh_from_db()
        payment.refresh_from_db()
        self.assertTrue(response.json()["verified"])
        self.assertEqual(payment.status, Payment.Status.SUCCEEDED)
        self.assertEqual(order.payment_status, Order.PaymentStatus.PAID)
        self.assertTrue(order.download_access_granted)
        self.assertEqual(mock_send_email.call_count, 1)

    @patch("shop.views.retrieve_checkout_session")
    def test_verify_checkout_session_requires_valid_session_id(self, mock_retrieve_session):
        order_response = self.client.post(
            "/api/shop/orders/",
            self.order_payload(items=[{"product_id": self.digital_single.id, "quantity": 1}]),
            format="json",
        )
        order = Order.objects.get(pk=order_response.json()["id"])

        missing_response = self.client.post(
            f"/api/shop/orders/{order.id}/verify-checkout-session/",
            {},
            format="json",
        )

        self.assertEqual(missing_response.status_code, 400)
        self.assertFalse(mock_retrieve_session.called)

    @patch("payments.services.send_order_confirmation_email")
    @patch("shop.views.retrieve_checkout_session")
    def test_verify_checkout_session_is_idempotent_for_paid_order(self, mock_retrieve_session, mock_send_email):
        order_response = self.client.post(
            "/api/shop/orders/",
            self.order_payload(items=[{"product_id": self.digital_single.id, "quantity": 1}]),
            format="json",
        )
        order = Order.objects.get(pk=order_response.json()["id"])
        payment = Payment.objects.create(
            order=order,
            amount=order.total_amount,
            currency="usd",
            payment_type=Payment.PaymentType.PRODUCT_ORDER,
            status=Payment.Status.PENDING,
            stripe_checkout_session_id="cs_verify_repeat",
        )
        mock_retrieve_session.return_value = {
            "id": "cs_verify_repeat",
            "status": "complete",
            "payment_status": "paid",
            "payment_intent": "pi_verify_repeat",
            "metadata": {"payment_id": str(payment.id), "order_id": str(order.id)},
        }

        first = self.client.post(
            f"/api/shop/orders/{order.id}/verify-checkout-session/",
            {"checkout_session_id": "cs_verify_repeat"},
            format="json",
        )
        second = self.client.post(
            f"/api/shop/orders/{order.id}/verify-checkout-session/",
            {"checkout_session_id": "cs_verify_repeat"},
            format="json",
        )

        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        payment.refresh_from_db()
        order.refresh_from_db()
        self.assertEqual(payment.status, Payment.Status.SUCCEEDED)
        self.assertEqual(order.payment_status, Order.PaymentStatus.PAID)
        self.assertEqual(mock_send_email.call_count, 1)

    def test_unpaid_or_wrong_token_cannot_access_downloads(self):
        response = self.client.post(
            "/api/shop/orders/",
            self.order_payload(items=[{"product_id": self.digital_single.id, "quantity": 1}]),
            format="json",
        )
        order = Order.objects.get(pk=response.json()["id"])

        unpaid_response = self.client.get(f"/api/shop/orders/{order.id}/downloads/?token={order.download_token}")
        wrong_token_response = self.client.get(f"/api/shop/orders/{order.id}/downloads/?token=bad-token")

        self.assertEqual(unpaid_response.status_code, 400)
        self.assertEqual(wrong_token_response.status_code, 400)

    def test_refunded_order_loses_download_access(self):
        response = self.client.post(
            "/api/shop/orders/",
            self.order_payload(items=[{"product_id": self.digital_single.id, "quantity": 1}]),
            format="json",
        )
        order = Order.objects.get(pk=response.json()["id"])
        payment = Payment.objects.create(
            order=order,
            amount=order.total_amount,
            currency="usd",
            payment_type=Payment.PaymentType.PRODUCT_ORDER,
            status=Payment.Status.PENDING,
        )

        mark_payment_succeeded(payment, event_id="evt_downloads_ok")
        mark_payment_refunded(payment, event_id="evt_downloads_refund")
        response = self.client.get(f"/api/shop/orders/{order.id}/downloads/?token={order.download_token}")

        self.assertEqual(response.status_code, 400)
