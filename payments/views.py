from django.conf import settings
from django.http import HttpResponse
from rest_framework import generics, status
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView
import logging

import stripe

from payments.models import Payment
from payments.serializers import PaymentSerializer
from payments.services import (
    find_payment_for_event,
    mark_payment_canceled,
    mark_payment_expired,
    mark_payment_failed,
    mark_payment_refunded,
    mark_payment_succeeded,
    mark_webhook_event_processed,
    record_webhook_event,
)

logger = logging.getLogger(__name__)


class PaymentListAPIView(generics.ListAPIView):
    queryset = Payment.objects.select_related("booking", "order")
    serializer_class = PaymentSerializer


class StripeWebhookAPIView(APIView):
    authentication_classes = []
    permission_classes = []

    def post(self, request, *args, **kwargs):
        payload = request.body
        sig_header = request.headers.get("Stripe-Signature", "")
        logger.warning(
            "Stripe webhook endpoint hit: path=%s content_length=%s signature_present=%s",
            request.path,
            len(payload or b""),
            bool(sig_header),
        )

        try:
            event = stripe.Webhook.construct_event(
                payload=payload,
                sig_header=sig_header,
                secret=settings.STRIPE_WEBHOOK_SECRET,
            )
        except (ValueError, stripe.error.SignatureVerificationError):
            logger.exception("Stripe webhook signature verification failed or payload was invalid.")
            return HttpResponse(status=400)

        event_type = event["type"]
        data_object = event["data"]["object"]
        logger.info("Stripe webhook received: event_type=%s event_id=%s", event_type, event["id"])
        checkout_session_id = data_object.get("id") if event_type.startswith("checkout.session.") else ""
        payment_intent_id = data_object.get("payment_intent") or data_object.get("id", "")
        payment = find_payment_for_event(
            checkout_session_id=checkout_session_id,
            payment_intent_id=payment_intent_id,
            metadata=data_object.get("metadata", {}),
        )
        if payment:
            logger.info(
                "Stripe webhook matched payment=%s order=%s booking=%s session=%s intent=%s",
                payment.id,
                payment.order_id,
                payment.booking_id,
                checkout_session_id or payment.stripe_checkout_session_id,
                payment_intent_id or payment.stripe_payment_intent_id,
            )
        else:
            logger.warning(
                "Stripe webhook could not match local payment for event_id=%s session=%s intent=%s metadata=%s",
                event["id"],
                checkout_session_id,
                payment_intent_id,
                data_object.get("metadata", {}),
            )
        webhook_event, created = record_webhook_event(
            stripe_event_id=event["id"],
            event_type=event_type,
            payload=event,
            payment=payment,
        )
        if not created and webhook_event.processed:
            return Response({"received": True, "idempotent": True}, status=status.HTTP_200_OK)

        if event_type == "checkout.session.completed":
            if payment:
                logger.info("Processing checkout.session.completed for payment=%s", payment.id)
                mark_payment_succeeded(
                    payment,
                    event_id=event["id"],
                    payment_intent_id=data_object.get("payment_intent", ""),
                    checkout_session_id=data_object.get("id", ""),
                )
        elif event_type == "payment_intent.payment_failed":
            if payment:
                mark_payment_failed(
                    payment,
                    event_id=event["id"],
                    payment_intent_id=data_object.get("id", ""),
                )
        elif event_type == "checkout.session.expired":
            if payment:
                mark_payment_expired(
                    payment,
                    event_id=event["id"],
                    checkout_session_id=data_object.get("id", ""),
                )
        elif event_type == "payment_intent.canceled":
            if payment:
                mark_payment_canceled(
                    payment,
                    event_id=event["id"],
                    payment_intent_id=data_object.get("id", ""),
                )
        elif event_type == "charge.refunded":
            if payment:
                mark_payment_refunded(
                    payment,
                    event_id=event["id"],
                    payment_intent_id=data_object.get("payment_intent", ""),
                )

        mark_webhook_event_processed(webhook_event)
        return Response({"received": True}, status=status.HTTP_200_OK)
