from django.contrib import admin
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.paginator import Page
from django.db import IntegrityError, transaction
from django.db.models.deletion import ProtectedError
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone
from urllib.parse import parse_qs
from .forms import FeedbackForm
from .matching import calculate_match
from .models import Pet, AdoptionApplication, Feedback
from .services import approve_application, reject_application


def reviewer():
    """旧用例共用的审核管理员；状态变更必须记录操作人。"""
    return get_user_model().objects.get_or_create(username="test-reviewer", defaults={"is_staff": True})[0]


class PetPaginationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.pet_ids = [Pet.objects.create(
            name=f"分页宠物 {index + 1}", pet_type="cat", gender="female",
            listing_type="adoption").pk for index in range(41)]
        cls.adopted = Pet.objects.create(
            name="已领养宠物", pet_type="cat", gender="female", status="adopted")
        Pet.objects.all().update(create_time=timezone.now())

    def test_both_pages_split_available_pets_without_duplicates_or_omissions(self):
        for view_name in ("home", "pet_list"):
            with self.subTest(view=view_name):
                seen_ids = []
                for number, expected_size in ((1, 20), (2, 20), (3, 1)):
                    response = self.client.get(reverse("pet:" + view_name), {"page": number})
                    self.assertEqual(response.status_code, 200)
                    page = response.context["pets"]
                    self.assertIsInstance(page, Page)
                    self.assertIs(response.context["page_obj"], page)
                    self.assertIs(response.context["paginator"], page.paginator)
                    self.assertEqual(page.number, number)
                    self.assertEqual(len(page), expected_size)
                    self.assertEqual(page.paginator.count, 41)
                    self.assertEqual(page.paginator.num_pages, 3)
                    self.assertEqual(response.context["page_range"], [1, 2, 3])
                    self.assertEqual(response.context["pagination_query"], "")
                    seen_ids.extend(pet.pk for pet in page)
                self.assertEqual(seen_ids, list(reversed(self.pet_ids)))
                self.assertEqual(len(set(seen_ids)), 41)
                self.assertNotIn(self.adopted.pk, seen_ids)

    def test_newer_creation_time_takes_priority_over_primary_key(self):
        from datetime import timedelta
        Pet.objects.filter(pk=self.pet_ids[0]).update(create_time=timezone.now() + timedelta(days=1))
        for view_name in ("home", "pet_list"):
            with self.subTest(view=view_name):
                response = self.client.get(reverse("pet:" + view_name))
                self.assertEqual(len(response.context["pets"]), 20)
                self.assertEqual(response.context["pets"][0].pk, self.pet_ids[0])

    def test_invalid_page_values_fall_back_to_a_valid_page(self):
        for view_name in ("home", "pet_list"):
            for value, expected_number, expected_size in (
                (None, 1, 20), ("", 1, 20), ("invalid", 1, 20), ("1.5", 1, 20),
                ("0", 3, 1), ("-1", 3, 1), ("999", 3, 1),
            ):
                with self.subTest(view=view_name, page=value):
                    query = {} if value is None else {"page": value}
                    response = self.client.get(reverse("pet:" + view_name), query)
                    self.assertEqual(response.status_code, 200)
                    page = response.context["pets"]
                    self.assertIsInstance(page, Page)
                    self.assertEqual(page.number, expected_number)
                    self.assertEqual(len(page), expected_size)

    def test_empty_results_have_an_empty_first_page(self):
        Pet.objects.all().update(status="adopted")
        for view_name in ("home", "pet_list"):
            with self.subTest(view=view_name):
                response = self.client.get(reverse("pet:" + view_name), {"page": 99})
                self.assertEqual(response.status_code, 200)
                page = response.context["pets"]
                self.assertIsInstance(page, Page)
                self.assertEqual(list(page), [])
                self.assertEqual(page.number, 1)
                self.assertEqual(page.paginator.count, 0)
                self.assertEqual(page.paginator.num_pages, 1)
                self.assertEqual(response.context["page_range"], [1])

    def test_filters_apply_before_pagination_and_survive_page_changes(self):
        for values in (
            {"pet_type": "dog", "gender": "female", "listing_type": "adoption"},
            {"pet_type": "cat", "gender": "male", "listing_type": "adoption"},
            {"pet_type": "cat", "gender": "female", "listing_type": "purchase"},
        ):
            Pet.objects.create(name="不符合筛选条件", **values)
        query = {"pet_type": "cat", "gender": "female", "listing_type": "adoption"}
        seen_ids = []
        for number, expected_size in ((1, 20), (2, 20), (3, 1)):
            response = self.client.get(reverse("pet:pet_list"), {**query, "page": number})
            page = response.context["pets"]
            self.assertEqual(len(page), expected_size)
            self.assertEqual(page.paginator.count, 41)
            self.assertEqual(parse_qs(response.context["pagination_query"]), {
                key: [value] for key, value in query.items()})
            for key, value in query.items():
                self.assertEqual(response.context[key], value)
            seen_ids.extend(pet.pk for pet in page)
        self.assertEqual(seen_ids, list(reversed(self.pet_ids)))

    def test_pagination_query_preserves_encoded_and_repeated_parameters_without_page(self):
        for view_name in ("home", "pet_list"):
            with self.subTest(view=view_name):
                response = self.client.get(reverse("pet:" + view_name), {
                    "page": ["1", "2"], "pet_type": "cat", "tag": ["one", "two"],
                    "search": "领养 & 陪伴", "gender": "",
                })
                self.assertIn("pagination_query", response.context)
                query = response.context["pagination_query"]
                self.assertFalse(query.startswith("&"))
                self.assertEqual(parse_qs(query, keep_blank_values=True), {
                    "pet_type": ["cat"], "tag": ["one", "two"],
                    "search": ["领养 & 陪伴"], "gender": [""],
                })

    def test_many_pages_use_a_compact_page_range(self):
        Pet.objects.bulk_create([
            Pet(name=f"更多宠物 {index + 1}", pet_type="dog") for index in range(180)
        ])
        for view_name in ("home", "pet_list"):
            with self.subTest(view=view_name):
                response = self.client.get(reverse("pet:" + view_name), {"page": 7})
                self.assertIn("page_range", response.context)
                self.assertEqual(response.context["page_range"], [1, "…", 6, 7, 8, "…", 12])


class AdoptionFlowTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user("reader", password="test-password")
        cls.other = get_user_model().objects.create_user("other", password="test-password")
        cls.pet = Pet.objects.create(name="安静的小猫", pet_type="cat", gender="female",
            personality="安静", vaccinated=True, sterilized=True)

    def setUp(self):
        self.client.force_login(self.user)

    def apply_url(self):
        return reverse("pet:adoption_apply", args=[self.pet.pk])

    def test_all_pages_render(self):
        for name in ("home", "register", "login", "pet_list", "match", "my_applications", "feedback"):
            with self.subTest(page=name):
                self.assertEqual(self.client.get(reverse("pet:" + name)).status_code, 200)
        self.assertEqual(self.client.get(reverse("pet:pet_detail", args=[self.pet.pk])).status_code, 200)
        self.assertEqual(self.client.get(self.apply_url()).status_code, 200)

    def test_missing_pet_returns_404(self):
        self.assertEqual(self.client.get(reverse("pet:pet_detail", args=[99999])).status_code, 404)

    def test_type_and_gender_filters(self):
        url = reverse("pet:pet_list")
        self.assertContains(self.client.get(url), self.pet.name)
        self.assertContains(self.client.get(url), "暂无照片")
        for query in ({"pet_type": "dog"}, {"gender": "male"}):
            self.assertNotContains(self.client.get(url, query), self.pet.name)
        self.assertContains(self.client.get(url, {"pet_type": "cat", "gender": "female"}), self.pet.name)

    def test_apply_validation_and_identity(self):
        self.assertEqual(self.client.post(self.apply_url(), {}).status_code, 200)
        self.assertEqual(AdoptionApplication.objects.count(), 0)
        result = self.client.post(self.apply_url(), {
            "reason": "有时间照顾", "user": self.other.pk, "status": "approved"})
        self.assertRedirects(result, reverse("pet:my_applications"))
        item = AdoptionApplication.objects.get()
        self.assertEqual((item.user_id, item.status), (self.user.pk, "pending"))

    def test_duplicate_application_and_db_constraint(self):
        for _ in range(2):
            self.client.post(self.apply_url(), {"reason": "长期照顾"})
        self.assertEqual(AdoptionApplication.objects.count(), 1)
        with self.assertRaises(IntegrityError), transaction.atomic():
            AdoptionApplication.objects.create(user=self.user, pet=self.pet, reason="重复")

    def test_my_applications_are_private(self):
        AdoptionApplication.objects.create(user=self.other, pet=self.pet, reason="私密理由")
        self.assertNotContains(self.client.get(reverse("pet:my_applications")), self.pet.name)

    def test_approval_and_competing_application(self):
        first = AdoptionApplication.objects.create(user=self.user, pet=self.pet, reason="一")
        second = AdoptionApplication.objects.create(user=self.other, pet=self.pet, reason="二")
        approve_application(first.pk, reviewer())
        first.refresh_from_db(); second.refresh_from_db(); self.pet.refresh_from_db()
        self.assertEqual((first.status, second.status, self.pet.status), ("approved", "rejected", "reserved"))
        with self.assertRaises(ValidationError):
            approve_application(second.pk, reviewer())
        with self.assertRaises(ValidationError):
            reject_application(first.pk, reviewer(), note="已通过后拒绝")
        first.refresh_from_db()
        self.assertEqual(first.status, "approved")
        count = AdoptionApplication.objects.count()
        self.client.post(self.apply_url(), {"reason": "已领养后申请"})
        self.assertEqual(AdoptionApplication.objects.count(), count)

    def test_rejection_and_protected_records(self):
        item = AdoptionApplication.objects.create(user=self.user, pet=self.pet, reason="一")
        reject_application(item.pk, reviewer(), note="不合适")
        item.refresh_from_db(); self.pet.refresh_from_db()
        self.assertEqual((item.status, self.pet.status), ("rejected", "available"))
        for obj in (self.user, self.pet):
            with self.subTest(model=obj._meta.label), self.assertRaises(ProtectedError):
                obj.delete()

    def test_feedback_valid_range_and_server_user(self):
        for score in (1, 10):
            result = self.client.post(reverse("pet:feedback"), {
                "score": score, "content": "体验不错", "user": self.other.pk})
            self.assertEqual(result.status_code, 201)
            self.assertEqual(result.json()["code"], 0)
        self.assertEqual(set(Feedback.objects.values_list("user_id", flat=True)), {self.user.pk})

    def test_feedback_invalid_input_and_database_constraint(self):
        for score in (0, 11, "bad", ""):
            with self.subTest(score=score):
                result = self.client.post(reverse("pet:feedback"), {"score": score, "content": "测试"})
                self.assertEqual(result.status_code, 400)
                self.assertIn("errors", result.json())
        self.assertFalse(FeedbackForm({"score": 8, "content": "  "}).is_valid())
        self.assertEqual(Feedback.objects.count(), 0)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Feedback.objects.create(user=self.user, score=11, content="越界")

    def test_csrf_rejects_and_accepts(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.user)
        url = reverse("pet:feedback")
        self.assertEqual(client.post(url, {"score": 8, "content": "缺少 token"}).status_code, 403)
        client.get(url)
        result = client.post(url, {"score": 8, "content": "有效 token",
            "csrfmiddlewaretoken": client.cookies["csrftoken"].value})
        self.assertEqual(result.status_code, 201)

    def test_anonymous_requests_and_post_only_logout(self):
        client = Client()
        for url in (self.apply_url(), reverse("pet:my_applications"), reverse("pet:feedback")):
            self.assertEqual(client.get(url).status_code, 302)
        self.assertEqual(client.post(reverse("pet:feedback"), {"score": 8, "content": "测试"}).status_code, 401)
        self.assertEqual(self.client.get(reverse("pet:logout")).status_code, 405)
        self.assertEqual(self.client.post(reverse("pet:logout")).status_code, 302)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_matching_scores_reasons_and_invalid_query(self):
        full = calculate_match(self.pet, "cat", "安静")
        self.assertEqual(full["score"], 100)
        self.assertEqual(len(full["reasons"]), 5)
        self.assertEqual(calculate_match(self.pet, None, None)["score"], 50)
        self.assertContains(self.client.get(reverse("pet:match"), {
            "pet_type": "cat", "personality": "安静"}), "规则适配分 100/100")
        self.assertNotContains(self.client.get(reverse("pet:match"), {"pet_type": "invalid"}), self.pet.name)

    def test_registration_hashes_and_login_redirect(self):
        self.client.logout()
        data = {"username": "newreader", "phone": "123", "password1": "Book-reader-9157!",
            "password2": "Book-reader-9157!"}
        self.assertRedirects(self.client.post(reverse("pet:register"), data), reverse("pet:home"))
        user = get_user_model().objects.get(username="newreader")
        self.assertTrue(user.check_password(data["password1"]))
        self.assertNotEqual(user.password, data["password1"])
        self.client.logout()
        result = self.client.post(reverse("pet:login"), {
            "username": "newreader", "password": data["password1"], "next": "/my/applications/"})
        self.assertRedirects(result, "/my/applications/")

    def test_admin_registration_and_permissions(self):
        for model in (get_user_model(), Pet, AdoptionApplication, Feedback):
            self.assertIn(model, admin.site._registry)
        self.assertEqual(self.client.get("/admin/").status_code, 302)
        staff = get_user_model().objects.create_superuser("manager", "m@example.com", "test-password")
        self.client.force_login(staff)
        request = self.client.get("/admin/").wsgi_request
        manager = admin.site._registry[AdoptionApplication]
        self.assertFalse(manager.has_add_permission(request))
        self.assertFalse(manager.has_delete_permission(request))
        self.assertIn("status", manager.readonly_fields)

    def test_feedback_script_loaded_after_jquery(self):
        response = self.client.get(reverse("pet:feedback"))
        html = response.content.decode()
        self.assertLess(html.index("jquery-3.7.1.min.js"), html.index("js/feedback.js"))
        self.assertEqual(html.count("js/feedback.js"), 1)
        from django.contrib.staticfiles import finders
        for name in ("js/feedback.js", "js/site.js", "vendor/jquery-3.7.1.min.js", "css/site.css"):
            self.assertIsNotNone(finders.find(name))

    def test_match_form_keeps_selection_and_links_to_detail(self):
        response = self.client.get(reverse("pet:match"), {"pet_type": "cat", "personality": "安静"})
        self.assertContains(response, '<option value="安静" selected>')
        self.assertContains(response, reverse("pet:pet_detail", args=[self.pet.pk]))
        invalid = self.client.get(reverse("pet:match"), {"pet_type": "bird"})
        self.assertTrue(invalid.context["form"].errors)
        self.assertEqual(invalid.context["results"], [])

    def test_detail_photo_personality_and_application_state(self):
        self.pet.image = "pets/sample.png"
        self.pet.save(update_fields=["image"])
        url = reverse("pet:pet_detail", args=[self.pet.pk])
        response = self.client.get(url)
        self.assertNotContains(response, "/media/pets/sample.png")
        self.assertContains(response, "暂无照片")
        self.assertContains(response, "性格：安静")
        self.client.post(self.apply_url(), {"reason": "照顾它"})
        self.assertContains(self.client.get(url), "你的申请状态：待审核")
        self.assertRedirects(self.client.get(self.apply_url()), reverse("pet:my_applications"))

    def test_unavailable_pet_does_not_show_apply_form(self):
        self.pet.status = "adopted"
        self.pet.save(update_fields=["status"])
        self.assertContains(self.client.get(self.apply_url()), "该宠物已不可申请")
        self.assertNotContains(self.client.get(self.apply_url()), 'name="reason"')
        self.client.post(self.apply_url(), {"reason": "申请"})
        self.assertFalse(AdoptionApplication.objects.exists())

    def test_feedback_login_returns_to_feedback(self):
        self.client.logout()
        self.assertRedirects(self.client.get(reverse("pet:feedback")), "/login/?next=/feedback/")

    def test_demo_data_command_is_repeatable(self):
        from django.core.management import call_command
        from io import StringIO
        call_command("seed_demo_pets", stdout=StringIO())
        self.assertEqual(Pet.objects.filter(name__startswith="示例·").count(), 5)
        demo = Pet.objects.filter(name__startswith="示例·").first()
        demo.status = "adopted"
        demo.save(update_fields=["status"])
        call_command("seed_demo_pets", stdout=StringIO())
        self.assertEqual(Pet.objects.filter(name__startswith="示例·").count(), 5)
        demo.refresh_from_db()
        self.assertEqual(demo.status, "adopted")

    def test_admin_image_upload_and_image_validation(self):
        import io
        import tempfile
        from pathlib import Path
        from PIL import Image
        from django.core.files.uploadedfile import SimpleUploadedFile
        from django.test import override_settings
        staff = get_user_model().objects.create_superuser("uploader", "u@example.com", "password")
        self.client.force_login(staff)
        payload = {"name": "带图片的小狗", "pet_type": "dog", "age": 1, "gender": "male", "listing_type": "adoption"}
        with tempfile.TemporaryDirectory() as folder, override_settings(MEDIA_ROOT=folder):
            bad = self.client.post("/admin/pet/pet/add/", {**payload,
                "image": SimpleUploadedFile("bad.png", b"not an image", content_type="image/png")})
            self.assertEqual(bad.status_code, 200)
            self.assertFalse(Pet.objects.filter(name=payload["name"]).exists())
            data = io.BytesIO()
            Image.new("RGB", (2, 2), "white").save(data, format="PNG")
            good = self.client.post("/admin/pet/pet/add/", {**payload,
                "image": SimpleUploadedFile("pet.png", data.getvalue(), content_type="image/png")})
            self.assertEqual(good.status_code, 302)
            pet = Pet.objects.get(name=payload["name"])
            self.assertTrue(Path(pet.image.path).exists())
            self.assertContains(self.client.get(reverse("pet:pet_detail", args=[pet.pk])), pet.display_detail_url)
            self.assertIn("/_sizes/", pet.display_detail_url)  # 详情页用去 EXIF 的副本，不直接给原图


