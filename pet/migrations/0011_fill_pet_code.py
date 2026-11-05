import secrets

from django.db import migrations

# 生成规则在迁移内冻结，不导入可能变化的 pet.models.generate_pet_code。
ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"


def _code():
    return "HG-" + "".join(secrets.choice(ALPHABET) for _ in range(10))


def fill_pet_codes(apps, schema_editor):
    Pet = apps.get_model("pet", "Pet")
    used = set(Pet.objects.exclude(pet_code=None).values_list("pet_code", flat=True))
    for pet in Pet.objects.filter(pet_code=None).order_by("pk").only("pk"):
        code = _code()
        while code in used:
            code = _code()
        used.add(code)
        # 只写 pet_code 一列，其他字段（含 create_time）保持原值。
        Pet.objects.filter(pk=pet.pk).update(pet_code=code)


def clear_pet_codes(apps, schema_editor):
    # 只用于可丢弃的隔离库；正式库已分配的 Pet-ID 不靠反向迁移重建（方案 11.5）。
    apps.get_model("pet", "Pet").objects.update(pet_code=None)


class Migration(migrations.Migration):
    dependencies = [("pet", "0010_pet_pet_code")]

    operations = [migrations.RunPython(fill_pet_codes, clear_pet_codes)]
