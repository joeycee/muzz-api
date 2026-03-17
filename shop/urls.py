from django.urls import path

from shop.views import (
    OrderCheckoutSessionAPIView,
    OrderCheckoutSessionVerifyAPIView,
    OrderCreateAPIView,
    OrderDownloadListAPIView,
    OrderDetailAPIView,
    OrderPaymentStatusAPIView,
    OrderTrackDownloadAPIView,
    ProductDetailAPIView,
    ProductListAPIView,
)


urlpatterns = [
    path("products/", ProductListAPIView.as_view(), name="product-list"),
    path("products/<slug:slug>/", ProductDetailAPIView.as_view(), name="product-detail"),
    path("orders/", OrderCreateAPIView.as_view(), name="order-create"),
    path("orders/<int:pk>/", OrderDetailAPIView.as_view(), name="order-detail"),
    path("orders/<int:pk>/checkout-session/", OrderCheckoutSessionAPIView.as_view(), name="order-checkout-session"),
    path("orders/<int:pk>/verify-checkout-session/", OrderCheckoutSessionVerifyAPIView.as_view(), name="order-verify-checkout-session"),
    path("orders/<int:pk>/payment-status/", OrderPaymentStatusAPIView.as_view(), name="order-payment-status"),
    path("orders/<int:pk>/downloads/", OrderDownloadListAPIView.as_view(), name="order-download-list"),
    path("orders/<int:pk>/downloads/<int:track_id>/", OrderTrackDownloadAPIView.as_view(), name="order-download-track"),
]
