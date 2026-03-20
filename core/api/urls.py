from django.urls import path

from core.api.views import HealthCheckAPIView, TestimonialListAPIView


urlpatterns = [
    path("health/", HealthCheckAPIView.as_view(), name="health-check"),
    path("testimonials/", TestimonialListAPIView.as_view(), name="testimonial-list"),
]
