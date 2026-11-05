from django.db import migrations, models


class Migration(migrations.Migration):
    """P4 第 1 步：先加可空列，已有宠物在 0011 逐行补号。"""

    dependencies = [("pet", "0009_application_lifecycle")]

    operations = [
        migrations.AddField(
            model_name="pet",
            name="pet_code",
            field=models.CharField("Pet-ID", max_length=16, null=True, editable=False),
        ),
    ]
