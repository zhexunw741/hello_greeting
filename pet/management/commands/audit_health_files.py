"""健康附件巡检：默认只读，列出孤儿文件、到期复核附件与待清理登记。

孤儿文件 = 位于 PRIVATE_MEDIA_ROOT 内、不被附件表引用、超过 24 小时未修改的普通文件。
只有显式 --execute 才删除孤儿文件；不跟随符号链接，不处理目录边界之外的任何路径。
"""
import time
from datetime import date
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand

from pet.models import HealthAttachment, HealthFileCleanup


class Command(BaseCommand):
    help = "列出（或在 --execute 时删除）私有健康附件目录中的孤儿文件，并列出到期复核的附件"

    def add_arguments(self, parser):
        parser.add_argument("--execute", action="store_true", help="实际删除孤儿文件（默认只列出）")
        parser.add_argument("--min-age-hours", type=int, default=24)

    def handle(self, *args, execute=False, min_age_hours=24, **options):
        root = Path(settings.PRIVATE_MEDIA_ROOT).resolve()
        referenced = {Path(name).as_posix() for name in HealthAttachment.objects.values_list("file", flat=True)}
        cutoff = time.time() - max(min_age_hours, 24) * 3600
        orphans = []
        if root.is_dir():
            for path in sorted(root.rglob("*")):
                if path.is_symlink() or not path.is_file():
                    continue
                resolved = path.resolve()
                if not resolved.is_relative_to(root):
                    continue
                relative = resolved.relative_to(root).as_posix()
                if relative not in referenced and resolved.stat().st_mtime < cutoff:
                    orphans.append((relative, resolved))
        mode = "执行删除" if execute else "只读（加 --execute 才会删除）"
        self.stdout.write(f"私有目录：{root}；模式：{mode}")
        self.stdout.write(f"孤儿文件（未被附件表引用、超过 {max(min_age_hours, 24)} 小时）：{len(orphans)}")
        for relative, resolved in orphans:
            if execute:
                resolved.unlink()
                self.stdout.write(f"  已删除 {relative}")
            else:
                self.stdout.write(f"  {relative}")
        due = HealthAttachment.objects.filter(retention_review_on__lte=date.today()).select_related(
            "revision__record__pet").order_by("retention_review_on", "pk")
        self.stdout.write(f"到期复核（保留复核日期已到，不会自动删除）：{due.count()}")
        for item in due:
            self.stdout.write(f"  附件 #{item.pk} · {item.revision.record.pet.pet_code} · 复核日期 {item.retention_review_on}")
        pending = HealthFileCleanup.objects.filter(resolved=False)
        self.stdout.write(f"待清理登记（回滚后未能删除）：{pending.count()}")
        for item in pending:
            self.stdout.write(f"  {item.name}：{item.error}")
