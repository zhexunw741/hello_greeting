"""读取本地 KEY=VALUE 配置；部署环境变量的优先级高于 .env。"""
import os
import re

from django.core.exceptions import ImproperlyConfigured


def load_local_environment(path, environ=None):
    environ = os.environ if environ is None else environ
    if not path.is_file():
        return
    for number, raw in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        name, separator, value = line.partition("=")
        name, value = name.strip(), value.strip()
        if not separator or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
            raise ImproperlyConfigured(f".env 第 {number} 行应为 KEY=VALUE")
        if value.startswith(("'", '"')):
            if len(value) < 2 or value[-1] != value[0]:
                raise ImproperlyConfigured(f".env 第 {number} 行的引号未闭合")
            value = value[1:-1]
        else:
            value = value.split(" #", 1)[0].rstrip()
        environ.setdefault(name, value)
