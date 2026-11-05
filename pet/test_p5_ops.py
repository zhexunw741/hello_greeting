"""P5 运维脚本（ops/）：MySQL 工具路径解析、备份清单校验、目录边界、保留策略与失败状态。不连接业务库。"""
import json
import os
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from django.conf import settings
from django.test import SimpleTestCase

from ops import backup_lib, prune


class MySQLBinTests(SimpleTestCase):
    def test_explicit_directory_wins(self):
        with tempfile.TemporaryDirectory() as folder:
            tool = Path(folder) / ("mysqldump.exe" if os.name == "nt" else "mysqldump")
            tool.write_bytes(b"")
            with patch.dict(os.environ, {"MYSQL_BIN_DIR": folder}):
                self.assertEqual(backup_lib.mysql_tool("mysqldump"), str(tool))

    def test_falls_back_to_path(self):
        with patch.dict(os.environ, {"MYSQL_BIN_DIR": ""}), patch("ops.backup_lib.shutil.which",
                                                                return_value="/usr/bin/mysqldump"):
            self.assertEqual(backup_lib.mysql_tool("mysqldump"), "/usr/bin/mysqldump")

    def test_missing_tool_is_a_clear_error(self):
        with patch.dict(os.environ, {"MYSQL_BIN_DIR": ""}), patch("ops.backup_lib.shutil.which", return_value=None):
            with self.assertRaises(SystemExit) as caught:
                backup_lib.mysql_tool("mysqldump")
        self.assertIn("MYSQL_BIN_DIR", str(caught.exception.code))

    def test_password_only_in_environment(self):
        client = backup_lib.MySQL({"PASSWORD": "s3cret-pw", "HOST": "", "PORT": "", "USER": "u"})
        self.assertEqual(client.env["MYSQL_PWD"], "s3cret-pw")
        self.assertNotIn("s3cret-pw", " ".join(client.conn))


class ManifestAndBoundaryTests(SimpleTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def make_backup_dir(self):
        out = self.root / "b"
        (out / "media").mkdir(parents=True)
        (out / "private_media" / "health").mkdir(parents=True)
        (out / "db.sql").write_text("dump", encoding="utf-8")
        (out / "media" / "a.jpg").write_bytes(b"jpg")
        (out / "private_media" / "health" / "r.pdf").write_bytes(b"pdf")
        backup_lib.write_manifest(out, "db.sql", ["media", "private_media"])
        return out

    def test_manifest_detects_changed_missing_and_extra_files(self):
        out = self.make_backup_dir()
        backup_lib.verify_manifest(out, ["media", "private_media"])
        (out / "private_media" / "health" / "r.pdf").write_bytes(b"pdf!")
        with self.assertRaises(backup_lib.CheckFailed):
            backup_lib.verify_manifest(out, ["media", "private_media"])
        (out / "private_media" / "health" / "r.pdf").write_bytes(b"pdf")
        (out / "media" / "extra.jpg").write_bytes(b"x")
        with self.assertRaises(backup_lib.CheckFailed):
            backup_lib.verify_manifest(out, ["media", "private_media"])

    def test_copy_tree_refuses_nested_and_existing_targets(self):
        source = self.root / "src"
        source.mkdir()
        with self.assertRaises(backup_lib.CheckFailed):
            backup_lib.copy_tree(source, source / "inside", "x")
        existing = self.root / "dst"
        existing.mkdir()
        with self.assertRaises(backup_lib.CheckFailed):
            backup_lib.copy_tree(source, existing, "x")

    def test_absent_source_is_recorded_not_assumed(self):
        result = backup_lib.copy_tree(self.root / "missing", self.root / "copy", "private_media")
        self.assertEqual(result["status"], "absent")
        self.assertEqual(result["files"], 0)
        self.assertTrue((self.root / "copy").is_dir())


class StatusFileTests(SimpleTestCase):
    def test_failure_is_written_to_status_file_and_exit_code_nonzero(self):
        from ops import backup
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with patch("ops.backup.make_backup", side_effect=backup_lib.CheckFailed("哈希不一致 x")):
                code = backup.run(out_root=root, database="db", db_settings={}, media_root=root / "m",
                                  private_root=root / "p")
            status = json.loads((root / backup.STATUS).read_text(encoding="utf-8"))
        self.assertNotEqual(code, 0)
        self.assertEqual(status["result"], "failed")
        self.assertIn("哈希不一致", status["error"])
        self.assertNotIn("PASSWORD", json.dumps(status))

    def run_with_old_ok(self, root, side_effect, db_settings=None):
        from ops import backup
        (root / backup.STATUS).write_text(json.dumps({"result": "ok", "backup": "20261001-030000",
                                                      "time": "2026-10-01T03:30:00"}), encoding="utf-8")
        with patch("ops.backup.make_backup", side_effect=side_effect):
            code = backup.run(out_root=root, database="db", db_settings=db_settings or {}, media_root=root / "m",
                              private_root=root / "p")
        return code, json.loads((root / backup.STATUS).read_text(encoding="utf-8"))

    def test_permission_error_replaces_old_ok_with_failed(self):
        with tempfile.TemporaryDirectory() as folder:
            code, status = self.run_with_old_ok(Path(folder), PermissionError(13, "拒绝访问", "media/a.jpg"))
        self.assertNotEqual(code, 0)
        self.assertEqual(status["result"], "failed")
        self.assertIn("PermissionError", status["error"])
        self.assertNotEqual(status["backup"], "20261001-030000")
        self.assertTrue(status["started_at"] and status["finished_at"])
        self.assertLessEqual(status["started_at"], status["finished_at"])

    def test_disk_write_error_is_recorded_as_failed(self):
        import errno
        with tempfile.TemporaryDirectory() as folder:
            code, status = self.run_with_old_ok(Path(folder), OSError(errno.ENOSPC, "磁盘空间不足"))
        self.assertNotEqual(code, 0)
        self.assertEqual(status["result"], "failed")
        self.assertIn("磁盘空间不足", status["error"])

    def test_status_shows_running_while_backup_is_in_progress(self):
        from ops import backup
        seen = {}

        def look(*args, **kwargs):
            seen.update(json.loads((Path(kwargs["out"]).parent / backup.STATUS).read_text(encoding="utf-8")))
            raise backup_lib.CheckFailed("停在这里")

        with tempfile.TemporaryDirectory() as folder:
            self.run_with_old_ok(Path(folder), look)
        self.assertEqual(seen["result"], "running")
        self.assertIn("started_at", seen)

    def test_password_is_masked_in_error(self):
        with tempfile.TemporaryDirectory() as folder:
            _, status = self.run_with_old_ok(Path(folder), OSError("连接失败 s3cret-pw"), {"PASSWORD": "s3cret-pw"})
        self.assertNotIn("s3cret-pw", json.dumps(status, ensure_ascii=False))

    def test_unwritable_status_file_fails_loudly_even_if_backup_succeeded(self):
        from contextlib import redirect_stderr
        from io import StringIO
        from ops import backup
        meta = {"latest_pet_migration": "0014", "manifest_entries": 1, "media": {"files": 0},
                "private_media": {"files": 0, "status": "absent"}}
        err = StringIO()
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with patch("ops.backup.make_backup", return_value=meta), \
                    patch("ops.backup.os.replace", side_effect=PermissionError(13, "拒绝访问")), redirect_stderr(err):
                code = backup.run(out_root=root, database="db", db_settings={}, media_root=root / "m",
                                  private_root=root / "p")
            leftovers = [p.name for p in root.iterdir() if p.name.endswith(".tmp")]
        self.assertNotEqual(code, 0)
        self.assertIn("状态文件", err.getvalue())
        self.assertEqual(leftovers, [])

    def test_setup_failure_before_backup_also_replaces_old_ok(self):
        from django.core.exceptions import ImproperlyConfigured
        from ops import backup
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / backup.STATUS).write_text(json.dumps({"result": "ok", "backup": "20261001-030000"}),
                                              encoding="utf-8")
            with patch("sys.argv", ["backup", "--out-root", str(root)]), \
                    patch("django.setup", side_effect=ImproperlyConfigured("生产环境需设置 DJANGO_SECRET_KEY")):
                code = backup.main()
            status = json.loads((root / backup.STATUS).read_text(encoding="utf-8"))
        self.assertNotEqual(code, 0)
        self.assertEqual(status["result"], "failed")
        self.assertIn("ImproperlyConfigured", status["error"])

    def test_success_writes_status_atomically_without_temp_files(self):
        from ops import backup
        meta = {"latest_pet_migration": "0014", "manifest_entries": 3, "media": {"files": 1},
                "private_media": {"files": 1, "status": "copied"}}
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with patch("ops.backup.make_backup", return_value=meta):
                code = backup.run(out_root=root, database="db", db_settings={}, media_root=root / "m",
                                  private_root=root / "p")
            status = json.loads((root / backup.STATUS).read_text(encoding="utf-8"))
            names = [p.name for p in root.iterdir()]
        self.assertEqual(code, 0)
        self.assertEqual(status["result"], "ok")
        self.assertTrue(status["started_at"] <= status["finished_at"])
        self.assertEqual(names, [backup.STATUS])


