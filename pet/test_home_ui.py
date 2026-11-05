"""首页重排（2026-10-29）：首屏照片选择、入口与卡片口径。照片写入临时 MEDIA_ROOT。"""
import tempfile
from io import BytesIO

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from PIL import Image

from .models import Pet


def photo(name):
    buffer = BytesIO()
    Image.new("RGB", (8, 6), "white").save(buffer, format="PNG")
    return SimpleUploadedFile(name, buffer.getvalue(), content_type="image/png")


class HomeHeroTests(TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        override = override_settings(MEDIA_ROOT=folder.name)
        override.enable()
        self.addCleanup(override.disable)

    def make(self, name, pet_type, with_photo=True, **fields):
        return Pet.objects.create(name=name, pet_type=pet_type,
                                  image=photo(f"{name}.png") if with_photo else "", **fields)

    def test_hero_mixes_cats_and_dogs_with_working_photos_only(self):
        for index in range(4):
            self.make(f"猫{index}", "cat")
        self.make("狗无图", "dog", with_photo=False)
        self.make("狗已领养", "dog", status="adopted")
        dog1, dog2 = self.make("狗1", "dog"), self.make("狗2", "dog")
        broken = self.make("狗丢图", "dog")
        broken.image.storage.delete(broken.image.name)
        hero = self.client.get(reverse("pet:home")).context["hero_pets"]
        self.assertEqual(len(hero), 4)
        self.assertEqual([pet.pet_type for pet in hero], ["cat", "dog", "cat", "dog"])
        self.assertEqual({dog1, dog2}, {pet for pet in hero if pet.pet_type == "dog"})
        self.assertTrue(all(pet.status == "available" and pet.display_image_url for pet in hero))

    def test_hero_falls_back_to_one_type_and_hides_without_photos(self):
        self.assertEqual(self.client.get(reverse("pet:home")).context["hero_pets"], [])
        self.make("只有无图猫", "cat", with_photo=False)
        response = self.client.get(reverse("pet:home"))
        self.assertEqual(response.context["hero_pets"], [])
        self.assertNotContains(response, "home-mosaic")
        for index in range(3):
            self.make(f"有图猫{index}", "cat")
        self.assertEqual(len(self.client.get(reverse("pet:home")).context["hero_pets"]), 3)

    def test_home_has_purpose_and_both_entries_without_match_scores(self):
        self.make("首页猫", "cat")
        response = self.client.get(reverse("pet:home"))
        self.assertContains(response, "hello greeting")
        self.assertContains(response, "它们在这儿等待你的到来")
        self.assertContains(response, f'href="{reverse("pet:pet_list")}"')
        self.assertContains(response, f'<a class="btn btn-quiet" href="{reverse("pet:match")}">测测你的理想萌宠</a>',
                            html=False)
        self.assertContains(response, f'<a href="{reverse("pet:home")}" aria-current="page">首页</a>', html=False)
        self.assertContains(response, "注册/登录")
        self.assertContains(response, "greeting-logo.png")
        for text in ("规则适配分", "已知条件", "match-panel"):
            self.assertNotContains(response, text)
