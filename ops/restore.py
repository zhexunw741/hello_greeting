"""完整恢复：python -m ops.restore <备份目录> --database <目标库> --media-root <目录> --private-root <目录>

- 先全量校验 SHA256SUMS；不一致立即失败退出，不触碰目标。
- 目标 media/private 目录必须不存在（恢复正式站前先把现有目录改名移开）。
- 目标库必须不存在或为空；覆盖当前配置的业务库须同时给 --replace-database 与 --confirm-business <库名>。
- 恢复后核对迁移版本、再导出逐字节比对、逐个核对附件哈希；只做原样恢复，从不执行反向迁移。
"""
import argparse
import json
import os
import sys
import time

from .backup_lib import MySQL, ensure, restore_backup


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("backup")
    parser.add_argument("--database", required=True)
    parser.add_argument("--media-root", required=True)
    parser.add_argument("--private-root", required=True)
    parser.add_argument("--replace-database", action="store_true")
    parser.add_argument("--confirm-business", default="")
    args = parser.parse_args()
    sys.path.insert(0, os.getcwd())
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "hello_greeting.settings")
    import django
    django.setup()
    from django.conf import settings
    business = settings.DATABASES["default"]["NAME"]
    if args.database == business:
        ensure(args.replace_database and args.confirm_business == business,
               "恢复到当前配置的业务库须同时指定 --replace-database 与 --confirm-business <库名>")
    started = time.monotonic()
    meta = restore_backup(MySQL(settings.DATABASES["default"]), backup=args.backup, database=args.database,
                          media_root=args.media_root, private_root=args.private_root,
                          replace_database=args.replace_database)
    print(json.dumps({"restored": args.database, "latest_pet_migration": meta["latest_pet_migration"],
                      "media_files": meta["media"]["files"], "private_files": meta["private_media"]["files"],
                      "seconds": round(time.monotonic() - started, 1), "ok": True}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
