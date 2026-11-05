"""在独立的随机 MySQL 测试库中运行全部测试，结束后由 Django 清理。"""
from copy import deepcopy
from uuid import uuid4
from .test_settings import *
from . import settings as project_settings

DATABASES = deepcopy(project_settings.DATABASES)
DATABASES["default"]["TEST"] = {"NAME": "test_hello_greeting_" + uuid4().hex[:12]}
