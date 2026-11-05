"""P4 基础健康档案与内部 Pet-ID：H01–H16 及方案第 11 节补充用例。

附件写入临时 PRIVATE_MEDIA_ROOT；所有资料只进测试库。
"""
import re
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from .forms import PetManageForm
from .models import Pet

CODE = re.compile(r"HG-[0-9A-HJKMNP-TV-Z]{10}\Z")


class PetCodeTests(TestCase):
    def test_h02_new_pet_gets_stable_code(self):
        pet = Pet.objects.create(name="新宠物", pet_type="cat")
        self.assertRegex(pet.pet_code, CODE)
        code = pet.pet_code
        pet.name = "改名后"
        pet.save()
        pet.refresh_from_db()
        self.assertEqual(pet.pet_code, code)

    def test_h02_code_has_no_personal_or_sequence_information(self):
        pets = [Pet.objects.create(name="13800000000", pet_type="dog") for _ in range(5)]
        for pet in pets:
            self.assertNotIn("13800000000", pet.pet_code)
        self.assertEqual(len({pet.pet_code for pet in pets}), 5)
        # 由 secrets 随机生成，与主键无关：同一主键序列上调换随机源会得到不同编码。
        with patch("pet.models.secrets.choice", return_value="7"):
            self.assertEqual(Pet.objects.create(name="随机源", pet_type="cat").pet_code, "HG-7777777777")

    def test_h02_collision_retries_in_a_savepoint(self):
        taken = Pet.objects.create(name="已占用", pet_type="cat").pet_code
        with patch("pet.models.generate_pet_code", side_effect=[taken, "HG-ABCDEFGHJK"]):
            pet = Pet.objects.create(name="碰撞后", pet_type="dog")
        self.assertEqual(pet.pet_code, "HG-ABCDEFGHJK")
        self.assertEqual(Pet.objects.filter(pet_code=taken).count(), 1)

    def test_h02_forms_admin_and_import_cannot_change_code(self):
        pet = Pet.objects.create(name="表单宠物", pet_type="cat")
        code = pet.pet_code
        self.assertNotIn("pet_code", PetManageForm.base_fields)
        from .admin import PetAdmin
        self.assertIn("pet_code", PetAdmin.readonly_fields)
        staff = get_user_model().objects.create_user("p4-staff", password="pw", is_staff=True)
        self.client.force_login(staff)
        self.client.post(reverse("pet:console_pet_edit", args=[pet.pk]), {
            "name": "表单改名", "pet_type": "cat", "gender": "unknown", "age": 1,
            "listing_type": "adoption", "pet_code": "HG-0000000000"})
        pet.refresh_from_db()
        self.assertEqual(pet.pet_code, code)

    def test_h02_update_path_keeps_code(self):
        pet = Pet.objects.create(name="更新宠物", pet_type="dog")
        code = pet.pet_code
        Pet.objects.filter(pk=pet.pk).update(name="批量改名")
        fresh = Pet.objects.get(pk=pet.pk)
        fresh.breed = "柯基"
        fresh.save()
        self.assertEqual(Pet.objects.get(pk=pet.pk).pet_code, code)


class PetCodeImportTests(TestCase):
    def run_import(self, records):
        import json
        import tempfile
        from io import StringIO
        from pathlib import Path
        from django.core.management import call_command
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        data_file = Path(folder.name) / "pets.json"
        data_file.write_text(json.dumps(records, ensure_ascii=False), encoding="utf-8")
        output = StringIO()
        call_command("import_pets", file=str(data_file), images_dir=folder.name, stdout=output, stderr=StringIO())
        return output.getvalue()

    def test_h02_import_creates_code_and_update_cannot_change_it(self):
        record = {"import_key": "test:p4-code", "name": "导入宠物", "pet_type": "cat"}
        self.run_import([record])
        pet = Pet.objects.get(import_key="test:p4-code")
        self.assertRegex(pet.pet_code, CODE)
        code = pet.pet_code
        self.run_import([{**record, "name": "导入改名"}])
        pet.refresh_from_db()
        self.assertEqual((pet.name, pet.pet_code), ("导入改名", code))
        from django.core.management.base import CommandError
        with self.assertRaises(CommandError):  # 含 pet_code 的整批在预检阶段被拒绝
            self.run_import([{**record, "pet_code": "HG-0000000000"}])
        pet.refresh_from_db()
        self.assertEqual(pet.pet_code, code)
