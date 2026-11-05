from decimal import Decimal

from django.db import migrations, models


def grade_display_demo(apps, schema_editor):
    """展示 CSV 没有成色列；仅为其演示资料按展示价格给出示意成色，其他记录保持待评估。"""
    Pet = apps.get_model("pet", "Pet")
    demo = Pet.objects.filter(is_demo=True, grade="",
                              import_key__startswith="hello_greeting_display20:")
    demo.filter(listing_type="adoption").update(grade="pet")
    purchase = demo.filter(listing_type="purchase", price__isnull=False)
    purchase.filter(price__lt=Decimal("2000")).update(grade="pet")
    purchase.filter(price__gte=Decimal("2000"), price__lt=Decimal("3000")).update(grade="pedigree")
    purchase.filter(price__gte=Decimal("3000")).update(grade="show")


class Migration(migrations.Migration):

    dependencies = [
        ("pet", "0006_alter_pet_video"),
    ]

    operations = [
        migrations.AddField(
            model_name="pet",
            name="grade",
            field=models.CharField(blank=True, choices=[("show", "赛级"), ("pedigree", "血统级"), ("pet", "宠物级")], db_index=True, default="", help_text="赛级 > 血统级 > 宠物级；留空表示待评估。", max_length=10, verbose_name="成色（品相）"),
        ),
        migrations.RunPython(grade_display_demo, migrations.RunPython.noop),
    ]
