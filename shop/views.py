from django.http import FileResponse, Http404
from django.core.exceptions import ValidationError as DjangoValidationError
from django.shortcuts import get_object_or_404
from rest_framework import generics, status
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView
import logging

from payments.serializers import CheckoutSessionResponseSerializer, PaymentSerializer
from payments.services import create_order_checkout_session, mark_payment_succeeded, retrieve_checkout_session
from shop.models import Order, Product
from shop.serializers import DownloadableTrackSerializer, OrderCreateSerializer, OrderSerializer, ProductSerializer
from shop.services import can_access_order_downloads, get_order_downloadable_tracks

logger = logging.getLogger(__name__)


class ProductListAPIView(generics.ListAPIView):
    queryset = Product.objects.filter(active=True).prefetch_related("images", "digital_tracks")
    serializer_class = ProductSerializer


class ProductDetailAPIView(generics.RetrieveAPIView):
    queryset = Product.objects.filter(active=True).prefetch_related("images", "digital_tracks")
    serializer_class = ProductSerializer
    lookup_field = "slug"


class OrderCreateAPIView(generics.CreateAPIView):
    queryset = Order.objects.prefetch_related("items__product")
    serializer_class = OrderCreateSerializer

    def create(self, request, *args, **kwargs):
        response = super().create(request, *args, **kwargs)
        order = Order.objects.prefetch_related("items__product").get(pk=response.data["id"])
        return Response(OrderSerializer(order).data, status=status.HTTP_201_CREATED)


class OrderDetailAPIView(generics.RetrieveAPIView):
    queryset = Order.objects.prefetch_related("items__product")
    serializer_class = OrderSerializer


class OrderCheckoutSessionAPIView(APIView):
    def post(self, request, pk, *args, **kwargs):
        order = get_object_or_404(Order.objects.prefetch_related("items__product"), pk=pk)
        try:
            session = create_order_checkout_session(order=order)
        except DjangoValidationError as exc:
            raise ValidationError({"detail": exc.messages}) from exc
        except ValueError as exc:
            raise ValidationError({"detail": str(exc)}) from exc
        return Response(CheckoutSessionResponseSerializer(session).data, status=status.HTTP_201_CREATED)


class OrderPaymentStatusAPIView(APIView):
    def get(self, request, pk, *args, **kwargs):
        order = get_object_or_404(Order.objects.prefetch_related("payments"), pk=pk)
        payment = order.payments.order_by("-created_at").first()
        return Response(
            {
                "resource_id": order.id,
                "resource_type": "order",
                "resource_status": order.order_status,
                "payment_status": order.payment_status,
                "amount": order.total_amount,
                "has_downloadable_items": order.has_downloadable_items,
                "download_access_granted": order.download_access_granted,
                "latest_payment": PaymentSerializer(payment).data if payment else None,
            }
        )


class OrderCheckoutSessionVerifyAPIView(APIView):
    def post(self, request, pk, *args, **kwargs):
        order = get_object_or_404(Order.objects.prefetch_related("payments"), pk=pk)
        checkout_session_id = request.data.get("checkout_session_id", "").strip()
        if not checkout_session_id:
            raise ValidationError({"checkout_session_id": "This field is required."})

        logger.info(
            "Fallback checkout verification requested for order=%s session_id=%s",
            order.id,
            checkout_session_id,
        )

        try:
            session = retrieve_checkout_session(checkout_session_id=checkout_session_id)
        except Exception as exc:
            logger.exception(
                "Fallback checkout verification failed while retrieving session for order=%s session_id=%s",
                order.id,
                checkout_session_id,
            )
            raise ValidationError({"detail": "Unable to verify the Stripe Checkout Session."}) from exc

        payment = order.payments.filter(stripe_checkout_session_id=checkout_session_id).order_by("-created_at").first()
        if not payment:
            payment_id = session.get("metadata", {}).get("payment_id")
            if payment_id:
                payment = order.payments.filter(pk=payment_id).first()

        if not payment:
            logger.warning(
                "Fallback checkout verification could not match payment for order=%s session_id=%s metadata=%s",
                order.id,
                checkout_session_id,
                session.get("metadata", {}),
            )
            raise ValidationError({"detail": "No matching local payment record was found for this Checkout Session."})

        if payment.order_id != order.id:
            raise ValidationError({"detail": "This Checkout Session does not belong to the requested order."})

        payment_status = session.get("payment_status")
        session_status = session.get("status")
        if payment_status == "paid" and session_status == "complete":
            mark_payment_succeeded(
                payment,
                payment_intent_id=session.get("payment_intent", ""),
                checkout_session_id=checkout_session_id,
            )
            logger.info(
                "Fallback checkout verification marked order=%s payment=%s as paid",
                order.id,
                payment.id,
            )
        else:
            logger.info(
                "Fallback checkout verification found incomplete payment for order=%s payment=%s status=%s payment_status=%s",
                order.id,
                payment.id,
                session_status,
                payment_status,
            )

        order.refresh_from_db()
        payment.refresh_from_db()
        return Response(
            {
                "verified": payment.status == payment.Status.SUCCEEDED,
                "session_id": checkout_session_id,
                "session_status": session_status,
                "stripe_payment_status": payment_status,
                "order": OrderSerializer(order).data,
                "payment": PaymentSerializer(payment).data,
            }
        )


class OrderDownloadListAPIView(APIView):
    def get(self, request, pk, *args, **kwargs):
        order = get_object_or_404(Order.objects.prefetch_related("items__product"), pk=pk)
        token = request.query_params.get("token", "")
        if not can_access_order_downloads(order=order, token=token):
            raise ValidationError({"detail": "Download access is not available for this order."})

        tracks = get_order_downloadable_tracks(order)
        serializer = DownloadableTrackSerializer(tracks, many=True, context={"request": request, "order": order})
        return Response(
            {
                "order_id": order.id,
                "has_downloadable_items": order.has_downloadable_items,
                "download_access_granted": order.download_access_granted,
                "tracks": serializer.data,
            }
        )


class OrderTrackDownloadAPIView(APIView):
    def get(self, request, pk, track_id, *args, **kwargs):
        order = get_object_or_404(Order.objects.prefetch_related("items__product"), pk=pk)
        token = request.query_params.get("token", "")
        if not can_access_order_downloads(order=order, token=token):
            raise ValidationError({"detail": "Download access is not available for this order."})

        track = get_object_or_404(get_order_downloadable_tracks(order), pk=track_id)
        if not track.file or not track.file.storage.exists(track.file.name):
            raise Http404("Requested file is missing.")

        return FileResponse(track.file.open("rb"), as_attachment=True, filename=track.file.name.rsplit("/", 1)[-1])
