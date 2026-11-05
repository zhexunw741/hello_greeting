"""P4 H01/H03：Pet-ID 迁移在可丢弃的测试库上前进、回退、再前进。

回退后再前进会生成新的 Pet-ID：这只在可丢弃库里验证结构可逆，
正式库已分配的 Pet-ID 不靠反向迁移重建（方案 11.5）。
"""
import re

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase

BEFORE = [("pet", "0009_application_lifecycle")]
AFTER = [("pet", "0012_pet_code_required")]
CODE = re.compile(r"HG-[0-9A-HJKMNP-TV-Z]{10}\Z")


def migrate(targets):
    executor = MigrationExecutor(connection)
    executor.loader.build_graph()
    executor.migrate(targets)
    return MigrationExecutor(connection).loader.project_state(targets).apps


def pet_columns():
    with connection.cursor() as cursor:
        return {col.name for col in connection.introspection.get_table_description(cursor, "pet_pet")}


class PetCodeMigrationTests(TransactionTestCase):
    def tearDown(self):
        executor = MigrationExecutor(connection)
        migrate(executor.loader.graph.leaf_nodes())

    def test_h01_h03_codes_fill_stay_unique_and_reverse_cleanly(self):
        apps = migrate(BEFORE)
        Pet, User = apps.get_model("pet", "Pet"), apps.get_model("pet", "Userinfo")
        Application = apps.get_model("pet", "AdoptionApplication")
        for index in range(20):
            Pet.objects.create(name=f"迁移宠物{index}", pet_type="cat" if index % 2 else "dog",
                               import_key=f"hello_greeting_display20:{index + 1}")
        user = User.objects.create(username="migration-user")
        first = Pet.objects.order_by("pk").first()
        Application.objects.create(user=user, pet=first, reason="迁移关联检查")
        before = list(Pet.objects.order_by("pk").values_list("pk", "import_key", "name"))

        apps = migrate(AFTER)
        Pet = apps.get_model("pet", "Pet")
        rows = list(Pet.objects.order_by("pk").values_list("pk", "import_key", "name", "pet_code"))
        self.assertEqual([row[:3] for row in rows], before)
        codes = [row[3] for row in rows]
        self.assertEqual(len(set(codes)), 20)
        self.assertTrue(all(CODE.match(code) for code in codes), codes)
        self.assertEqual(apps.get_model("pet", "AdoptionApplication").objects.get().pet_id, first.pk)
        field = Pet._meta.get_field("pet_code")
        self.assertTrue(field.unique)
        self.assertFalse(field.null)

        migrate(BEFORE)
        self.assertNotIn("pet_code", pet_columns())
        apps = migrate(AFTER)
        again = list(apps.get_model("pet", "Pet").objects.order_by("pk").values_list("pet_code", flat=True))
        self.assertEqual(len(set(again)), 20)
        self.assertTrue(all(CODE.match(code) for code in again))