class PruneTests(SimpleTestCase):
    def stamps(self, days):
        start = datetime(2026, 11, 30, 2, 0)
        return [start - timedelta(days=d) for d in days]

    def test_keeps_7_daily_and_4_weekly(self):
        backups = self.stamps(range(0, 60))
        keep = prune.plan(backups, daily=7, weekly=4)
        kept = sorted(keep, reverse=True)
        self.assertEqual(kept[:7], backups[:7])
        older = [b for b in kept if b < backups[6]]
        self.assertLessEqual(len(older), 4)
        # 2026-11-30 是周一：每周保留最新一份 → 第 49 周 day0、第 48 周 day1、第 47 周 day8、第 46 周 day15
        self.assertEqual(older, [backups[8], backups[15]])
        self.assertIn(backups[0], keep)

    def test_newest_backup_is_never_deleted(self):
        self.assertEqual(prune.plan(self.stamps([0]), daily=0, weekly=0), set(self.stamps([0])))

    def test_dry_run_deletes_nothing_and_only_touches_backup_dirs(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for d in range(10):
                stamp = (datetime(2026, 11, 30) - timedelta(days=d)).strftime("%Y%m%d-%H%M%S")
                (root / stamp).mkdir()
                (root / stamp / backup_lib.META).write_text("{}", encoding="utf-8")
            (root / "notes").mkdir()
            (root / "20260101-000000").mkdir()  # 没有元数据：不是完整备份，不动
            planned = prune.run(root, daily=3, weekly=1, execute=False)
            self.assertEqual(len(list(root.iterdir())), 12)
            self.assertTrue(planned)
            prune.run(root, daily=3, weekly=1, execute=True)
            names = {p.name for p in root.iterdir()}
        self.assertIn("notes", names)
        self.assertIn("20260101-000000", names)
        self.assertEqual(len(names), 5)  # notes + 无元数据目录 + 最近 3 份（本周最新一份已在其中）
