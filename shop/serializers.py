from django.urls import reverse
from rest_framework import serializers

from shop.models import DigitalTrack, Order, OrderItem, Product, ProductImage
from shop.services import create_order


class ProductImageSerializer(serializers.ModelSerializer):
    class Meta:
        model = ProductImage
        fields = ("id", "image", "alt_text", "sort_order", "is_primary")


class DigitalTrackMetadataSerializer(serializers.ModelSerializer):
    class Meta:
        model = DigitalTrack
        fields = ("id", "title", "track_number", "duration_seconds", "notes", "artwork")


class ProductSerializer(serializers.ModelSerializer):
    images = ProductImageSerializer(many=True, read_only=True)
    primary_image = serializers.SerializerMethodField()
    digital_tracks = DigitalTrackMetadataSerializer(many=True, read_only=True)
    is_digital = serializers.ReadOnlyField()
    has_downloadable_files = serializers.ReadOnlyField()
    has_size_options = serializers.ReadOnlyField()
    available_sizes = serializers.ReadOnlyField()

    def get_primary_image(self, obj):
        image = obj.primary_image
        return image.url if image else None

    class Meta:
        model = Product
        fields = (
            "id",
            "name",
            "slug",
            "description",
            "price",
            "stock",
            "image",
            "primary_image",
            "images",
            "product_type",
            "size_profile",
            "has_size_options",
            "available_sizes",
            "is_digital",
            "has_downloadable_files",
            "digital_tracks",
            "active",
        )


class OrderItemSerializer(serializers.ModelSerializer):
    product = ProductSerializer(read_only=True)
    size_label = serializers.SerializerMethodField()

    def get_size_label(self, obj):
        return obj.get_size_display() if obj.size else ""

    class Meta:
        model = OrderItem
        fields = ("id", "product", "quantity", "size", "size_label", "unit_price", "line_total")


class OrderItemCreateSerializer(serializers.ModelSerializer):
    product_id = serializers.PrimaryKeyRelatedField(source="product", queryset=Product.objects.filter(active=True))
    size = serializers.ChoiceField(choices=OrderItem.Size.choices, required=False, allow_blank=True)

    class Meta:
        model = OrderItem
        fields = ("product_id", "quantity", "size")

    def validate(self, attrs):
        product = attrs["product"]
        size = attrs.get("size", "")
        if product.has_size_options and not size:
            raise serializers.ValidationError({"size": "Size is required for clothing products."})
        if not product.has_size_options and size:
            raise serializers.ValidationError({"size": "Size can only be selected for clothing products."})
        return attrs


class OrderSerializer(serializers.ModelSerializer):
    items = OrderItemSerializer(many=True, read_only=True)
    has_downloadable_items = serializers.ReadOnlyField()
    download_access_granted = serializers.ReadOnlyField()
    download_token = serializers.UUIDField(read_only=True)

    class Meta:
        model = Order
        fields = (
            "id",
            "customer_name",
            "email",
            "phone",
            "shipping_address",
            "shipping_country",
            "shipping_amount",
            "notes",
            "total_amount",
            "payment_status",
            "order_status",
            "has_downloadable_items",
            "download_access_granted",
            "download_token",
            "items",
            "created_at",
            "updated_at",
        )


class OrderCreateSerializer(serializers.ModelSerializer):
    items = OrderItemCreateSerializer(many=True)

    class Meta:
        model = Order
        fields = ("id", "customer_name", "email", "phone", "shipping_address", "shipping_country", "notes", "items")
        read_only_fields = ("id",)

    def create(self, validated_data):
        try:
            return create_order(validated_data=validated_data)
        except ValueError as exc:
            raise serializers.ValidationError({"items": str(exc)}) from exc


class DownloadableTrackSerializer(serializers.ModelSerializer):
    product_id = serializers.IntegerField(source="product.id", read_only=True)
    product_name = serializers.CharField(source="product.name", read_only=True)
    download_url = serializers.SerializerMethodField()

    class Meta:
        model = DigitalTrack
        fields = (
            "id",
            "product_id",
            "product_name",
            "title",
            "track_number",
            "duration_seconds",
            "notes",
            "artwork",
            "download_url",
        )

    def get_download_url(self, obj):
        order = self.context["order"]
        request = self.context.get("request")
        path = reverse("order-download-track", kwargs={"pk": order.pk, "track_id": obj.pk})
        if request is None:
            return f"{path}?token={order.download_token}"
        return request.build_absolute_uri(f"{path}?token={order.download_token}")
