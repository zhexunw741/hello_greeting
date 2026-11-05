"""为已有宠物照片补生成列表/详情用的缩小副本（只写 MEDIA_ROOT 下的 _sizes 目录，不改数据库和原图）。可重复运行。"""
from django.core.management.base import BaseCommand

from pet import images
from pet.models import Pet


class Command(BaseCommand):
    help = "为宠物照片补生成缩小副本（列表卡片、详情大图）。已有且不旧的副本跳过。"

    def handle(self, *args, **options):
        made = skipped = 0
        for name in Pet.objects.exclude(image="").values_list("image", flat=True).iterator():
            if images.ensure_variants(name):
                made += 1
            else:
                skipped += 1
        self.stdout.write(self.style.SUCCESS(f"生成 {made} 张照片的副本；跳过 {skipped} 张（已是最新、文件丢失或无法读取）。"))
