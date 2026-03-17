from datetime import timedelta
from decimal import Decimal

from django.core.management.base import BaseCommand
from django.utils.text import slugify

from bookings.models import PerformanceOption
from shop.models import Product


class Command(BaseCommand):
    help = "Seed sample performance options, availability slots, and shop products."

    def handle(self, *args, **options):
        performance_options = [
            {
                "name": "Solo Performance",
                "description": "A compact solo set for smaller events.",
                "price": Decimal("500.00"),
                "duration": timedelta(hours=1),
            },
            {
                "name": "Duo Performance",
                "description": "A fuller live show suitable for most private events.",
                "price": Decimal("900.00"),
                "duration": timedelta(hours=2),
            },
            {
                "name": "Premium Feature Set",
                "description": "Long-form headline performance with premium setup.",
                "price": Decimal("1500.00"),
                "duration": timedelta(hours=3),
            },
        ]
        for option in performance_options:
            PerformanceOption.objects.update_or_create(
                slug=slugify(option["name"]),
                defaults={**option, "active": True},
            )

        products = [
            {
                "name": "Signed Poster",
                "description": "Limited-run signed event poster.",
                "price": Decimal("25.00"),
                "stock": 50,
            },
            {
                "name": "Tour T-Shirt",
                "description": "Soft cotton shirt with tour artwork.",
                "price": Decimal("35.00"),
                "stock": 75,
            },
            {
                "name": "VIP Bundle",
                "description": "Poster, shirt, and backstage pass lanyard.",
                "price": Decimal("85.00"),
                "stock": 20,
            },
        ]
        for product in products:
            Product.objects.update_or_create(
                slug=slugify(product["name"]),
                defaults={**product, "active": True},
            )

        self.stdout.write(self.style.SUCCESS("Sample data created or updated."))
