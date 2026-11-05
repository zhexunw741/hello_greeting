from django.db import migrations, models


class Migration(migrations.Migration):
    """P4 第 3 步：补号完成后改为非空唯一。"""

    dependencies = [("pet", "0011_fill_pet_code")]

    operations = [
        migrations.AlterField(
            model_name="pet",
            name="pet_code",
            field=models.CharField("Pet-ID", max_length=16, unique=True, editable=False),
        ),
    ]
