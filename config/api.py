from rest_framework.response import Response
from rest_framework.views import APIView


class ApiRootView(APIView):
    def get(self, request, *args, **kwargs):
        return Response(
            {
                "status": "ok",
                "message": "Mitch API backend",
                "endpoints": {
                    "health": "/api/health/",
                    "testimonials": "/api/testimonials/",
                    "bookings": "/api/bookings/",
                    "availability": "/api/bookings/availability/",
                    "products": "/api/shop/products/",
                    "orders": "/api/shop/orders/",
                    "payments": "/api/payments/",
                    "webhooks": "/api/payments/webhooks/stripe/",
                },
            }
        )
