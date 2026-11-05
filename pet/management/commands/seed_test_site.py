"""受邀测试站合成资料：只在 HG_TEST_SITE=true 的独立测试库运行，业务库（TEST_SITE 关闭）直接拒绝。

- 宠物名带“【测试】”前缀、import_key 为 p5-test-<编号>、is_demo=False、可申请，重复运行不重复创建。
- 测试账号 p5-applicant（申请人）、p5-entrant / p5-reviewer（两名管理员，用于录入与核验分离）；
  密码随机生成，只写入 --accounts-file 指定的本地文件，不打印。
"""
import json
import secrets
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from pet.models import Pet

NAMES = ["团子", "可乐", "布丁", "芝麻", "年糕", "饭团", "橙子", "麦芽", "栗子", "汤圆"]
BREEDS = {"cat": ["中华田园猫", "英短", "狸花猫"], "dog": ["中华田园犬", "柯基", "混种犬"]}
PERSONALITIES = ["安静 亲人", "活泼 好奇", "安静 独立", "活泼 亲人", "温和"]
REGIONS = ["测试市东区", "测试市西区", "测试市南区"]
ACCOUNTS = {"p5-applicant": False, "p5-entrant": True, "p5-reviewer": True}


class Command(BaseCommand):
    help = "在受邀测试站生成带“【测试】”标识的合成宠物与测试账号（业务站拒绝运行）。"

    def add_arguments(self, parser):
        parser.add_argument("--pets", type=int, default=100)
        parser.add_argument("--accounts-file", default="")

    @transaction.atomic
    def handle(self, *args, pets, accounts_file, **options):
        if not settings.TEST_SITE:
            raise CommandError("只能在测试站运行：请在独立测试库的环境中设置 HG_TEST_SITE=true。")
        created = 0
        for i in range(1, pets + 1):
            kind = "cat" if i % 2 else "dog"
            _, was_created = Pet.objects.get_or_create(import_key=f"p5-test-{i:03d}", defaults={
                "name": f"【测试】{NAMES[i % len(NAMES)]}{i}", "pet_type": kind,
                "breed": BREEDS[kind][i % len(BREEDS[kind])], "age": i % 8, "gender": ["male", "female", "unknown"][i % 3],
                "personality": PERSONALITIES[i % len(PERSONALITIES)], "region": REGIONS[i % len(REGIONS)],
                "description": "测试站合成资料，不对应任何真实动物，申请仅用于体验流程。",
                "health_status": "合成资料：健康信息未知。", "vaccinated": None, "sterilized": None,
                "listing_type": "adoption", "status": "available", "is_demo": False})
            created += int(was_created)
        written = self._accounts(Path(accounts_file)) if accounts_file else 0
        self.stdout.write(self.style.SUCCESS(f"新增 {created} 只测试宠物（共 {pets} 个编号）；新设 {written} 个测试账号密码。"))

    def _accounts(self, path):
        User = get_user_model()
        saved = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        written = 0
        for username, staff in ACCOUNTS.items():
            user = User.objects.filter(username=username).first()
            if user is not None and username in saved:
                continue
            password = saved.get(username) if user is None and username in saved else "P5t-" + secrets.token_urlsafe(12)
            if user is None:
                user = User.objects.create_user(username, password=password, is_staff=staff)
            else:
                user.set_password(password)
                user.save(update_fields=["password"])
            saved[username] = password
            written += 1
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(saved, ensure_ascii=False, indent=1), encoding="utf-8")
        return written
