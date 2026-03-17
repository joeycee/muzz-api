from datetime import date as date_cls
import logging

from django.shortcuts import get_object_or_404
from django.utils.dateparse import parse_date
from rest_framework import generics, status
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from bookings.models import Booking, PerformanceOption
from bookings.serializers import (
    AvailabilityBookingSerializer,
    AvailabilitySlotSerializer,
    BookingCreateSerializer,
    BookingSerializer,
    PerformanceOptionSerializer,
)
from bookings.services import get_availability_for_date
from payments.serializers import CheckoutSessionResponseSerializer, PaymentSerializer
from payments.services import create_booking_checkout_session, mark_payment_succeeded, retrieve_checkout_session

logger = logging.getLogger(__name__)


class PerformanceOptionListAPIView(generics.ListAPIView):
    queryset = PerformanceOption.objects.filter(active=True)
    serializer_class = PerformanceOptionSerializer


class BookingCreateAPIView(generics.CreateAPIView):
    queryset = Booking.objects.select_related("performance_option")
    serializer_class = BookingCreateSerializer

    def create(self, request, *args, **kwargs):
        response = super().create(request, *args, **kwargs)
        booking = Booking.objects.select_related("performance_option").get(pk=response.data["id"])
        return Response(BookingSerializer(booking).data, status=status.HTTP_201_CREATED)


class BookingDetailAPIView(generics.RetrieveAPIView):
    queryset = Booking.objects.select_related("performance_option", "customer")
    serializer_class = BookingSerializer


class BookingAvailabilityAPIView(APIView):
    def get(self, request, *args, **kwargs):
        raw_date = request.query_params.get("date")
        target_date = parse_date(raw_date) if raw_date else date_cls.today()
        payload = get_availability_for_date(target_date)
        return Response(
            {
                "date": payload["date"],
                "conflict_scope": payload["conflict_scope"],
                "default_rule": payload["default_rule"],
                "blocks": AvailabilitySlotSerializer(payload["blocks"], many=True).data,
                "bookings": AvailabilityBookingSerializer(payload["bookings"], many=True).data,
            }
        )


class BookingCheckoutSessionAPIView(APIView):
    def post(self, request, pk, *args, **kwargs):
        booking = get_object_or_404(Booking, pk=pk)
        try:
            session = create_booking_checkout_session(booking=booking)
        except ValueError as exc:
            raise ValidationError({"detail": str(exc)}) from exc
        return Response(CheckoutSessionResponseSerializer(session).data, status=status.HTTP_201_CREATED)


class BookingPaymentStatusAPIView(APIView):
    def get(self, request, pk, *args, **kwargs):
        booking = get_object_or_404(Booking.objects.prefetch_related("payments"), pk=pk)
        payment = booking.payments.order_by("-created_at").first()
        return Response(
            {
                "resource_id": booking.id,
                "resource_type": "booking",
                "resource_status": booking.booking_status,
                "payment_status": booking.payment_status,
                "amount": booking.deposit_amount,
                "latest_payment": PaymentSerializer(payment).data if payment else None,
            }
        )


class BookingCheckoutSessionVerifyAPIView(APIView):
    def post(self, request, pk, *args, **kwargs):
        booking = get_object_or_404(Booking.objects.prefetch_related("payments"), pk=pk)
        checkout_session_id = request.data.get("checkout_session_id", "").strip()
        if not checkout_session_id:
            raise ValidationError({"checkout_session_id": "This field is required."})

        logger.info(
            "Fallback booking checkout verification requested for booking=%s session_id=%s",
            booking.id,
            checkout_session_id,
        )

        try:
            session = retrieve_checkout_session(checkout_session_id=checkout_session_id)
        except Exception as exc:
            logger.exception(
                "Fallback booking verification failed while retrieving session for booking=%s session_id=%s",
                booking.id,
                checkout_session_id,
            )
            raise ValidationError({"detail": "Unable to verify the Stripe Checkout Session."}) from exc

        payment = booking.payments.filter(stripe_checkout_session_id=checkout_session_id).order_by("-created_at").first()
        if not payment:
            payment_id = session.get("metadata", {}).get("payment_id")
            if payment_id:
                payment = booking.payments.filter(pk=payment_id).first()

        if not payment:
            logger.warning(
                "Fallback booking verification could not match payment for booking=%s session_id=%s metadata=%s",
                booking.id,
                checkout_session_id,
                session.get("metadata", {}),
            )
            raise ValidationError({"detail": "No matching local payment record was found for this Checkout Session."})

        if payment.booking_id != booking.id:
            raise ValidationError({"detail": "This Checkout Session does not belong to the requested booking."})

        payment_status = session.get("payment_status")
        session_status = session.get("status")
        if payment_status == "paid" and session_status == "complete":
            mark_payment_succeeded(
                payment,
                payment_intent_id=session.get("payment_intent", ""),
                checkout_session_id=checkout_session_id,
            )
            logger.info(
                "Fallback booking verification marked booking=%s payment=%s as paid/confirmed",
                booking.id,
                payment.id,
            )
        else:
            logger.info(
                "Fallback booking verification found incomplete payment for booking=%s payment=%s status=%s payment_status=%s",
                booking.id,
                payment.id,
                session_status,
                payment_status,
            )

        booking.refresh_from_db()
        payment.refresh_from_db()
        return Response(
            {
                "verified": payment.status == payment.Status.SUCCEEDED,
                "session_id": checkout_session_id,
                "session_status": session_status,
                "stripe_payment_status": payment_status,
                "booking": BookingSerializer(booking).data,
                "payment": PaymentSerializer(payment).data,
            }
        )
