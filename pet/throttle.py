"""P5 登录尝试限制：账号与客户端地址分别计数，固定时间窗内失败达到上限后返回 429，窗口结束自动恢复。

- 计数存在数据库（LoginThrottle），多个 uWSGI worker 看到同一份状态。
- 客户端地址只在请求来自可信反向代理（TRUSTED_PROXY_IPS）时才取 X-Real-IP，否则用 REMOTE_ADDR，
  直接伪造的转发头不起作用。
- 登录成功只清除该账号的计数；地址计数保留到窗口结束，避免用一个有效账号洗掉扫描痕迹。
"""
import hashlib
import hmac
import math
from datetime import timedelta

from django.conf import settings
from django.contrib.auth.signals import user_logged_in, user_login_failed
from django.db import IntegrityError, OperationalError, transaction
from django.db.models import F
from django.dispatch import receiver
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone

from .models import LoginThrottle


def _key(scope, value):
    return hmac.new(settings.SECRET_KEY.encode(), f"{scope}:{value}".encode(), hashlib.sha256).hexdigest()


def normalize_username(username):
    return (username or "").strip().lower()


def client_address(request):
    remote = request.META.get("REMOTE_ADDR", "")
    if remote in settings.TRUSTED_PROXY_IPS:
        real = request.META.get("HTTP_X_REAL_IP", "").strip()
        if real:
            return real
    return remote


def _window():
    return timedelta(seconds=settings.LOGIN_THROTTLE_WINDOW)


def record_failure(scope, value):
    """计一次失败。并发时靠唯一约束 + 行锁保证不丢计数；MySQL 死锁时重试。"""
    key, now = _key(scope, value), timezone.now()
    for attempt in range(3):
        try:
            try:
                with transaction.atomic():
                    LoginThrottle.objects.create(scope=scope, key=key, window_start=now, failures=1)
                return
            except IntegrityError:
                pass
            with transaction.atomic():
                row = LoginThrottle.objects.select_for_update().get(scope=scope, key=key)
                if now - row.window_start >= _window():
                    row.window_start, row.failures = now, 1
                    row.save(update_fields=["window_start", "failures"])
                else:
                    LoginThrottle.objects.filter(pk=row.pk).update(failures=F("failures") + 1)
            return
        except OperationalError:
            if attempt == 2:
                raise


def blocked_seconds(scope, value):
    row = LoginThrottle.objects.filter(scope=scope, key=_key(scope, value)).first()
    if row is None or row.failures < settings.LOGIN_THROTTLE_LIMIT:
        return 0
    remaining = (row.window_start + _window() - timezone.now()).total_seconds()
    return max(0, math.ceil(remaining))


def blocked_for(request, username):
    waits = [blocked_seconds("address", client_address(request))]
    if normalize_username(username):
        waits.append(blocked_seconds("account", normalize_username(username)))
    return max(waits)


@receiver(user_login_failed)
def _on_login_failed(sender, credentials, request=None, **kwargs):
    username = normalize_username(credentials.get("username"))
    if username:
        record_failure("account", username)
    if request is not None:
        record_failure("address", client_address(request))


@receiver(user_logged_in)
def _on_logged_in(sender, request, user, **kwargs):
    LoginThrottle.objects.filter(scope="account", key=_key("account", normalize_username(user.get_username()))).delete()


class LoginThrottleMiddleware:
    """拦截网站登录与 Django admin 登录的 POST；GET 登录页从不拦截。"""

    def __init__(self, get_response):
        self.get_response = get_response
        self._paths = None

    def __call__(self, request):
        if request.method == "POST":
            if self._paths is None:
                self._paths = {reverse("pet:login"), reverse("admin:login")}
            if request.path in self._paths:
                wait = blocked_for(request, request.POST.get("username", ""))
                if wait:
                    response = render(request, "throttled.html", {"minutes": max(1, math.ceil(wait / 60))},
                                      status=429)
                    response["Retry-After"] = str(wait)
                    return response
        return self.get_response(request)
