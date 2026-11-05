"""一致备份与恢复的公共函数（P5：由 P4 演练脚本整理而来，Windows 与 Linux 通用）。

备份 = 数据库导出 + media + private_media 复制 + SHA256SUMS + backup-meta.json。
- MySQL 客户端工具按 MYSQL_BIN_DIR → PATH 查找，不再固定 Windows 安装路径。
- 密码只经 MYSQL_PWD 环境变量传给子进程，不出现在命令行参数、日志或报告中。
- 任何校验不一致都抛出 CheckFailed（非零退出码），不会只输出 false 后继续。
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

DUMP_FLAGS = ["--single-transaction", "--routines", "--triggers", "--no-tablespaces", "--skip-dump-date",
              "--default-character-set=utf8mb4"]
MANIFEST = "SHA256SUMS.txt"
META = "backup-meta.json"
FOLDERS = ["media", "private_media"]
_IDENTIFIER = re.compile(r"^[A-Za-z0-9_]{1,64}$")


class CheckFailed(SystemExit):
    def __init__(self, message):
        super().__init__(f"校验失败：{message}")


def ensure(condition, message):
    if not condition:
        raise CheckFailed(message)


def mysql_tool(name):
    """MYSQL_BIN_DIR 指定目录优先，其次 PATH；都找不到时给出明确提示。"""
    folder = os.environ.get("MYSQL_BIN_DIR", "").strip()
    if folder:
        for candidate in (Path(folder) / f"{name}.exe", Path(folder) / name):
            if candidate.is_file():
                return str(candidate)
    found = shutil.which(name)
    if found:
        return found
    raise SystemExit(f"找不到 {name}：请安装 MySQL 客户端，或用 MYSQL_BIN_DIR 指向其所在目录")


def database_name(name):
    ensure(bool(_IDENTIFIER.match(name or "")), f"库名只能包含字母、数字和下划线：{name!r}")
    return name


class MySQL:
    def __init__(self, db_settings):
        self.env = {**os.environ, "MYSQL_PWD": db_settings.get("PASSWORD") or ""}
        self.conn = ["--host", db_settings.get("HOST") or "127.0.0.1", "--port", str(db_settings.get("PORT") or 3306),
                     "--user", db_settings.get("USER") or ""]

    def run(self, args, stdin=None):
        done = subprocess.run(args, env=self.env, stdin=stdin, capture_output=True)
        if done.returncode:
            raise SystemExit(f"命令失败（退出码 {done.returncode}）：{Path(args[0]).name} …\n"
                             + done.stderr.decode("utf-8", "replace")[-800:])
        return done.stdout.decode("utf-8", "replace")

    def query(self, sql, database=None):
        return self.run([mysql_tool("mysql"), *self.conn, "-N", "-B",
                         *([database_name(database)] if database else []), "-e", sql])

    def exists(self, database):
        return bool(self.query("SELECT SCHEMA_NAME FROM information_schema.SCHEMATA "
                               f"WHERE SCHEMA_NAME='{database_name(database)}'").strip())

    def table_count(self, database):
        return int(self.query("SELECT COUNT(*) FROM information_schema.TABLES "
                              f"WHERE TABLE_SCHEMA='{database_name(database)}'"))

    def charset(self, database):
        return self.query("SELECT DEFAULT_CHARACTER_SET_NAME, DEFAULT_COLLATION_NAME FROM information_schema.SCHEMATA "
                          f"WHERE SCHEMA_NAME='{database_name(database)}'").split()

    def latest_pet_migration(self, database):
        return self.query("SELECT name FROM django_migrations WHERE app='pet' ORDER BY id DESC LIMIT 1",
                          database).strip()

    def dump_flags(self):
        """MySQL 的 mysqldump 需要 --set-gtid-purged=OFF；MariaDB 版本没有这个选项。"""
        version = self.run([mysql_tool("mysqldump"), "--version"])
        return DUMP_FLAGS + ([] if "MariaDB" in version else ["--set-gtid-purged=OFF"])

    def dump(self, database, target):
        self.run([mysql_tool("mysqldump"), *self.conn, *self.dump_flags(), f"--result-file={target}",
                  database_name(database)])

    def load(self, database, dump):
        with open(dump, "rb") as handle:
            self.run([mysql_tool("mysql"), *self.conn, "--default-character-set=utf8mb4", database_name(database)],
                     stdin=handle)


def sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def dump_body_sha256(path):
    """去掉 “--” 注释行（含主机名、库名）后的导出内容哈希，用于比较两个库的数据是否逐字节一致。"""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for line in handle:
            if not line.startswith(b"--"):
                digest.update(line)
    return digest.hexdigest()


def _separate(a, b, label):
    a, b = Path(a).resolve(), Path(b).resolve()
    ensure(a != b and a not in b.parents and b not in a.parents, f"{label} 源目录与目标目录互相包含：{a} / {b}")


def copy_tree(source, target, label):
    """严格复制目录：源与目标互不包含、目标不得已存在、拒绝符号链接；源不存在时建空目录并如实记录。"""
    source, target = Path(source).resolve(), Path(target).resolve()
    _separate(source, target, label)
    ensure(not target.exists(), f"{label} 目标目录已存在：{target}")
    if not source.exists():
        target.mkdir(parents=True)
        return {"source": str(source), "status": "absent", "files": 0}
    for path in source.rglob("*"):
        ensure(not path.is_symlink(), f"{label} 含符号链接，拒绝备份：{path}")
    shutil.copytree(source, target)
    return {"source": str(source), "status": "copied", "files": sum(1 for p in target.rglob("*") if p.is_file())}


def write_manifest(out, dump_name, folders):
    out = Path(out)
    lines = [f"{sha256(out / dump_name)}  {dump_name}"]
    for folder in folders:
        lines += [f"{sha256(p)}  {p.relative_to(out).as_posix()}" for p in sorted((out / folder).rglob("*"))
                  if p.is_file()]
    (out / MANIFEST).write_text("\n".join(lines) + "\n", encoding="utf-8")
    return len(lines)


def verify_manifest(out, folders):
    """重算每个文件的哈希；缺失、多出或不一致都失败。返回 {相对路径: 哈希}。"""
    out = Path(out)
    expected = {}
    for line in (out / MANIFEST).read_text(encoding="utf-8").splitlines():
        digest, name = line.split("  ", 1)
        expected[name] = digest
    present = {p.relative_to(out).as_posix() for folder in folders for p in (out / folder).rglob("*") if p.is_file()}
    listed = {name for name in expected if name.split("/", 1)[0] in folders}
    ensure(present == listed, f"文件清单与目录不符：多出 {sorted(present - listed)[:5]}，缺少 {sorted(listed - present)[:5]}")
    for name, digest in expected.items():
        ensure((out / name).is_file(), f"缺少备份文件 {name}")
        ensure(sha256(out / name) == digest, f"哈希不一致 {name}")
    return expected


def make_backup(mysql, *, database, media_root, private_root, out):
    """一致备份：导出 → 复制 media 与 private_media → 清单 → 元数据 → 立即复核清单。调用方应先停止业务写入。"""
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    _separate(out, media_root, "media")
    _separate(out, private_root, "private_media")
    dump_name = f"{database_name(database)}.sql"
    ensure(not (out / dump_name).exists() and not (out / MANIFEST).exists(), f"备份目录已有备份：{out}")
    mysql.dump(database, out / dump_name)
    media = copy_tree(media_root, out / "media", "media")
    private = copy_tree(private_root, out / "private_media", "private_media")
    entries = write_manifest(out, dump_name, FOLDERS)
    verify_manifest(out, FOLDERS)
    meta = {"database": database, "dump": dump_name, "dump_body_sha256": dump_body_sha256(out / dump_name),
            "latest_pet_migration": mysql.latest_pet_migration(database), "charset": mysql.charset(database),
            "media": media, "private_media": private,
            "manifest_entries": entries}
    (out / META).write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    return meta


def restore_backup(mysql, *, backup, database, media_root, private_root, replace_database=False):
    """从备份恢复到目标库与目标目录：先全量校验清单；目标目录必须不存在；目标库必须不存在或为空，
    除非显式 replace_database。恢复后再导出比对数据并核对迁移版本。只做原样恢复，从不执行反向迁移。"""
    backup = Path(backup)
    meta = json.loads((backup / META).read_text(encoding="utf-8"))
    verify_manifest(backup, FOLDERS)
    database_name(database)
    for label, target in (("media", media_root), ("private_media", private_root)):
        ensure(not Path(target).exists(), f"{label} 恢复目标已存在，请先移开：{target}")
    if mysql.exists(database):
        ensure(replace_database or mysql.table_count(database) == 0, f"目标库 {database} 非空；确需覆盖请显式指定")
        mysql.query(f"DROP DATABASE `{database}`")
    charset, collation = meta.get("charset") or ["utf8mb4", "utf8mb4_0900_ai_ci"]
    mysql.query(f"CREATE DATABASE `{database}` CHARACTER SET {charset} COLLATE {collation}")
    mysql.load(database, backup / meta["dump"])
    ensure(mysql.latest_pet_migration(database) == meta["latest_pet_migration"],
           f"恢复后迁移版本 {mysql.latest_pet_migration(database)} ≠ 备份时 {meta['latest_pet_migration']}")
    check = backup / f"restored-{database}.sql"
    try:
        mysql.dump(database, check)
        ensure(dump_body_sha256(check) == meta["dump_body_sha256"], "恢复库再导出与备份导出不一致")
    finally:
        check.unlink(missing_ok=True)
    for folder, target in (("media", media_root), ("private_media", private_root)):
        shutil.copytree(backup / folder, target)
        source = sorted(p.relative_to(backup / folder).as_posix() for p in (backup / folder).rglob("*") if p.is_file())
        copied = sorted(p.relative_to(target).as_posix() for p in Path(target).rglob("*") if p.is_file())
        ensure(source == copied, f"{folder} 恢复后文件列表不一致")
        for name in copied:
            ensure(sha256(Path(target) / name) == sha256(backup / folder / name), f"{folder}/{name} 恢复后哈希不一致")
    return meta
