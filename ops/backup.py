"""每日完整备份。在项目目录运行：python -m ops.backup --out-root <备份根目录>

- 读取当前环境的 Django 配置（.env / systemd EnvironmentFile）决定库名、media、private_media。
- 每次在 <备份根目录>/<时间戳>/ 下生成：数据库导出、media、private_media、SHA256SUMS.txt、backup-meta.json。
- 结果写入 <备份根目录>/last-backup-status.json：开始时先写 running（替换掉上一次的结果），结束写 ok 或 failed，
  都带本次 started_at / finished_at；失败原因脱敏（不含密码）。状态文件经临时文件原子替换。
- 备份失败、或状态文件写不进去，退出码都非 0，由 systemd OnFailure 或计划任务把失败显示出来。
- 备份期间应停止写入：systemd 单元会先停网站、备份完再启动（见 deploy/hello-greeting-backup.service）。
"""
import argparse
import json
import os
import sys
from datetime import datetime
from pathlib import Path

from .backup_lib import MySQL, make_backup

STATUS = "last-backup-status.json"


def _now():
    return datetime.now().isoformat(timespec="seconds")


def _write_status(out_root, data):
    """原子写状态文件；写不进去时向 stderr 说明并返回 False（调用方据此以非零退出）。"""
    temp = out_root / f".{STATUS}.{os.getpid()}.tmp"
    try:
        out_root.mkdir(parents=True, exist_ok=True)
        temp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(temp, out_root / STATUS)
        return True
    except OSError as exc:
        print(f"备份状态文件写入失败（{type(exc).__name__}），本次结果不能视为成功：{out_root / STATUS}", file=sys.stderr)
        try:
            temp.unlink(missing_ok=True)
        except OSError:
            pass
        return False


def _describe(exc, db_settings):
    text = f"{type(exc).__name__}: {exc.code if isinstance(exc, SystemExit) else exc}"
    password = (db_settings or {}).get("PASSWORD")
    if password:
        text = text.replace(password, "***")
    return text[-500:]


def run(*, out_root, database, db_settings, media_root, private_root):
    out_root = Path(out_root)
    started = _now()
    target = out_root / datetime.now().strftime("%Y%m%d-%H%M%S")
    status_ok = _write_status(out_root, {"result": "running", "backup": target.name, "started_at": started})
    try:
        meta = make_backup(MySQL(db_settings), database=database, media_root=media_root, private_root=private_root,
                           out=target)
    except (SystemExit, OSError) as exc:
        error = _describe(exc, db_settings)
        _write_status(out_root, {"result": "failed", "backup": target.name, "started_at": started,
                                 "finished_at": _now(), "error": error})
        print(f"备份失败：{error}", file=sys.stderr)
        return 1
    status_ok = _write_status(out_root, {
        "result": "ok", "backup": target.name, "started_at": started, "finished_at": _now(),
        "latest_pet_migration": meta["latest_pet_migration"], "manifest_entries": meta["manifest_entries"],
        "media_files": meta["media"]["files"], "private_files": meta["private_media"]["files"],
        "private_status": meta["private_media"]["status"]}) and status_ok
    if not status_ok:
        return 2
    print(f"备份完成：{target}")
    return 0


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out-root", required=True)
    args = parser.parse_args()
    out_root = Path(args.out_root)
    sys.path.insert(0, os.getcwd())
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "hello_greeting.settings")
    started = _now()
    try:
        import django
        django.setup()
        from django.conf import settings
        db = settings.DATABASES["default"]
    except Exception as exc:  # 配置或依赖问题：同样要把上一次的 ok 换成本次失败
        error = _describe(exc, {})
        _write_status(out_root, {"result": "failed", "backup": "", "started_at": started, "finished_at": _now(),
                                 "error": f"加载配置失败：{error}"})
        print(f"备份失败：加载配置失败：{error}", file=sys.stderr)
        return 1
    return run(out_root=args.out_root, database=db["NAME"], db_settings=db, media_root=settings.MEDIA_ROOT,
               private_root=settings.PRIVATE_MEDIA_ROOT)


if __name__ == "__main__":
    sys.exit(main())
