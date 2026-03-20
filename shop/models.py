from decimal import Decimal
from uuid import uuid4

from django.db import models
from django.utils.text import slugify

from core.models import TimeStampedModel
from customers.models import Customer


class Product(TimeStampedModel):
    class ProductType(models.TextChoices):
        PHYSICAL = "physical", "Physical"
        DIGITAL_SINGLE = "digital_single", "Digital single"
        DIGITAL_ALBUM = "digital_album", "Digital album"

    class SizeProfile(models.TextChoices):
        NONE = "none", "No sizing"
        CLOTHING = "clothing", "Clothing"

    name = models.CharField(max_length=255)
    slug = models.SlugField(unique=True, max_length=255)
    description = models.TextField(blank=True)
    price = models.DecimalField(max_digits=10, decimal_places=2)
    stock = models.PositiveIntegerField(default=0)
    image = models.ImageField(upload_to="products/", blank=True, null=True)
    product_type = models.CharField(
        max_length=20,
        choices=ProductType.choices,
        default=ProductType.PHYSICAL,
    )
    size_profile = models.CharField(
        max_length=20,
        choices=SizeProfile.choices,
        default=SizeProfile.NONE,
    )
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]

    def __str__(self) -> str:
        return self.name

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = slugify(self.name)
        super().save(*args, **kwargs)

    @property
    def primary_image(self):
        primary_gallery_image = self.images.filter(is_primary=True).order_by("sort_order", "id").first()
        if primary_gallery_image:
            return primary_gallery_image.image
        first_gallery_image = self.images.order_by("sort_order", "id").first()
        if first_gallery_image:
            return first_gallery_image.image
        return self.image

    @property
    def is_digital(self) -> bool:
        return self.product_type in {self.ProductType.DIGITAL_SINGLE, self.ProductType.DIGITAL_ALBUM}

    @property
    def has_downloadable_files(self) -> bool:
        return self.digital_tracks.exists()

    @property
    def has_size_options(self) -> bool:
        return self.size_profile == self.SizeProfile.CLOTHING

    @property
    def available_sizes(self) -> list[str]:
        if not self.has_size_options:
            return []
        return [choice for choice, _label in OrderItem.Size.choices]


class ProductImage(TimeStampedModel):
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="images")
    image = models.ImageField(upload_to="products/gallery/")
    alt_text = models.CharField(max_length=255, blank=True)
    sort_order = models.PositiveIntegerField(default=0)
    is_primary = models.BooleanField(default=False)

    class Meta:
        ordering = ["sort_order", "id"]

    def __str__(self) -> str:
        return f"{self.product.name} image #{self.pk or 'new'}"

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        if self.is_primary:
            self.product.images.exclude(pk=self.pk).filter(is_primary=True).update(is_primary=False)


class Order(TimeStampedModel):
    class PaymentStatus(models.TextChoices):
        UNPAID = "unpaid", "Unpaid"
        PENDING = "pending", "Pending"
        PAID = "paid", "Paid"
        FAILED = "failed", "Failed"
        REFUNDED = "refunded", "Refunded"

    class OrderStatus(models.TextChoices):
        DRAFT = "draft", "Draft"
        PENDING = "pending", "Pending"
        PROCESSING = "processing", "Processing"
        FULFILLED = "fulfilled", "Fulfilled"
        CANCELLED = "cancelled", "Cancelled"

    customer = models.ForeignKey(
        Customer,
        on_delete=models.PROTECT,
        related_name="orders",
        blank=True,
        null=True,
    )
    customer_name = models.CharField(max_length=255)
    email = models.EmailField()
    phone = models.CharField(max_length=50, blank=True)
    shipping_address = models.TextField()
    shipping_country = models.CharField(max_length=100, default="New Zealand")
    shipping_amount = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0.00"))
    notes = models.TextField(blank=True)
    download_token = models.UUIDField(default=uuid4, editable=False, unique=True)
    total_amount = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0.00"))
    stock_reserved_at = models.DateTimeField(blank=True, null=True)
    payment_status = models.CharField(
        max_length=20,
        choices=PaymentStatus.choices,
        default=PaymentStatus.UNPAID,
    )
    order_status = models.CharField(
        max_length=20,
        choices=OrderStatus.choices,
        default=OrderStatus.DRAFT,
    )

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"Order #{self.pk} - {self.customer_name}"

    def recalculate_total(self):
        total = sum(item.line_total for item in self.items.all())
        self.total_amount = (total or Decimal("0.00")) + self.shipping_amount
        return self.total_amount

    @property
    def stock_is_reserved(self) -> bool:
        return self.stock_reserved_at is not None

    @property
    def has_downloadable_items(self) -> bool:
        return self.items.filter(
            product__product_type__in=[
                Product.ProductType.DIGITAL_SINGLE,
                Product.ProductType.DIGITAL_ALBUM,
            ]
        ).exists()

    @property
    def download_access_granted(self) -> bool:
        return self.payment_status == self.PaymentStatus.PAID and self.has_downloadable_items

    @property
    def has_physical_items(self) -> bool:
        return self.items.filter(product__product_type=Product.ProductType.PHYSICAL).exists()


class OrderItem(TimeStampedModel):
    class Size(models.TextChoices):
        XXL = "2XL", "2XL"
        XL = "XL", "XL"
        L = "L", "L"
        M = "M", "M"
        S = "S", "S"
        XS = "XS", "XS"
        XXS = "XXS", "XXS"

    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="items")
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="order_items")
    quantity = models.PositiveIntegerField()
    size = models.CharField(max_length=5, choices=Size.choices, blank=True)
    unit_price = models.DecimalField(max_digits=10, decimal_places=2)
    line_total = models.DecimalField(max_digits=10, decimal_places=2)

    class Meta:
        ordering = ["pk"]

    def __str__(self) -> str:
        return f"{self.product.name} x {self.quantity}"

    def save(self, *args, **kwargs):
        self.unit_price = self.unit_price or self.product.price
        self.line_total = (self.unit_price * self.quantity).quantize(Decimal("0.01"))
        super().save(*args, **kwargs)


class DigitalTrack(TimeStampedModel):
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="digital_tracks")
    title = models.CharField(max_length=255)
    track_number = models.PositiveIntegerField(default=1)
    file = models.FileField(upload_to="products/digital_tracks/")
    artwork = models.ImageField(upload_to="products/digital_artwork/", blank=True, null=True)
    duration_seconds = models.PositiveIntegerField(blank=True, null=True)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["track_number", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["product", "track_number"],
                name="unique_digital_track_number_per_product",
            )
        ]

    def __str__(self) -> str:
        return f"{self.product.name} - Track {self.track_number}: {self.title}"
