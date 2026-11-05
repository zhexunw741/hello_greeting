"""手动导入五只示例宠物。重复执行保留现有记录和审核状态。"""
from django.core.management.base import BaseCommand
from django.db import transaction
from pet.models import Pet


class Command(BaseCommand):
    help = "导入五只带“示例·”前缀的宠物，供本地功能练习。"

    @transaction.atomic
    def handle(self, *args, **options):
        samples = [
            ("小橘", "cat", "中华田园猫", 2, "female", "安静、亲人", True, True),
            ("奶糖", "cat", "家猫", 1, "male", "活泼、好奇", True, False),
            ("豆豆", "dog", "中华田园犬", 3, "male", "活泼、亲人", True, True),
            ("米粒", "dog", "混种犬", 2, "female", "安静、温和", True, False),
            ("云朵", "cat", "家猫", 4, "unknown", "安静、独立", False, True),
        ]
        created_count = 0
        for name, kind, breed, age, gender, personality, vaccinated, sterilized in samples:
            _, created = Pet.objects.get_or_create(name="示例·" + name, pet_type=kind, defaults={
                "breed": breed, "age": age, "gender": gender, "personality": personality,
                "vaccinated": vaccinated, "sterilized": sterilized,
                "health_status": "学习用示例数据，健康信息需以实际检查为准。",
            })
            created_count += int(created)
        self.stdout.write(self.style.SUCCESS(f"新增 {created_count} 只示例宠物，已有数据保持不变。"))
