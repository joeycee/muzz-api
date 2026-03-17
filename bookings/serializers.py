from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers

from bookings.models import AvailabilitySlot, Booking, PerformanceOption
from bookings.services import create_booking


class PerformanceOptionSerializer(serializers.ModelSerializer):
    class Meta:
        model = PerformanceOption
        fields = ("id", "name", "slug", "description", "price", "duration", "active", "image")


class BookingSerializer(serializers.ModelSerializer):
    performance_option = PerformanceOptionSerializer(read_only=True)

    class Meta:
        model = Booking
        fields = (
            "id",
            "customer_name",
            "email",
            "phone",
            "event_date",
            "event_time",
            "venue",
            "location",
            "performance_option",
            "notes",
            "total_price",
            "deposit_amount",
            "payment_status",
            "booking_status",
            "created_at",
            "updated_at",
            
        )


class BookingCreateSerializer(serializers.ModelSerializer):
    performance_option_id = serializers.PrimaryKeyRelatedField(
        source="performance_option",
        queryset=PerformanceOption.objects.filter(active=True),
    )

    class Meta:
        model = Booking
        fields = (
            "id",
            "customer_name",
            "email",
            "phone",
            "event_date",
            "event_time",
            "venue",
            "location",
            "performance_option_id",
            "notes",
        )
        read_only_fields = ("id",)

    def create(self, validated_data):
        try:
            return create_booking(validated_data=validated_data)
        except DjangoValidationError as exc:
            raise serializers.ValidationError({"detail": exc.messages}) from exc


class AvailabilitySlotSerializer(serializers.ModelSerializer):
    class Meta:
        model = AvailabilitySlot
        fields = ("id", "date", "start_time", "end_time", "is_all_day", "notes")


class AvailabilityBookingSerializer(serializers.ModelSerializer):
    performance_option = PerformanceOptionSerializer(read_only=True)

    class Meta:
        model = Booking
        fields = ("id", "customer_name", "event_time", "venue", "performance_option", "booking_status")
