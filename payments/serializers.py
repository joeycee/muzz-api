from rest_framework import serializers

from payments.models import Payment


class PaymentSerializer(serializers.ModelSerializer):
    class Meta:
        model = Payment
        fields = (
            "id",
            "amount",
            "currency",
            "payment_type",
            "status",
            "stripe_payment_intent_id",
            "stripe_checkout_session_id",
            "stripe_checkout_url",
            "receipt_number",
            "booking",
            "order",
            "created_at",
            "updated_at",
        )


class CheckoutSessionResponseSerializer(serializers.Serializer):
    checkout_session_id = serializers.CharField()
    checkout_url = serializers.URLField()
    payment_id = serializers.IntegerField()
    reused = serializers.BooleanField()
    expires_at = serializers.DateTimeField(allow_null=True)


class PaymentStatusResponseSerializer(serializers.Serializer):
    resource_id = serializers.IntegerField()
    resource_type = serializers.CharField()
    resource_status = serializers.CharField()
    payment_status = serializers.CharField()
    amount = serializers.DecimalField(max_digits=10, decimal_places=2)
    latest_payment = PaymentSerializer(allow_null=True)
