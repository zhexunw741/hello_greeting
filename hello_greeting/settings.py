"""Windows 学习环境与 Linux 部署共用的 Django 配置。"""
from pathlib import Path
import os
from django.core.exceptions import ImproperlyConfigured
from .environment import load_local_environment

BASE_DIR = Path(__file__).resolve().parent.parent
load_local_environment(BASE_DIR / ".env")
DEBUG = os.environ.get("DJANGO_DEBUG", "true").lower() in {"1", "true", "yes"}
SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "django-insecure-local-learning-only")
if not DEBUG and (len(SECRET_KEY) < 50 or SECRET_KEY.startswith("django-insecure-")):
    raise ImproperlyConfigured("生产环境需设置至少 50 字符的 DJANGO_SECRET_KEY")
ALLOWED_HOSTS = [x.strip() for x in os.environ.get(
    "DJANGO_ALLOWED_HOSTS", "127.0.0.1,localhost").split(",") if x.strip()]
if not DEBUG and (not ALLOWED_HOSTS or "*" in ALLOWED_HOSTS):
    raise ImproperlyConfigured("生产环境需配置实际域名，不能使用 *")

INSTALLED_APPS = [
    "django.contrib.admin", "django.contrib.auth", "django.contrib.contenttypes",
    "django.contrib.sessions", "django.contrib.messages", "django.contrib.staticfiles",
    "pet.apps.PetConfig",
]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "pet.throttle.LoginThrottleMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]
ROOT_URLCONF = "hello_greeting.urls"
TEMPLATES = [{
    "BACKEND": "django.template.backends.django.DjangoTemplates",
    "DIRS": [BASE_DIR / "templates"], "APP_DIRS": True,
    "OPTIONS": {"context_processors": [
        "django.template.context_processors.request",
        "django.contrib.auth.context_processors.auth",
        "django.contrib.messages.context_processors.messages",
        "pet.context_processors.test_site",
    ]},
}]
WSGI_APPLICATION = "hello_greeting.wsgi.application"
ASGI_APPLICATION = "hello_greeting.asgi.application"

DATABASES = {"default": {
    "ENGINE": "django.db.backends.mysql",
    "NAME": os.environ.get("DB_NAME", "hello_greeting_db"),
    "USER": os.environ.get("DB_USER", "hello_greeting"),
    "PASSWORD": os.environ.get("DB_PASSWORD", ""),
    "HOST": os.environ.get("DB_HOST", "127.0.0.1"),
    "PORT": os.environ.get("DB_PORT", "3306"),
    "OPTIONS": {"charset": "utf8mb4", "init_command": "SET sql_mode='STRICT_TRANS_TABLES'"},
}}
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]
LANGUAGE_CODE = "zh-hans"
# 负责人 2026-11-04 决定统一为首尔时间：与 Windows 主机（UTC+9）及业务库已有时间一致；Linux 上 Django 也按此时区记录。
TIME_ZONE = "Asia/Seoul"
USE_I18N = True
USE_TZ = False  # 沿用已有无时区时间，避免改变现有数据解释。
STATIC_URL = "/static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"
MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"
# P4 私有健康附件：不在 MEDIA_ROOT/STATIC_ROOT 内，Web 服务器不映射，只能经 Django 权限视图下载。
PRIVATE_MEDIA_ROOT = Path(os.environ.get("PRIVATE_MEDIA_ROOT", BASE_DIR / "private_media"))
HEALTH_MAX_FILES = 5
HEALTH_MAX_FILE_BYTES = 10 * 1024 * 1024
HEALTH_MAX_REQUEST_BYTES = 55 * 1024 * 1024  # 与 deploy/nginx.conf 的 client_max_body_size 55m 一致
HEALTH_MAX_IMAGE_PIXELS = 25_000_000
HEALTH_RETENTION_REVIEW_DAYS = 365
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
AUTH_USER_MODEL = "pet.Userinfo"
LOGIN_URL = "pet:login"
LOGIN_REDIRECT_URL = "pet:home"
LOGOUT_REDIRECT_URL = "pet:home"
CSRF_TRUSTED_ORIGINS = [x.strip() for x in os.environ.get(
    "DJANGO_CSRF_TRUSTED_ORIGINS", "").split(",") if x.strip()]
# P5 登录尝试限制：15 分钟内同一账号或同一客户端地址失败 10 次后返回 429，窗口结束自动恢复。
LOGIN_THROTTLE_LIMIT = 10
LOGIN_THROTTLE_WINDOW = 15 * 60
# 只有来自这些地址（本机 Nginx）的请求才信任 X-Real-IP；默认不信任任何转发头。
TRUSTED_PROXY_IPS = [x.strip() for x in os.environ.get("DJANGO_TRUSTED_PROXY_IPS", "").split(",") if x.strip()]
# 受邀测试站：顶部显示测试环境说明，允许 seed_test_site 生成合成资料。业务站保持关闭。
TEST_SITE = os.environ.get("HG_TEST_SITE", "false").lower() in {"1", "true", "yes"}
TEST_SITE_LABEL = "测试环境：页面资料均为合成示例，提交的申请仅用于体验，不提供真实领养。"
# 健康检查给本机探活用，不跳转 HTTPS。
SECURE_REDIRECT_EXEMPT = [r"^healthz/$"]
# 日志只写标准输出（由 uWSGI/systemd 收集）；不记录表单正文、密码、Cookie 或附件内容。
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"plain": {"format": "%(asctime)s %(levelname)s %(name)s %(message)s"}},
    "handlers": {"console": {"class": "logging.StreamHandler", "formatter": "plain"}},
    "root": {"handlers": ["console"], "level": "WARNING"},
    "loggers": {
        "django.request": {"handlers": ["console"], "level": "WARNING", "propagate": False},
        "django.security": {"handlers": ["console"], "level": "WARNING", "propagate": False},
    },
}
# 本地 HTTP 检查开关（DJANGO_HTTPS=false）：只允许本机或局域网 IP 访问；ALLOWED_HOSTS 含域名时拒绝启动，
# 受邀测试站与正式站必须走 HTTPS，不能用这个开关省掉安全配置。
HTTPS = os.environ.get("DJANGO_HTTPS", "true").lower() not in {"0", "false", "no"}


def _local_address(host):
    import ipaddress
    if host == "localhost":
        return True
    try:
        address = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return False
    return address.is_loopback or address.is_private


if not DEBUG and not HTTPS:
    _domains = [host for host in ALLOWED_HOSTS if not _local_address(host)]
    if _domains:
        raise ImproperlyConfigured(f"DJANGO_HTTPS=false 只用于本机/局域网 HTTP 检查，ALLOWED_HOSTS 不能含域名：{_domains}")
if not DEBUG:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
if not DEBUG and HTTPS:
    SECURE_SSL_REDIRECT = True
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_HSTS_SECONDS = 3600
    SECURE_HSTS_INCLUDE_SUBDOMAINS = False
    SECURE_HSTS_PRELOAD = False
