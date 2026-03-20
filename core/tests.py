from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from core.models import Testimonial


@override_settings(MEDIA_ROOT="/tmp/mitch-core-test-media")
class TestimonialApiTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.active_testimonial = Testimonial.objects.create(
            name="Jamie Example",
            description="Absolutely incredible to work with from start to finish.",
            rating=5,
            sort_order=1,
            profile_image=SimpleUploadedFile("jamie.jpg", b"img", content_type="image/jpeg"),
        )
        Testimonial.objects.create(
            name="Hidden Example",
            description="Should not show up publicly.",
            rating=4,
            active=False,
            sort_order=0,
        )

    def test_testimonial_list_returns_active_items_only(self):
        response = self.client.get("/api/testimonials/")

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(len(body), 1)
        self.assertEqual(body[0]["name"], "Jamie Example")
        self.assertEqual(body[0]["rating"], 5)
        self.assertTrue(body[0]["profile_image"].endswith("testimonials/jamie.jpg"))
