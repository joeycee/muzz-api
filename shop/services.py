from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import F
from django.utils import timezone

from customers.models import Customer
from shop.models import DigitalTrack, Order, OrderItem, Product


NZ_SHIPPING_COUNTRY_VALUES = {"new zealand", "nz", "n.z.", "aotearoa new zealand"}
NZD_FLAT_SHIPPING_RATE = Decimal("10.00")


def get_or_create_customer(*, full_name: str, email: str, phone: str = "") -> Customer:
    customer, _ = Customer.objects.update_or_create(
        email=email,
        defaults={
            "full_name": full_name,
            "phone": phone,
        },
    )
    return customer


def normalize_country_name(country: str) -> str:
    return (country or "").strip().lower()


def calculate_shipping_amount(*, products: list[Product], shipping_country: str) -> Decimal:
    has_physical_items = any(product.product_type == Product.ProductType.PHYSICAL for product in products)
    if not has_physical_items:
        return Decimal("0.00")

    if normalize_country_name(shipping_country) not in NZ_SHIPPING_COUNTRY_VALUES:
        raise ValueError("Sorry, we currently only ship physical products within New Zealand.")

    return NZD_FLAT_SHIPPING_RATE


@transaction.atomic
def create_order(*, validated_data):
    items_data = validated_data.pop("items")
    shipping_country = validated_data.get("shipping_country", "New Zealand")
    customer = get_or_create_customer(
        full_name=validated_data["customer_name"],
        email=validated_data["email"],
        phone=validated_data.get("phone", ""),
    )
    order = Order.objects.create(
        customer=customer,
        order_status=Order.OrderStatus.PENDING,
        payment_status=Order.PaymentStatus.PENDING,
        **validated_data,
    )
    products: list[Product] = []
    running_total = Decimal("0.00")
    for item_data in items_data:
        product = item_data["product"]
        quantity = item_data["quantity"]
        products.append(product)
        if not product.active:
            raise ValueError(f"{product.name} is not available for purchase.")
        if not product.is_digital and product.stock < quantity:
            raise ValueError(f"Insufficient stock for {product.name}.")
        order_item = OrderItem.objects.create(
            order=order,
            product=product,
            quantity=quantity,
            size=item_data.get("size", ""),
            unit_price=product.price,
            line_total=(product.price * quantity).quantize(Decimal("0.01")),
        )
        running_total += order_item.line_total
    shipping_amount = calculate_shipping_amount(products=products, shipping_country=shipping_country)
    order.shipping_amount = shipping_amount
    order.total_amount = running_total + shipping_amount
    order.save(update_fields=["shipping_amount", "total_amount", "updated_at"])
    return order


@transaction.atomic
def reserve_order_stock(order: Order):
    if order.stock_is_reserved:
        return order

    items = list(order.items.select_related("product").order_by("product_id"))
    for item in items:
        product = Product.objects.select_for_update().get(pk=item.product_id)
        if product.is_digital:
            continue
        if not product.active:
            raise ValidationError(f"{product.name} is no longer available for purchase.")
        if product.stock < item.quantity:
            raise ValidationError(f"Insufficient stock for {product.name}.")
        product.stock = F("stock") - item.quantity
        product.save(update_fields=["stock", "updated_at"])

    order.refresh_from_db(fields=["stock_reserved_at"])
    order.stock_reserved_at = timezone.now()
    order.save(update_fields=["stock_reserved_at", "updated_at"])
    return order


@transaction.atomic
def restore_order_stock(order: Order):
    if not order.stock_is_reserved:
        return order

    for item in order.items.select_related("product").order_by("product_id"):
        product = Product.objects.select_for_update().get(pk=item.product_id)
        if product.is_digital:
            continue
        product.stock = F("stock") + item.quantity
        product.save(update_fields=["stock", "updated_at"])

    order.stock_reserved_at = None
    order.save(update_fields=["stock_reserved_at", "updated_at"])
    return order


def get_order_downloadable_tracks(order: Order):
    product_ids = order.items.filter(
        product__product_type__in=[Product.ProductType.DIGITAL_SINGLE, Product.ProductType.DIGITAL_ALBUM]
    ).values_list("product_id", flat=True)
    return DigitalTrack.objects.filter(product_id__in=product_ids).select_related("product")


def can_access_order_downloads(*, order: Order, token: str):
    return str(order.download_token) == str(token) and order.download_access_granted