from django.test import SimpleTestCase, TransactionTestCase, skipUnlessDBFeature


class EnvironmentTests(SimpleTestCase):
    def test_environment_preserves_process_values_and_literal_passwords(self):
        from pathlib import Path
        import tempfile
        from hello_greeting.environment import load_local_environment
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / ".env"
            path.write_text('# comment\nDB_USER=local\nDB_PASSWORD="literal$#=value"\nEMPTY=\n', encoding="utf8")
            env = {"DB_USER": "provided-by-server"}
            load_local_environment(path, env)
            self.assertEqual(env, {"DB_USER": "provided-by-server", "DB_PASSWORD": "literal$#=value", "EMPTY": ""})

    def test_malformed_environment_reports_line_without_secret(self):
        from pathlib import Path
        import tempfile
        from hello_greeting.environment import load_local_environment
        from django.core.exceptions import ImproperlyConfigured
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / ".env"
            path.write_text('DB_PASSWORD="sensitive-value\n', encoding="utf8")
            with self.assertRaises(ImproperlyConfigured) as caught:
                load_local_environment(path, {})
            self.assertIn("第 1 行", str(caught.exception))
            self.assertNotIn("sensitive-value", str(caught.exception))


class MySQLConcurrencyTests(TransactionTestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("parallel-user", password="test-password")
        self.other = get_user_model().objects.create_user("parallel-other", password="test-password")
        self.pet = Pet.objects.create(name="并发测试宠物", pet_type="cat")

    @skipUnlessDBFeature("has_select_for_update")
    def test_parallel_application_creates_one_record(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        from django.db import connections, close_old_connections
        clients = [Client(), Client()]
        for client in clients:
            client.force_login(self.user)
        barrier = Barrier(2)
        url = reverse("pet:adoption_apply", args=[self.pet.pk])

        def post(client):
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                return client.post(url, {"reason": "并发申请"}).status_code
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(list(pool.map(post, clients)), [302, 302])
        self.assertEqual(AdoptionApplication.objects.count(), 1)

    @skipUnlessDBFeature("has_select_for_update")
    def test_parallel_approval_has_only_one_winner(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        from django.db import connections, close_old_connections
        apps = [AdoptionApplication.objects.create(user=user, pet=self.pet, reason="并发审核")
                for user in (self.user, self.other)]
        barrier = Barrier(2)
        operator = reviewer()

        def approve(pk):
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                try:
                    approve_application(pk, operator)
                    return True
                except ValidationError:
                    return False
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(approve, [item.pk for item in apps])), [False, True])
        self.assertEqual(AdoptionApplication.objects.filter(status="approved").count(), 1)
        self.assertEqual(AdoptionApplication.objects.filter(status="rejected").count(), 1)
        self.pet.refresh_from_db()
        self.assertEqual(self.pet.status, "reserved")


class PetImportTests(TestCase):
    def setUp(self):
        import tempfile
        from pathlib import Path
        from PIL import Image
        from django.test import override_settings
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)
        self.images = self.root / 'source'
        self.images.mkdir()
        self.media = self.root / 'media'
        self.settings_override = override_settings(MEDIA_ROOT=self.media)
        self.settings_override.enable()
        self.addCleanup(self.settings_override.disable)
        Image.new('RGB', (12, 8), 'white').save(self.images / 'cat.png')
        self.data_file = self.root / 'pets.json'
        self.record = {'import_key': 'test:cat001', 'name': '导入演示小猫', 'pet_type': 'cat',
                       'breed': '演示品种', 'gender': 'female', 'age': 0,
                       'personality': '演示性格', 'image_file': 'cat.png'}

    def run_import(self, records, dry_run=False):
        import json
        from io import StringIO
        from django.core.management import call_command
        self.data_file.write_text(json.dumps(records, ensure_ascii=False), encoding='utf-8')
        output, errors = StringIO(), StringIO()
        call_command('import_pets', file=str(self.data_file), images_dir=str(self.images),
                     dry_run=dry_run, stdout=output, stderr=errors)
        return output.getvalue()

    def files(self):
        # 只数原图；列表/详情的缩小副本在 pets/_sizes/（P5 照片尺寸，见 test_p5_photos）。
        return sorted(path.relative_to(self.media).as_posix() for path in self.media.rglob('*')
                      if path.is_file() and '_sizes' not in path.parts)

    def test_first_repeat_and_update_preserve_file_and_business_state(self):
        output = self.run_import([self.record, {'import_key': 'test:dog001',
                                'name': self.record['name'], 'pet_type': 'dog'}])
        self.assertIn('新增 2 / 更新 0 / 跳过 0 / 失败 0', output)
        pet = Pet.objects.get(import_key=self.record['import_key'])
        self.assertEqual((pet.breed, pet.gender, pet.age, pet.status), ('演示品种', 'female', 0, 'available'))
        photo = pet.image.name
        self.assertTrue(pet.image.storage.exists(photo))
        output = self.run_import([self.record])
        self.assertIn('新增 0 / 更新 0 / 跳过 1 / 失败 0', output)
        self.assertEqual(self.files(), [photo])
        user = get_user_model().objects.create_user('import-owner')
        application = AdoptionApplication.objects.create(user=user, pet=pet, reason='保留关联')
        approve_application(application.pk, reviewer())
        output = self.run_import([{'import_key': self.record['import_key'], 'personality': '更新后的性格'}])
        self.assertIn('新增 0 / 更新 1 / 跳过 0 / 失败 0', output)
        pet.refresh_from_db(); application.refresh_from_db()
        self.assertEqual((pet.status, pet.image.name, pet.personality), ('reserved', photo, '更新后的性格'))
        self.assertEqual(application.status, 'approved')
        self.assertEqual(Pet.objects.count(), 2)
        self.assertEqual(self.files(), [photo])

    def test_dry_run_writes_nothing(self):
        output = self.run_import([self.record], dry_run=True)
        self.assertIn('预检计划', output)
        self.assertIn('新增 1', output)
        self.assertEqual(Pet.objects.count(), 0)
        self.assertFalse(self.media.exists())

    def test_validation_failure_leaves_entire_batch_unwritten(self):
        from django.core.management.base import CommandError
        invalid = [
            {'import_key': ''}, {'import_key': 'plainkey'},
            {'import_key': 'test:bad', 'age': -1}, {'import_key': 'test:bad', 'age': True},
            {'import_key': 'test:bad', 'age': 1.5}, {'import_key': 'test:bad', 'age': '2'},
            {'import_key': 'test:bad', 'gender': 'other'}, {'import_key': 'test:bad', 'pet_type': 'bird'},
            {'import_key': 'test:bad', 'status': 'adopted'}, {'import_key': 'test:bad', 'name': ' '},
            {'import_key': 'test:bad', 'name': 'a' * 33}, {'import_key': 'test:bad', 'vaccinated': 'false'},
        ]
        for changes in invalid:
            with self.subTest(changes=changes), self.assertRaises(CommandError):
                self.run_import([self.record, {**self.record, **changes}])
            self.assertEqual(Pet.objects.count(), 0)
            self.assertEqual(self.files(), [])

    def test_duplicate_key_and_invalid_json(self):
        from django.core.management import call_command
        from django.core.management.base import CommandError
        from io import StringIO
        with self.assertRaises(CommandError):
            self.run_import([self.record, self.record])
        for text in ('{', '{}', '[NaN]'):
            self.data_file.write_text(text, encoding='utf-8')
            with self.assertRaises(CommandError):
                call_command('import_pets', file=str(self.data_file), stdout=StringIO(), stderr=StringIO())
        self.assertFalse(Pet.objects.exists())
        self.assertEqual(self.files(), [])

    def test_missing_corrupt_and_outside_images_rejected(self):
        from django.core.management.base import CommandError
        (self.images / 'broken.png').write_bytes(b'not an image')
        (self.root / 'outside.png').write_bytes((self.images / 'cat.png').read_bytes())
        for filename in ('missing.png', 'broken.png', '../outside.png', str(self.root / 'outside.png')):
            with self.subTest(filename=filename), self.assertRaises(CommandError):
                self.run_import([{**self.record, 'image_file': filename}])
            self.assertFalse(Pet.objects.exists())
            self.assertEqual(self.files(), [])

    def test_failed_file_save_cleans_new_file_and_rolls_back(self):
        from unittest.mock import patch
        from django.core.management.base import CommandError
        storage = Pet._meta.get_field('image').storage
        original_save = storage.save

        def failed_save(name, content, **kwargs):
            original_save(name, content, **kwargs)
            raise OSError('模拟保存途中失败')

        with patch.object(storage, 'save', side_effect=failed_save), self.assertRaises(CommandError):
            self.run_import([self.record])
        self.assertFalse(Pet.objects.exists())
        self.assertEqual(self.files(), [])

    def test_database_failure_keeps_old_photo_and_cleans_new_file(self):
        from PIL import Image
        from unittest.mock import patch
        from django.core.management.base import CommandError
        from django.db import DatabaseError
        self.run_import([self.record])
        pet = Pet.objects.get(import_key=self.record['import_key'])
        old_photo = pet.image.name
        Image.new('RGB', (12, 8), 'black').save(self.images / 'cat.png')
        with patch.object(Pet, 'save', side_effect=DatabaseError('模拟数据库失败')), self.assertRaises(CommandError):
            self.run_import([self.record])
        pet.refresh_from_db()
        self.assertEqual(pet.image.name, old_photo)
        self.assertEqual(self.files(), [old_photo])

    def test_missing_stored_image_is_repaired_on_reimport(self):
        self.run_import([self.record])
        pet = Pet.objects.get(import_key=self.record['import_key'])
        pet.image.storage.delete(pet.image.name)
        self.assertEqual(pet.display_image_url, '')
        output = self.run_import([self.record])
        self.assertIn('更新 1', output)
        pet = Pet.objects.get(pk=pet.pk)
        self.assertTrue(pet.display_image_url)
        self.assertEqual(len(self.files()), 1)

    def test_home_cards_filter_state_age_zero_and_missing_photos(self):
        self.run_import([self.record, {'import_key': 'test:no-photo', 'name': '无图演示小狗', 'pet_type': 'dog'}])
        hidden = Pet.objects.create(name='已领养不展示', pet_type='cat', status='adopted')
        Pet.objects.create(name='丢失原图', pet_type='cat', image='pets/not-there.png')
        response = self.client.get(reverse('pet:home'))
        self.assertEqual(len(response.context['pets']), 3)
        self.assertContains(response, self.record['name'])
        self.assertContains(response, '0岁')
        self.assertContains(response, '演示品种')
        self.assertContains(response, '暂无照片')
        self.assertNotContains(response, hidden.name)
        self.assertNotContains(response, '/media/pets/not-there.png')
        pet = Pet.objects.get(import_key=self.record['import_key'])
        self.assertContains(response, pet.display_card_url)
        self.assertIn('/_sizes/', pet.display_card_url)
        self.assertContains(response, reverse('pet:pet_detail', args=[pet.pk]))
        self.assertContains(self.client.get(reverse('pet:pet_list'), {'gender': 'male'}), '暂无符合条件的宠物')
        Pet.objects.filter(status='available').update(status='adopted')
        self.assertContains(self.client.get(reverse('pet:home')), '暂时没有符合条件的宠物')

    def test_non_imported_pets_have_independent_null_keys(self):
        Pet.objects.create(name='原有同名宠物', pet_type='cat')
        Pet.objects.create(name='原有同名宠物', pet_type='cat')
        self.run_import([{**self.record, 'name': '原有同名宠物'}])
        self.assertEqual(Pet.objects.filter(import_key__isnull=True).count(), 2)
        self.assertEqual(Pet.objects.count(), 3)

    def run_csv(self, rows, **options):
        import csv
        from io import StringIO
        from django.core.management import call_command
        source = self.root / 'pets.csv'
        with source.open('w', encoding='utf-8-sig', newline='') as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
        output = StringIO()
        call_command('import_pets', file=str(source), source_prefix='display:test',
                     stdout=output, stderr=StringIO(), **options)
        return output.getvalue()

    def csv_sample(self, **changes):
        return {'id': '1', 'name': '奶糖', 'species': 'dog', 'breed': '金毛寻回犬',
                'age_months': '14', 'sex': '公', 'listing_type': '领养', 'price': '0',
                'region': '深圳', 'personality_tags': '亲人 | 温顺', 'description': '示例简介',
                'is_demo': 'TRUE', 'rating': '4.9', 'reviews': '演示评价一 | 演示评价二',
                'image': '/static/pets/images/cat.png', 'download_filename': 'cat.png',
                'image_source': 'https://www.pexels.com/photo/golden-retriever-28002680/',
                'video': '/static/pets/videos/golden_01.mp4',
                'video_source': 'https://www.pexels.com/search/videos/golden%20retriever/', **changes}

    def test_csv_preserves_months_classification_metadata_and_is_idempotent(self):
        rows = [self.csv_sample(), self.csv_sample(id='2', listing_type='购买', price='1800', age_months='0')]
        self.assertIn('新增 2', self.run_csv(rows, dry_run=True))
        self.assertFalse(Pet.objects.exists())
        self.assertIn('新增 2', self.run_csv(rows))
        pet = Pet.objects.get(import_key='display:test:1')
        self.assertEqual((pet.display_age, pet.gender, pet.personality), ('14个月', 'male', '亲人、温顺'))
        self.assertTrue(pet.is_demo)
        self.assertIsNone(pet.vaccinated)
        self.assertIsNone(pet.sterilized)
        self.assertEqual(pet.source_data, rows[0])
        self.assertFalse(pet.image)
        self.assertIn('跳过 2', self.run_csv(rows))
        rows[0]['description'] = '修改简介'
        self.assertIn('新增 0 / 更新 1 / 跳过 1 / 失败 0', self.run_csv(rows))
        self.assertEqual(Pet.objects.count(), 2)
        response = self.client.get(reverse('pet:pet_list'), {'listing_type': 'purchase', 'gender': 'male'})
        self.assertEqual(len(response.context['pets']), 1)
        self.assertContains(response, '0个月')
        self.assertContains(response, '¥1800')
        self.assertContains(response, '演示资料')
        detail = self.client.get(reverse('pet:pet_detail', args=[pet.pk]))
        self.assertContains(detail, '演示评分与评价')
        self.assertContains(detail, '疫苗：未知')  # P4 D4：旧布尔值三态“是/否/未知”，原文案为“待补充”
        self.assertNotContains(detail, '<video')

    def test_csv_images_use_local_storage_and_repeat_without_new_files(self):
        row = self.csv_sample()
        self.assertIn('新增 1', self.run_csv([row], images_dir=str(self.images)))
        pet = Pet.objects.get(import_key='display:test:1')
        self.assertTrue(pet.image.storage.exists(pet.image.name))
        self.assertIn('跳过 1', self.run_csv([row], images_dir=str(self.images)))
        self.assertEqual(len(self.files()), 1)
        self.assertIn('跳过 1', self.run_csv([row]))
        self.assertEqual(len(self.files()), 1)

    def test_invalid_csv_is_rejected_before_writes(self):
        from django.core.management.base import CommandError
        for changes in ({'age_months': '-1'}, {'age_months': '1.5'}, {'sex': '其他'},
                        {'listing_type': '免费'}, {'price': 'NaN'}, {'price': '-1'},
                        {'is_demo': ''}, {'id': ''}, {'status': 'adopted'},
                        {'image_source': 'javascript:alert(1)'}):
            with self.subTest(changes=changes), self.assertRaises(CommandError):
                self.run_csv([self.csv_sample(**changes)])
        with self.assertRaises(CommandError):
            self.run_csv([self.csv_sample(), self.csv_sample()])
        self.assertFalse(Pet.objects.exists())
        self.assertEqual(self.files(), [])

    def test_demo_and_purchase_cannot_create_or_approve_adoption(self):
        from django.core.exceptions import ValidationError
        user = get_user_model().objects.create_user('csv-visitor')
        self.client.force_login(user)
        for attrs in ({'is_demo': True}, {'listing_type': 'purchase'}):
            pet = Pet.objects.create(name='仅展示', pet_type='cat', **attrs)
            url = reverse('pet:adoption_apply', args=[pet.pk])
            response = self.client.post(url, {'reason': '希望照顾它', 'experience': '有经验'})
            self.assertEqual(response.status_code, 200)
            self.assertNotContains(response, '提交申请')
            self.assertFalse(AdoptionApplication.objects.filter(pet=pet).exists())
            application = AdoptionApplication.objects.create(user=user, pet=pet, reason='旧申请')
            with self.assertRaises(ValidationError):
                approve_application(application.pk, reviewer())
            application.refresh_from_db()
            self.assertEqual(application.status, 'pending')

    def test_json_age_unit_update_is_explicit(self):
        self.run_csv([self.csv_sample()])
        self.run_import([{'import_key': 'display:test:1', 'age': 2}])
        pet = Pet.objects.get(import_key='display:test:1')
        self.assertEqual(pet.display_age, '2岁')
        self.run_import([{'import_key': 'display:test:1', 'age_months': 25}])
        self.assertEqual(Pet.objects.get(pk=pet.pk).display_age, '25个月')


    def test_csv_optional_grade_column(self):
        rows = [self.csv_sample(grade='赛级'), self.csv_sample(id='2', grade='')]
        self.assertIn('新增 2', self.run_csv(rows))
        grades = dict(Pet.objects.values_list('import_key', 'grade'))
        self.assertEqual(grades, {'display:test:1': 'show', 'display:test:2': ''})
        with self.assertRaises(Exception):
            self.run_csv([self.csv_sample(id='3', grade='极品')])
        self.assertFalse(Pet.objects.filter(import_key='display:test:3').exists())

