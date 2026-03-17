from django.urls import path

from payments.views import PaymentListAPIView, StripeWebhookAPIView


urlpatterns = [
    path("", PaymentListAPIView.as_view(), name="payment-list"),
    path("webhooks/stripe/", StripeWebhookAPIView.as_view(), name="stripe-webhook"),
]
