import uuid

import django.db.models.deletion
from django.db import migrations, models


def populate_order_download_tokens(apps, schema_editor):
    Order = apps.get_model("shop", "Order")
    for order in Order.objects.filter(download_token__isnull=True):
        order.download_token = uuid.uuid4()
        order.save(update_fields=["download_token"])


class Migration(migrations.Migration):

    dependencies = [
        ("shop", "0003_productimage"),
    ]

    operations = [
        migrations.AddField(
            model_name="product",
            name="product_type",
            field=models.CharField(
                choices=[
                    ("physical", "Physical"),
                    ("digital_single", "Digital single"),
                    ("digital_album", "Digital album"),
                ],
                default="physical",
                max_length=20,
            ),
        ),
        migrations.AddField(
            model_name="order",
            name="download_token",
            field=models.UUIDField(editable=False, null=True),
        ),
        migrations.CreateModel(
            name="DigitalTrack",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("title", models.CharField(max_length=255)),
                ("track_number", models.PositiveIntegerField(default=1)),
                ("file", models.FileField(upload_to="products/digital_tracks/")),
                ("artwork", models.ImageField(blank=True, null=True, upload_to="products/digital_artwork/")),
                ("duration_seconds", models.PositiveIntegerField(blank=True, null=True)),
                ("notes", models.TextField(blank=True)),
                (
                    "product",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="digital_tracks",
                        to="shop.product",
                    ),
                ),
            ],
            options={
                "ordering": ["track_number", "id"],
                "constraints": [
                    models.UniqueConstraint(
                        fields=("product", "track_number"),
                        name="unique_digital_track_number_per_product",
                    )
                ],
            },
        ),
        migrations.RunPython(populate_order_download_tokens, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="order",
            name="download_token",
            field=models.UUIDField(default=uuid.uuid4, editable=False, unique=True),
        ),
    ]
