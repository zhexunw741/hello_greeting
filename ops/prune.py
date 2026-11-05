"""备份保留：python -m ops.prune --out-root <备份根目录> [--daily 7] [--weekly 4] [--execute]

默认只列出将删除的目录（dry-run），加 --execute 才删除。只处理名为 YYYYMMDD-HHMMSS 且含 backup-meta.json
的完整备份目录；最新一份永远保留。保留规则：最近 N 个日期各保留当天最新一份，最近 M 个 ISO 周各保留当周最新一份。
这是受邀测试期的初始策略；真实资料的保留期限另行确认。
"""
import argparse
import shutil
import sys
from datetime import datetime
from pathlib import Path

from .backup_lib import META

STAMP = "%Y%m%d-%H%M%S"


def plan(stamps, *, daily, weekly):
    """返回应保留的时间戳集合。"""
    ordered = sorted(set(stamps), reverse=True)
    keep = set(ordered[:1])
    days, weeks = {}, {}
    for stamp in ordered:
        days.setdefault(stamp.date(), stamp)
        weeks.setdefault(stamp.isocalendar()[:2], stamp)
    keep.update(list(days.values())[:daily])
    keep.update(list(weeks.values())[:weekly])
    return keep


def _backups(root):
    found = {}
    for path in Path(root).iterdir():
        if not path.is_dir() or not (path / META).is_file():
            continue
        try:
            found[datetime.strptime(path.name, STAMP)] = path
        except ValueError:
            continue
    return found


def run(root, *, daily, weekly, execute):
    found = _backups(root)
    keep = plan(found, daily=daily, weekly=weekly)
    doomed = sorted((path for stamp, path in found.items() if stamp not in keep), key=lambda p: p.name)
    for path in doomed:
        print(("删除 " if execute else "将删除（dry-run）") + path.name)
        if execute:
            shutil.rmtree(path)
    print(f"保留 {len(keep)} 份，{'已删除' if execute else '将删除'} {len(doomed)} 份")
    return [p.name for p in doomed]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out-root", required=True)
    parser.add_argument("--daily", type=int, default=7)
    parser.add_argument("--weekly", type=int, default=4)
    parser.add_argument("--execute", action="store_true")
    args = parser.parse_args()
    run(args.out_root, daily=args.daily, weekly=args.weekly, execute=args.execute)
    return 0


if __name__ == "__main__":
    sys.exit(main())
