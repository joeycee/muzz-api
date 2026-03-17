from django.db import models

from core.models import TimeStampedModel


class NotificationLog(TimeStampedModel):
    recipient = models.EmailField()
    subject = models.CharField(max_length=255)
    template_name = models.CharField(max_length=255)
    status = models.CharField(max_length=30, default="queued")
    error_message = models.TextField(blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"{self.recipient} - {self.subject}"
