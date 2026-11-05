"""P5 宠物照片尺寸（2026-11-04 负责人：“Fix issues first”）。

局域网测试发现：列表直接加载原图（手机原图每张 3–8 MB），竖拍照片在列表和详情都按中心裁切、看不到全图。
保存照片时生成两份缩小副本（列表卡片、详情大图），按 EXIF 方向转正、去掉 EXIF；原图不改。照片写入临时 MEDIA_ROOT。
"""
import os
import tempfile
import time
from io import BytesIO, StringIO
from pathlib import Path

from django.conf import settings
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from PIL import Image

from . import images
from .models import Pet


def jpeg(size, color=(200, 150, 100), exif=None):
    buffer = BytesIO()
    Image.new("RGB", size, color).save(buffer, format="JPEG", **({"exif": exif} if exif else {}))
    return buffer.getvalue()


def open_stored(name):
    with default_storage.open(name, "rb") as fh:
        image = Image.open(BytesIO(fh.read()))
        image.load()
        return image


class PhotoSizeTests(TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        override = override_settings(MEDIA_ROOT=folder.name)
        override.enable()
        self.addCleanup(override.disable)

    def make(self, data, name="photo.jpg", **fields):
        pet = Pet(name=fields.pop("name", "照片测试"), pet_type="cat", **fields)
        pet.image.save(name, ContentFile(data), save=False)
        pet.save()
        return Pet.objects.get(pk=pet.pk)

    def test_large_photo_gets_small_card_copy_and_detail_copy_original_unchanged(self):
        data = jpeg((4000, 3000))
        pet = self.make(data)
        card = open_stored(images.variant_name(pet.image.name, "card"))
        detail = open_stored(images.variant_name(pet.image.name, "detail"))
        self.assertEqual(card.size, (640, 480))
        self.assertEqual(detail.size, (1600, 1200))
        with default_storage.open(pet.image.name, "rb") as fh:
            self.assertEqual(fh.read(), data)
        self.assertLess(default_storage.size(images.variant_name(pet.image.name, "card")), len(data))

    def test_tall_photo_card_copy_is_wide_enough_to_cover_card(self):
        pet = self.make(jpeg((800, 2400)))
        self.assertEqual(open_stored(images.variant_name(pet.image.name, "card")).size, (640, 1920))
        self.assertEqual(open_stored(images.variant_name(pet.image.name, "detail")).size, (533, 1600))

    def test_small_photo_is_never_enlarged(self):
        pet = self.make(jpeg((160, 120)))
        self.assertEqual(open_stored(images.variant_name(pet.image.name, "card")).size, (160, 120))

    def test_rotated_phone_photo_copies_are_upright_and_carry_no_exif(self):
        exif = Image.Exif()
        exif[0x0112] = 6  # 顺时针转 90° 显示
        exif[0x010F] = "测试相机"
        pet = self.make(jpeg((1600, 1200), exif=exif))
        detail = open_stored(images.variant_name(pet.image.name, "detail"))
        self.assertEqual(detail.size, (1200, 1600))
        self.assertEqual(dict(detail.getexif()), {})

    def test_transparent_png_becomes_jpeg_copy(self):
        buffer = BytesIO()
        Image.new("RGBA", (900, 600), (0, 0, 0, 0)).save(buffer, format="PNG")
        pet = self.make(buffer.getvalue(), name="clear.png")
        name = images.variant_name(pet.image.name, "card")
        self.assertTrue(name.endswith(".jpg"))
        self.assertEqual(open_stored(name).mode, "RGB")

    def test_broken_file_saves_without_error_and_falls_back_to_original(self):
        pet = self.make(b"not an image " * 20, name="broken.jpg")
        self.assertFalse(default_storage.exists(images.variant_name(pet.image.name, "card")))
        self.assertEqual(pet.display_card_url, pet.display_image_url)
        self.assertTrue(pet.display_card_url)

    def test_missing_original_gives_no_urls(self):
        pet = self.make(jpeg((800, 600)))
        default_storage.delete(pet.image.name)
        pet = Pet.objects.get(pk=pet.pk)
        self.assertEqual((pet.display_card_url, pet.display_detail_url), ("", ""))

    def test_replaced_original_with_same_name_regenerates_copies(self):
        pet = self.make(jpeg((800, 600)))
        path = Path(settings.MEDIA_ROOT) / pet.image.name
        path.write_bytes(jpeg((600, 800)))
        later = time.time() + 5
        os.utime(path, (later, later))
        pet.save()
        self.assertEqual(open_stored(images.variant_name(pet.image.name, "card")).size, (600, 800))

    def test_list_uses_card_copy_and_detail_shows_whole_detail_copy(self):
        pet = self.make(jpeg((3000, 2000)))
        card_url = default_storage.url(images.variant_name(pet.image.name, "card"))
        detail_url = default_storage.url(images.variant_name(pet.image.name, "detail"))
        listing = self.client.get(reverse("pet:pet_list")).content.decode()
        self.assertIn(card_url, listing)
        self.assertNotIn(f'src="{pet.image.url}"', listing)
        page = self.client.get(reverse("pet:pet_detail", args=[pet.pk])).content.decode()
        self.assertIn(f'src="{detail_url}"', page)
        self.assertIn("pet-photo-frame--full", page)
        self.assertIn(f'href="{detail_url}"', page)  # 查看大图：打开去掉 EXIF 的详情副本，不链接原图
        self.assertNotIn(pet.image.url + '"', page)

    def test_detail_offers_large_view_link_only_when_a_copy_exists(self):
        pet = self.make(b"not an image " * 20, name="broken.jpg")
        page = self.client.get(reverse("pet:pet_detail", args=[pet.pk])).content.decode()
        self.assertNotIn("查看大图", page)

    def test_backfill_command_creates_missing_copies_once(self):
        pet = self.make(jpeg((2000, 1500)))
        for kind in ("card", "detail"):
            default_storage.delete(images.variant_name(pet.image.name, kind))
        out = StringIO()
        call_command("pet_photo_sizes", stdout=out)
        self.assertIn("生成 1", out.getvalue())
        self.assertTrue(default_storage.exists(images.variant_name(pet.image.name, "card")))
        out = StringIO()
        call_command("pet_photo_sizes", stdout=out)
        self.assertIn("生成 0", out.getvalue())


class PhotoDisplayFileTests(TestCase):
    def read(self, *parts):
        return (Path(settings.BASE_DIR).joinpath(*parts)).read_text(encoding="utf-8")

    def test_detail_frame_shows_whole_photo_and_cards_favor_upper_part(self):
        css = self.read("static", "css", "site.css")
        self.assertIn(".pet-photo-frame--full .pet-photo { object-fit:contain;", css)
        self.assertIn(".pet-card .pet-photo { object-position:50% 35%;", css)

    def test_both_nginx_configs_cache_public_media(self):
        for name in ("nginx.conf", "nginx-local-http.conf"):
            text = self.read("deploy", name)
            media = [line for line in text.splitlines() if line.strip().startswith("location /media/")]
            self.assertEqual(len(media), 1, name)
            self.assertIn("expires 1d;", media[0], name)
