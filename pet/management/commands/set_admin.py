from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "授予或取消已有账号的后台管理资格（is_staff），不创建账号、不修改密码。"

    def add_arguments(self, parser):
        parser.add_argument("username", help="已注册的用户名")
        parser.add_argument("--revoke", action="store_true", help="取消管理员资格")
        parser.add_argument("--superuser", action="store_true",
                            help="同时设为超级管理员（可任免其他管理员）")

    def handle(self, username, revoke, superuser, **options):
        try:
            user = get_user_model().objects.get(username=username)
        except get_user_model().DoesNotExist:
            raise CommandError(f"用户不存在：{username}")
        if revoke:
            if user.is_superuser and not get_user_model().objects.filter(
                    is_superuser=True, is_active=True).exclude(pk=user.pk).exists():
                raise CommandError("不能取消唯一一个可用超级管理员的资格")
            user.is_staff = user.is_superuser = False
        else:
            user.is_staff = True
            user.is_superuser = user.is_superuser or superuser
        user.save(update_fields=["is_staff", "is_superuser"])
        role = "普通用户" if revoke else ("超级管理员" if user.is_superuser else "管理员")
        self.stdout.write(self.style.SUCCESS(f"{user.username} 现在是{role}"))