class StageOneRegressionTests(TestCase):
    def setUp(self):
        self.pet = Pet.objects.create(name='复验小猫', pet_type='cat')

    def registration_data(self, **values):
        return {'username': 'new-reader', 'password1': 'Adoption-Review-6274!',
                'password2': 'Adoption-Review-6274!', **values}

    def test_login_registration_links_preserve_application_destination(self):
        from html.parser import HTMLParser
        from urllib.parse import parse_qs, urlsplit

        class Links(HTMLParser):
            def __init__(self):
                super().__init__()
                self.urls = []

            def handle_starttag(self, tag, attrs):
                if tag == 'a':
                    self.urls.append(dict(attrs).get('href', ''))

        destination = reverse('pet:adoption_apply', args=[self.pet.pk])
        response = self.client.get(destination, follow=True)
        links = Links()
        links.feed(response.content.decode())
        registration_links = [url for url in links.urls if urlsplit(url).path == '/register/']
        self.assertTrue(registration_links)
        for url in registration_links:
            self.assertEqual(parse_qs(urlsplit(url).query).get('next'), [destination])

    def test_registration_returns_to_original_application_after_validation_error(self):
        destination = reverse('pet:adoption_apply', args=[self.pet.pk])
        response = self.client.post(reverse('pet:register'), self.registration_data(next=destination, password2='wrong'))
        self.assertContains(response, f'name="next" value="{destination}"')
        response = self.client.post(reverse('pet:register'), self.registration_data(next=destination))
        self.assertRedirects(response, destination)
        self.assertContains(self.client.get(destination), '提交申请')
        self.assertTrue(get_user_model().objects.get(username='new-reader').check_password('Adoption-Review-6274!'))

    def test_registration_does_not_redirect_to_external_or_unsafe_destinations(self):
        for index, url in enumerate(('https://other.example/', '//other.example/', 'javascript:alert(1)', r'/\other.example/')):
            with self.subTest(url=url):
                self.client.logout()
                response = self.client.post(reverse('pet:register'), self.registration_data(
                    username=f'safe-reader-{index}', next=url))
                self.assertRedirects(response, reverse('pet:home'))

    def test_pet_admin_stale_save_preserves_approved_state(self):
        from django.test import RequestFactory
        user = get_user_model().objects.create_user('first-reader')
        application = AdoptionApplication.objects.create(user=user, pet=self.pet, reason='照顾它')
        stale = Pet.objects.get(pk=self.pet.pk)
        approve_application(application.pk, reviewer())
        stale.description = '正常修改资料'
        admin.site._registry[Pet].save_model(RequestFactory().post('/admin/'), stale, None, True)
        self.pet.refresh_from_db()
        self.assertEqual(self.pet.status, 'reserved')
        self.assertEqual(self.pet.description, '正常修改资料')
        other = get_user_model().objects.create_user('second-reader')
        later = AdoptionApplication.objects.create(user=other, pet=self.pet, reason='另一份申请')
        with self.assertRaises(ValidationError):
            approve_application(later.pk, reviewer())
        self.assertEqual(self.pet.applications.filter(status='approved').count(), 1)

    def test_application_admin_stale_save_does_not_undo_approval(self):
        from django.test import RequestFactory
        user = get_user_model().objects.create_user('first-reader')
        application = AdoptionApplication.objects.create(user=user, pet=self.pet, reason='照顾它')
        stale = AdoptionApplication.objects.get(pk=application.pk)
        approve_application(application.pk, reviewer())
        admin.site._registry[AdoptionApplication].save_model(RequestFactory().post('/admin/'), stale, None, True)
        application.refresh_from_db()
        self.assertEqual(application.status, 'approved')

    def test_video_source_page_is_a_link_instead_of_broken_player(self):
        self.pet.video = 'https://www.pexels.com/search/videos/shiba%20inu/'
        self.pet.save(update_fields=['video'])
        response = self.client.get(reverse('pet:pet_detail', args=[self.pet.pk]))
        self.assertNotContains(response, '<video')
        self.assertContains(response, f'href="{self.pet.video}"')
        self.assertContains(response, '视频素材来源')

    def test_video_missing_local_file_and_unsafe_schemes_have_placeholder(self):
        for value in ('/media/pets/missing.mp4', '/static/pets/missing.webm',
                      r'C:\Users\one\video.mp4', 'javascript:alert(1)', '//other.example/video.mp4'):
            with self.subTest(value=value):
                self.pet.video = value
                self.pet.save(update_fields=['video'])
                response = self.client.get(reverse('pet:pet_detail', args=[self.pet.pk]))
                self.assertNotContains(response, '<video')
                self.assertNotContains(response, f'href="{value}"')

    def test_video_existing_media_and_direct_https_video_render(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as folder, self.settings(MEDIA_ROOT=folder):
            video = Path(folder) / 'pets' / 'test.webm'
            video.parent.mkdir()
            video.write_bytes(b'fixture: browser decode checked separately')
            for url in ('/media/pets/test.webm', 'https://cdn.example.org/pet.mp4?download=1'):
                with self.subTest(url=url):
                    self.pet.video = url
                    self.pet.save(update_fields=['video'])
                    response = self.client.get(reverse('pet:pet_detail', args=[self.pet.pk]))
                    self.assertContains(response, '<video')
                    self.assertContains(response, url)


class PetBrowseFilterTests(TestCase):
    """分类、品种、价值、成色、搜索与排序。"""

    @classmethod
    def setUpTestData(cls):
        def make(name, pet_type, breed, listing_type="purchase", price=None, grade="", **extra):
            return Pet.objects.create(name=name, pet_type=pet_type, breed=breed,
                listing_type=listing_type, price=price, grade=grade, **extra)
        cls.free_cat = make("免费橘猫", "cat", "橘猫", listing_type="adoption", price=0, grade="pet", region="厦门")
        cls.cheap_dog = make("平价比熊", "dog", "比熊犬", price=1600, grade="pet", personality="温顺、黏人")
        cls.mid_cat = make("中价英短", "cat", "英国短毛猫", price=2500, grade="pedigree", age_months=30)
        cls.top_cat = make("高价布偶", "cat", "布偶猫", price=3200, grade="show", age_months=6)
        cls.unpriced = make("价格待定柴犬", "dog", "柴犬")
        cls.adopted = make("已领养布偶", "cat", "布偶猫", price=5000, grade="show", status="adopted")

    def names(self, **query):
        response = self.client.get(reverse("pet:pet_list"), query)
        self.assertEqual(response.status_code, 200)
        return [pet.name for pet in response.context["pets"]]

    def test_breed_filter_and_options_follow_category(self):
        self.assertEqual(self.names(breed="布偶猫"), ["高价布偶"])
        response = self.client.get(reverse("pet:pet_list"), {"pet_type": "cat"})
        groups = response.context["breed_groups"]
        self.assertEqual([group["label"] for group in groups], ["猫咪"])
        self.assertNotIn("柴犬", [item["name"] for group in groups for item in group["breeds"]])
        tabs = {tab["key"]: tab for tab in response.context["type_tabs"]}
        self.assertTrue(tabs["cat"]["active"])
        self.assertEqual((tabs[""]["total"], tabs["cat"]["total"], tabs["dog"]["total"]), (5, 3, 2))

    def test_price_ranges(self):
        self.assertEqual(self.names(price="free"), ["免费橘猫"])
        self.assertEqual(self.names(price="lt2000"), ["平价比熊"])
        self.assertEqual(self.names(price="2000_3000"), ["中价英短"])
        self.assertEqual(self.names(price="gte3000"), ["高价布偶"])

    def test_grade_filter_including_unrated(self):
        self.assertEqual(self.names(grade="show"), ["高价布偶"])
        self.assertEqual(sorted(self.names(grade="pet")), ["免费橘猫", "平价比熊"])
        self.assertEqual(self.names(grade="none"), ["价格待定柴犬"])

    def test_search_matches_name_breed_personality_region(self):
        self.assertEqual(self.names(q="英短"), ["中价英短"])
        self.assertEqual(self.names(q="比熊"), ["平价比熊"])
        self.assertEqual(self.names(q="黏人"), ["平价比熊"])
        self.assertEqual(self.names(q="厦门"), ["免费橘猫"])

    def test_sorting(self):
        self.assertEqual(self.names(sort="price_asc"), ["免费橘猫", "平价比熊", "中价英短", "高价布偶", "价格待定柴犬"])
        self.assertEqual(self.names(sort="price_desc")[:2], ["高价布偶", "中价英短"])
        self.assertEqual(self.names(sort="price_desc")[-1], "价格待定柴犬")
        self.assertEqual(self.names(sort="grade")[:2], ["高价布偶", "中价英短"])
        response = self.client.get(reverse("pet:pet_list"), {"sort": "age_asc"})
        months = [pet.age_months if pet.age_months is not None else pet.age * 12 for pet in response.context["pets"]]
        self.assertEqual(months, sorted(months))
        self.assertLess(months.index(6), months.index(30))

    def test_invalid_values_are_ignored(self):
        everything = sorted(self.names())
        for query in ({"price": "bogus"}, {"grade": "x"}, {"sort": "drop table"}, {"pet_type": "bird"}):
            with self.subTest(query=query):
                self.assertEqual(sorted(self.names(**query)), everything)

    def test_active_filter_chips_remove_one_condition_and_keep_others(self):
        response = self.client.get(reverse("pet:pet_list"), {"pet_type": "cat", "grade": "show", "page": "1"})
        chips = {chip["label"]: parse_qs(chip["url"].lstrip("?")) for chip in response.context["active_filters"]}
        self.assertEqual(chips["成色：赛级"], {"pet_type": ["cat"]})
        self.assertEqual(chips["猫咪"], {"grade": ["show"]})

    def test_cards_and_detail_show_value_and_grade(self):
        response = self.client.get(reverse("pet:pet_list"))
        self.assertContains(response, "¥3200")
        self.assertContains(response, "免费领养")
        self.assertContains(response, "价格待定")
        self.assertContains(response, "grade-badge--show")
        detail = self.client.get(reverse("pet:pet_detail", args=[self.unpriced.pk]))
        self.assertContains(detail, "待评估")

    def test_home_categories_count_available_pets(self):
        response = self.client.get(reverse("pet:home"))
        totals = {item["tone"]: item["total"] for item in response.context["categories"]}
        self.assertEqual(totals, {"cat": 3, "dog": 2, "adopt": 1, "show": 1})
        self.assertIn("布偶猫", [item["breed"] for item in response.context["popular_breeds"]])


class ConsoleAccessTests(TestCase):
    """后台管理系统：管理员资格、用户管理、宠物上下架与审核。"""

    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.root = User.objects.create_user("root", password="pw", is_staff=True, is_superuser=True)
        cls.staff = User.objects.create_user("staff", password="pw", is_staff=True)
        cls.member = User.objects.create_user("member", password="pw", phone="13800000000")
        cls.pet = Pet.objects.create(name="上架小猫", pet_type="cat", listing_type="adoption")
        cls.adopted = Pet.objects.create(name="已领养小狗", pet_type="dog", status="adopted")

    def url(self, name, *args):
        return reverse("pet:" + name, args=args)

    def test_only_active_staff_can_enter(self):
        pages = [self.url("console_dashboard"), self.url("console_users"), self.url("console_pets"),
                 self.url("console_applications"), self.url("console_user_edit", self.member.pk),
                 self.url("console_pet_edit", self.pet.pk), self.url("console_pet_new")]
        for page in pages:
            with self.subTest(page=page, who="anonymous"):
                self.assertRedirects(self.client.get(page), reverse("pet:login") + "?next=" + page,
                                     fetch_redirect_response=False)
        self.client.force_login(self.member)
        for page in pages:
            with self.subTest(page=page, who="member"):
                self.assertContains(self.client.get(page), "你没有后台管理权限", status_code=403)
        self.client.force_login(self.staff)
        for page in pages:
            with self.subTest(page=page, who="staff"):
                self.assertEqual(self.client.get(page).status_code, 200)

    def test_members_cannot_change_anything(self):
        self.client.force_login(self.member)
        self.client.post(self.url("console_pet_listing"), {"action": "unlist", "pet_ids": [self.pet.pk]})
        self.client.post(self.url("console_user_action", self.member.pk), {"action": "grant_admin"})
        self.pet.refresh_from_db()
        self.member.refresh_from_db()
        self.assertEqual((self.pet.status, self.member.is_staff), ("available", False))

    def test_nav_shows_console_link_only_for_staff(self):
        self.client.force_login(self.member)
        self.assertNotContains(self.client.get(self.url("pet_list")), "后台管理")
        self.client.force_login(self.staff)
        self.assertContains(self.client.get(self.url("pet_list")), self.url("console_dashboard"))
        self.assertContains(self.client.get(self.url("home")), self.url("console_dashboard"))

    def test_unlist_hides_pet_and_relist_restores(self):
        self.client.force_login(self.staff)
        self.client.post(self.url("console_pet_listing"), {"action": "unlist", "pet_ids": [self.pet.pk]})
        self.pet.refresh_from_db()
        self.assertEqual(self.pet.status, "offline")
        self.client.logout()
        self.assertNotContains(self.client.get(self.url("home")), self.pet.name)
        self.assertNotContains(self.client.get(self.url("pet_list")), self.pet.name)
        self.assertEqual(self.client.get(self.url("pet_detail", self.pet.pk)).status_code, 404)
        self.client.force_login(self.staff)
        self.assertContains(self.client.get(self.url("pet_detail", self.pet.pk)), "已下架，暂停申请")
        self.client.post(self.url("console_pet_listing"), {"action": "list", "pet_ids": [self.pet.pk]})
        self.pet.refresh_from_db()
        self.assertEqual(self.pet.status, "available")

    def test_offline_pet_rejects_approval_but_applicant_can_view(self):
        application = AdoptionApplication.objects.create(user=self.member, pet=self.pet, reason="理由")
        self.client.force_login(self.staff)
        self.client.post(self.url("console_pet_listing"), {"action": "unlist", "pet_ids": [self.pet.pk]})
        response = self.client.post(self.url("console_application_action", application.pk),
                                    {"action": "approve"}, follow=True)
        self.assertContains(response, "该申请不能通过审核")
        application.refresh_from_db()
        self.assertEqual(application.status, "pending")
        self.client.force_login(self.member)
        self.assertContains(self.client.get(self.url("pet_detail", self.pet.pk)), "你的申请状态")

    def test_adopted_pets_cannot_be_listed(self):
        self.client.force_login(self.staff)
        response = self.client.post(self.url("console_pet_listing"),
                                    {"action": "list", "pet_ids": [self.adopted.pk]}, follow=True)
        self.assertContains(response, "已领养，不能上架或下架")
        self.adopted.refresh_from_db()
        self.assertEqual(self.adopted.status, "adopted")

    def test_staff_manages_members_but_not_admins_or_roles(self):
        self.client.force_login(self.staff)
        self.client.post(self.url("console_user_action", self.member.pk), {"action": "deactivate"})
        self.member.refresh_from_db()
        self.assertFalse(self.member.is_active)
        self.client.post(self.url("console_user_edit", self.member.pk),
                         {"username": "member", "first_name": "王小明", "email": "m@example.com", "phone": "139"})
        self.member.refresh_from_db()
        self.assertEqual((self.member.first_name, self.member.phone), ("王小明", "139"))
        self.client.post(self.url("console_user_action", self.member.pk), {"action": "grant_admin"})
        self.client.post(self.url("console_user_action", self.root.pk), {"action": "deactivate"})
        self.client.post(self.url("console_user_edit", self.root.pk), {"username": "hacked"})
        self.member.refresh_from_db()
        self.root.refresh_from_db()
        self.assertFalse(self.member.is_staff)
        self.assertTrue(self.root.is_active)
        self.assertEqual(self.root.username, "root")

    def test_superuser_grants_and_revokes_admin_but_not_self(self):
        self.client.force_login(self.root)
        self.client.post(self.url("console_user_action", self.member.pk), {"action": "grant_admin"})
        self.member.refresh_from_db()
        self.assertTrue(self.member.is_staff)
        self.client.force_login(self.member)
        self.assertEqual(self.client.get(self.url("console_dashboard")).status_code, 200)
        self.client.force_login(self.root)
        self.client.post(self.url("console_user_action", self.member.pk), {"action": "revoke_admin"})
        for action in ("deactivate", "revoke_admin"):
            self.client.post(self.url("console_user_action", self.root.pk), {"action": action})
        self.member.refresh_from_db()
        self.root.refresh_from_db()
        self.assertFalse(self.member.is_staff)
        self.assertTrue(self.root.is_active and self.root.is_staff)

    def test_disabled_user_cannot_log_in(self):
        self.client.force_login(self.staff)
        self.client.post(self.url("console_user_action", self.member.pk), {"action": "deactivate"})
        self.assertFalse(Client().login(username="member", password="pw"))

    def test_user_list_search_and_filters(self):
        self.client.force_login(self.staff)
        response = self.client.get(self.url("console_users"), {"q": "13800"})
        self.assertEqual([u.username for u in response.context["page_obj"]], ["member"])
        response = self.client.get(self.url("console_users"), {"role": "admin"})
        self.assertEqual([u.username for u in response.context["page_obj"]], ["staff"])

    def test_pet_edit_keeps_latest_status_and_create_can_start_offline(self):
        self.client.force_login(self.staff)
        form = {"name": "改名小猫", "pet_type": "cat", "gender": "female", "age": 1,
                "listing_type": "adoption", "grade": "pet", "vaccinated": "unknown", "sterilized": "unknown"}
        Pet.objects.filter(pk=self.pet.pk).update(status="adopted")  # 编辑期间被审核
        self.client.post(self.url("console_pet_edit", self.pet.pk), form)
        self.pet.refresh_from_db()
        self.assertEqual((self.pet.name, self.pet.status), ("改名小猫", "adopted"))
        response = self.client.post(self.url("console_pet_new"), {**form, "name": "新来的", "start_offline": "1"})
        created = Pet.objects.get(name="新来的")
        self.assertRedirects(response, self.url("console_pet_edit", created.pk))
        self.assertEqual(created.status, "offline")
        bad = self.client.post(self.url("console_pet_new"), {**form, "name": "领养带价", "price": "100"})
        self.assertContains(bad, "领养资料不填写价格")

    def test_external_next_is_ignored(self):
        self.client.force_login(self.staff)
        response = self.client.post(self.url("console_pet_listing"), {
            "action": "unlist", "pet_ids": [self.pet.pk], "next": "https://evil.example/"})
        self.assertRedirects(response, self.url("console_pets"), fetch_redirect_response=False)

    def test_set_admin_command(self):
        from io import StringIO
        from django.core.management import CommandError, call_command
        call_command("set_admin", "member", stdout=StringIO())
        self.member.refresh_from_db()
        self.assertTrue(self.member.is_staff and not self.member.is_superuser)
        call_command("set_admin", "member", "--revoke", stdout=StringIO())
        self.member.refresh_from_db()
        self.assertFalse(self.member.is_staff)
        with self.assertRaises(CommandError):
            call_command("set_admin", "nobody", stdout=StringIO())
        with self.assertRaises(CommandError):
            call_command("set_admin", "root", "--revoke", stdout=StringIO())


class ApplicationLifecycleTests(TestCase):
    """P2 领养状态机：待审核 → 已通过·待交接 → 交接完成；拒绝/取消留原因、操作人和时间。"""

    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.staff = User.objects.create_user("reviewer", password="pw", is_staff=True)
        cls.applicant = User.objects.create_user("applicant", password="pw")
        cls.rival = User.objects.create_user("rival", password="pw")

    def setUp(self):
        self.pet = Pet.objects.create(name="待交接小猫", pet_type="cat")
        self.item = AdoptionApplication.objects.create(user=self.applicant, pet=self.pet, reason="想照顾它")

    def refresh(self, *objects):
        for obj in objects or (self.item, self.pet):
            obj.refresh_from_db()

    def logs(self, item=None):
        return list((item or self.item).logs.values_list("from_status", "to_status", "operator__username", "note"))

    def url(self, name, *args):
        return reverse("pet:" + name, args=args)

    # ---------- 服务层 ----------

    def test_approve_reserves_pet_and_logs_operator_note_and_time(self):
        from . import services
        before = timezone.now()
        services.approve_application(self.item.pk, self.staff, note="电话沟通通过")
        self.refresh()
        self.assertEqual((self.item.status, self.pet.status), ("approved", "reserved"))
        self.assertEqual(self.logs(), [("pending", "approved", "reviewer", "电话沟通通过")])
        self.assertGreaterEqual(self.item.logs.get().create_time, before)

    def test_approve_rejects_competitors_with_logged_reason(self):
        from . import services
        rival = AdoptionApplication.objects.create(user=self.rival, pet=self.pet, reason="我也想")
        services.approve_application(self.item.pk, self.staff)
        self.refresh(rival)
        self.assertEqual(rival.status, "rejected")
        [(from_status, to_status, operator, note)] = self.logs(rival)
        self.assertEqual((from_status, to_status, operator), ("pending", "rejected", "reviewer"))
        self.assertIn("已通过其他申请", note)

    def test_only_active_staff_other_than_applicant_can_review(self):
        from . import services
        self.applicant.is_staff = True  # 管理员也不能审自己的申请
        self.applicant.save(update_fields=["is_staff"])
        disabled = get_user_model().objects.create_user("disabled-staff", is_staff=True, is_active=False)
        for operator in (self.rival, disabled, self.applicant):
            for action in (lambda: services.approve_application(self.item.pk, operator),
                           lambda: services.reject_application(self.item.pk, operator, note="不合适")):
                with self.subTest(operator=operator.username), self.assertRaises(ValidationError):
                    action()
        self.refresh()
        self.assertEqual((self.item.status, self.pet.status), ("pending", "available"))
        self.assertEqual(self.logs(), [])

    def test_reject_requires_reason_and_only_pending(self):
        from . import services
        for blank in ("", "   "):
            with self.subTest(note=blank), self.assertRaises(ValidationError):
                services.reject_application(self.item.pk, self.staff, note=blank)
        services.reject_application(self.item.pk, self.staff, note="居住条件不允许养猫")
        self.refresh()
        self.assertEqual(self.item.status, "rejected")
        self.assertEqual(self.logs(), [("pending", "rejected", "reviewer", "居住条件不允许养猫")])
        with self.assertRaises(ValidationError):
            services.reject_application(self.item.pk, self.staff, note="再拒绝一次")
        self.assertEqual(len(self.logs()), 1)

    def test_applicant_cancels_pending_without_touching_pet(self):
        from . import services
        services.cancel_application(self.item.pk, self.applicant, note="家人暂时不同意")
        self.refresh()
        self.assertEqual((self.item.status, self.pet.status), ("cancelled", "available"))
        self.assertEqual(self.logs(), [("pending", "cancelled", "applicant", "家人暂时不同意")])

    def test_cancel_before_handover_releases_reservation(self):
        from . import services
        services.approve_application(self.item.pk, self.staff)
        services.cancel_application(self.item.pk, self.applicant)
        self.refresh()
        self.assertEqual((self.item.status, self.pet.status), ("cancelled", "available"))
        self.assertTrue(self.pet.can_apply)
        self.client.force_login(self.rival)
        self.client.post(self.url("adoption_apply", self.pet.pk), {"reason": "释放后申请"})
        self.assertTrue(AdoptionApplication.objects.filter(user=self.rival, pet=self.pet, status="pending").exists())

    def test_cancel_permissions_and_final_states(self):
        from . import services
        with self.assertRaises(ValidationError):
            services.cancel_application(self.item.pk, self.rival)  # 不能取消他人申请
        with self.assertRaises(ValidationError):
            services.cancel_application(self.item.pk, self.staff, note=" ")  # 管理员取消需写原因
        self.refresh()
        self.assertEqual(self.item.status, "pending")
        services.cancel_application(self.item.pk, self.staff, note="申请人电话要求撤回")
        self.refresh()
        self.assertEqual(self.logs(), [("pending", "cancelled", "reviewer", "申请人电话要求撤回")])
        for action in (lambda: services.cancel_application(self.item.pk, self.applicant),
                       lambda: services.approve_application(self.item.pk, self.staff),
                       lambda: services.complete_application(self.item.pk, self.staff)):
            with self.assertRaises(ValidationError):
                action()

    def test_complete_handover_marks_pet_adopted(self):
        from . import services
        with self.assertRaises(ValidationError):
            services.complete_application(self.item.pk, self.staff)  # 未通过审核不能直接完成交接
        services.approve_application(self.item.pk, self.staff)
        for operator in (self.applicant, self.rival):
            with self.subTest(operator=operator.username), self.assertRaises(ValidationError):
                services.complete_application(self.item.pk, operator)
        services.complete_application(self.item.pk, self.staff, note="线下交接，已签协议")
        self.refresh()
        self.assertEqual((self.item.status, self.pet.status), ("completed", "adopted"))
        self.assertEqual(self.logs()[-1], ("approved", "completed", "reviewer", "线下交接，已签协议"))
        with self.assertRaises(ValidationError):
            services.cancel_application(self.item.pk, self.applicant)  # 交接后不能取消

    def test_reserved_pet_is_hidden_and_cannot_be_applied_or_relisted(self):
        from . import services
        services.approve_application(self.item.pk, self.staff)
        self.assertNotContains(self.client.get(self.url("pet_list")), self.pet.name)
        self.assertNotContains(self.client.get(self.url("match"), {"pet_type": "cat"}), self.pet.name)
        self.client.force_login(self.rival)
        self.client.post(self.url("adoption_apply", self.pet.pk), {"reason": "预留中申请"})
        self.assertFalse(AdoptionApplication.objects.filter(user=self.rival).exists())
        for listed in (True, False):
            with self.subTest(listed=listed), self.assertRaises(ValidationError):
                services.set_pet_listed(self.pet.pk, listed)

    def test_submitting_application_logs_applicant(self):
        pet = Pet.objects.create(name="新申请小狗", pet_type="dog")
        self.client.force_login(self.rival)
        self.client.post(self.url("adoption_apply", pet.pk), {"reason": "长期照顾"})
        item = AdoptionApplication.objects.get(user=self.rival, pet=pet)
        self.assertEqual(self.logs(item), [("", "pending", "rival", "")])

    # ---------- 前台：我的申请 ----------

    def test_applicant_cancels_from_my_applications(self):
        self.client.force_login(self.applicant)
        page = self.client.get(self.url("my_applications"))
        self.assertContains(page, self.url("application_cancel", self.item.pk))
        self.assertEqual(self.client.get(self.url("application_cancel", self.item.pk)).status_code, 405)
        response = self.client.post(self.url("application_cancel", self.item.pk), {"note": "改变主意"}, follow=True)
        self.assertRedirects(response, self.url("my_applications"))
        self.assertContains(response, "申请已取消")
        self.refresh()
        self.assertEqual(self.item.status, "cancelled")
        self.assertNotContains(response, self.url("application_cancel", self.item.pk))

    def test_other_user_cannot_cancel_from_front_end(self):
        self.client.force_login(self.rival)
        response = self.client.post(self.url("application_cancel", self.item.pk))
        self.assertEqual(response.status_code, 404)
        self.refresh()
        self.assertEqual(self.item.status, "pending")

    def test_my_applications_shows_review_reason_and_time(self):
        from . import services
        services.reject_application(self.item.pk, self.staff, note="暂不接受合租家庭")
        self.client.force_login(self.applicant)
        page = self.client.get(self.url("my_applications"))
        self.assertContains(page, "暂不接受合租家庭")
        from django.utils.dateformat import format as date_format
        self.assertContains(page, date_format(self.item.logs.get().create_time, "Y-m-d H:i"))
        self.assertNotContains(page, "reviewer")  # 不向申请人暴露管理员账号

    # ---------- 后台管理系统 ----------

    def test_console_reject_requires_reason(self):
        self.client.force_login(self.staff)
        action = self.url("console_application_action", self.item.pk)
        response = self.client.post(action, {"action": "reject", "note": ""}, follow=True)
        self.assertContains(response, "请填写拒绝原因")
        self.refresh()
        self.assertEqual(self.item.status, "pending")
        self.client.post(action, {"action": "reject", "note": "资料不完整"})
        self.refresh()
        self.assertEqual(self.logs(), [("pending", "rejected", "reviewer", "资料不完整")])

    def test_console_approve_complete_and_history(self):
        self.client.force_login(self.staff)
        action = self.url("console_application_action", self.item.pk)
        self.client.post(action, {"action": "approve", "note": "已电话沟通"})
        page = self.client.get(self.url("console_applications"), {"status": "approved"})
        self.assertContains(page, self.item.user.username)
        self.assertContains(page, 'value="complete"')
        self.assertContains(page, "已电话沟通")
        self.client.post(action, {"action": "complete", "note": "已交接"})
        self.refresh()
        self.assertEqual((self.item.status, self.pet.status), ("completed", "adopted"))
        page = self.client.get(self.url("console_applications"), {"status": "completed"})
        self.assertContains(page, "交接完成")
        self.assertContains(page, "reviewer")

    def test_console_cancel_approved_releases_pet(self):
        self.client.force_login(self.staff)
        action = self.url("console_application_action", self.item.pk)
        self.client.post(action, {"action": "approve"})
        response = self.client.post(action, {"action": "cancel", "note": ""}, follow=True)
        self.assertContains(response, "请填写取消原因")
        self.client.post(action, {"action": "cancel", "note": "申请人搬家，放弃领养"})
        self.refresh()
        self.assertEqual((self.item.status, self.pet.status), ("cancelled", "available"))

    def test_console_tabs_cover_every_status(self):
        self.client.force_login(self.staff)
        page = self.client.get(self.url("console_applications"))
        for status in ("pending", "approved", "completed", "rejected", "cancelled"):
            self.assertContains(page, f"?status={status}")
        pets = self.client.get(self.url("console_pets"))
        self.assertContains(pets, "?status=reserved")

    def test_admin_approve_action_records_operator(self):
        from django.test import RequestFactory
        from django.contrib.messages.storage.fallback import FallbackStorage
        request = RequestFactory().post("/admin/")
        request.user = self.staff
        request.session = {}
        request._messages = FallbackStorage(request)
        model_admin = admin.site._registry[AdoptionApplication]
        model_admin.approve_selected(request, AdoptionApplication.objects.filter(pk=self.item.pk))
        self.refresh()
        self.assertEqual(self.logs(), [("pending", "approved", "reviewer", "")])
        self.assertNotIn("reject_selected", model_admin.get_actions(request))  # 拒绝需填写原因，改在后台管理系统操作


class ApplicationLifecycleMigrationTests(TransactionTestCase):
    """0009：旧版“通过即领养”的记录迁移为“已通过·待交接”，宠物改为已预留。"""
    before, after = [("pet", "0008_pet_offline_status")], [("pet", "0009_application_lifecycle")]

    def migrate(self, target):
        from django.db import connection
        from django.db.migrations.executor import MigrationExecutor
        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        executor.migrate(target)
        return executor.loader.project_state(target).apps

    def tearDown(self):
        # 回到最新迁移（P4 起不再是 0009），后续测试才有完整表结构。
        from django.db import connection
        from django.db.migrations.executor import MigrationExecutor
        self.migrate(MigrationExecutor(connection).loader.graph.leaf_nodes())

    def test_old_approved_adoptions_become_reserved(self):
        apps = self.migrate(self.before)
        User = apps.get_model("pet", "Userinfo")
        OldPet = apps.get_model("pet", "Pet")
        OldApplication = apps.get_model("pet", "AdoptionApplication")
        user = User.objects.create(username="legacy-user")
        approved_pet = OldPet.objects.create(name="旧审核", pet_type="cat", status="adopted")
        plain_adopted = OldPet.objects.create(name="早已领养", pet_type="dog", status="adopted")
        OldApplication.objects.create(user=user, pet=approved_pet, reason="旧数据", status="approved")
        apps = self.migrate(self.after)
        statuses = dict(apps.get_model("pet", "Pet").objects.values_list("name", "status"))
        self.assertEqual(statuses, {"旧审核": "reserved", "早已领养": "adopted"})
