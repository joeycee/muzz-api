from rest_framework import generics, serializers
from rest_framework.response import Response
from rest_framework.views import APIView

from core.models import Testimonial


class HealthCheckAPIView(APIView):
    authentication_classes = []
    permission_classes = []

    def get(self, request, *args, **kwargs):
        return Response({"status": "ok"})


class TestimonialSerializer(serializers.ModelSerializer):
    profile_image = serializers.ImageField(read_only=True)

    class Meta:
        model = Testimonial
        fields = (
            "id",
            "name",
            "description",
            "rating",
            "profile_image",
            "active",
            "sort_order",
        )


class TestimonialListAPIView(generics.ListAPIView):
    authentication_classes = []
    permission_classes = []
    queryset = Testimonial.objects.filter(active=True)
    serializer_class = TestimonialSerializer
