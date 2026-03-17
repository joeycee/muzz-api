from django.urls import path

from bookings.views import (
    BookingAvailabilityAPIView,
    BookingCheckoutSessionAPIView,
    BookingCheckoutSessionVerifyAPIView,
    BookingCreateAPIView,
    BookingDetailAPIView,
    BookingPaymentStatusAPIView,
    PerformanceOptionListAPIView,
)


urlpatterns = [
    path("performance-options/", PerformanceOptionListAPIView.as_view(), name="performance-option-list"),
    path("", BookingCreateAPIView.as_view(), name="booking-create"),
    path("availability/", BookingAvailabilityAPIView.as_view(), name="booking-availability"),
    path("<int:pk>/", BookingDetailAPIView.as_view(), name="booking-detail"),
    path("<int:pk>/checkout-session/", BookingCheckoutSessionAPIView.as_view(), name="booking-checkout-session"),
    path("<int:pk>/verify-checkout-session/", BookingCheckoutSessionVerifyAPIView.as_view(), name="booking-verify-checkout-session"),
    path("<int:pk>/payment-status/", BookingPaymentStatusAPIView.as_view(), name="booking-payment-status"),
]
