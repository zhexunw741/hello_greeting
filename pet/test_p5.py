"""P5：登录尝试限制、健康检查、测试站标识与合成资料、错误页与日志配置。"""
import json
import tempfile
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management import CommandError, call_command
from django.db import DatabaseError
from django.template.loader import render_to_string
from django.test import TestCase, TransactionTestCase, override_settings, skipUnlessDBFeature
from django.urls import reverse
from django.utils import timezone

from . import throttle
from .models import LoginThrottle, Pet

User = get_user_model()


class LoginThrottleTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("p5-user", password="right-pass-123")
        self.url = reverse("pet:login")

    def fail(self, username="p5-user", **extra):
        return self.client.post(self.url, {"username": username, "password": "wrong"}, **extra)

    def succeed(self, **extra):
        return self.client.post(self.url, {"username": "p5-user", "password": "right-pass-123"}, **extra)

    def test_ten_failures_then_429_even_with_right_password(self):
        for _ in range(10):
            self.assertEqual(self.fail().status_code, 200)
        blocked = self.succeed()
        self.assertEqual(blocked.status_code, 429)
        self.assertContains(blocked, "登录尝试过多", status_code=429)
        self.assertTrue(int(blocked["Retry-After"]) > 0)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_window_expiry_recovers_without_permanent_lock(self):
        for _ in range(10):
            self.fail()
        later = timezone.now() + timedelta(seconds=settings.LOGIN_THROTTLE_WINDOW + 1)
        with patch("pet.throttle.timezone.now", return_value=later):
            self.assertEqual(self.succeed().status_code, 302)

    def test_success_clears_account_counter(self):
        for _ in range(9):
            self.fail()
        self.assertEqual(self.succeed().status_code, 302)
        self.client.logout()
        for _ in range(9):
            self.assertEqual(self.fail(REMOTE_ADDR="198.51.100.7").status_code, 200)
        self.assertEqual(self.fail(REMOTE_ADDR="198.51.100.7").status_code, 200)

    def test_username_case_and_spaces_share_one_counter(self):
        for name in ["P5-User", " p5-user ", "p5-USER", "p5-user", "P5-user"]:
            self.fail(username=name, REMOTE_ADDR="198.51.100.1")
            self.fail(username=name, REMOTE_ADDR="198.51.100.2")
        self.assertEqual(self.succeed(REMOTE_ADDR="198.51.100.3").status_code, 429)

    def test_address_counter_across_many_usernames(self):
        for i in range(10):
            self.fail(username=f"nobody-{i}", REMOTE_ADDR="203.0.113.9")
        self.assertEqual(self.succeed(REMOTE_ADDR="203.0.113.9").status_code, 429)
        self.assertEqual(self.succeed(REMOTE_ADDR="203.0.113.10").status_code, 302)

    def test_forged_forwarded_headers_ignored_without_trusted_proxy(self):
        for i in range(10):
            self.fail(username=f"nobody-{i}", REMOTE_ADDR="203.0.113.20", HTTP_X_REAL_IP=f"192.0.2.{i}",
                      HTTP_X_FORWARDED_FOR=f"192.0.2.{i}")
        response = self.succeed(REMOTE_ADDR="203.0.113.20", HTTP_X_REAL_IP="192.0.2.200")
        self.assertEqual(response.status_code, 429)

    @override_settings(TRUSTED_PROXY_IPS=["127.0.0.1"])
    def test_trusted_proxy_real_ip_separates_clients(self):
        for i in range(10):
            self.fail(username=f"nobody-{i}", REMOTE_ADDR="127.0.0.1", HTTP_X_REAL_IP="192.0.2.50")
        self.assertEqual(self.succeed(REMOTE_ADDR="127.0.0.1", HTTP_X_REAL_IP="192.0.2.50").status_code, 429)
        self.assertEqual(self.succeed(REMOTE_ADDR="127.0.0.1", HTTP_X_REAL_IP="192.0.2.51").status_code, 302)

    def test_admin_login_is_throttled_too(self):
        url = reverse("admin:login")
        for _ in range(10):
            self.client.post(url, {"username": "p5-user", "password": "wrong"})
        self.assertEqual(self.client.post(url, {"username": "p5-user", "password": "right-pass-123"}).status_code,
                         429)

    def test_counters_live_in_database_without_raw_identifiers(self):
        self.fail(REMOTE_ADDR="203.0.113.77")
        rows = list(LoginThrottle.objects.values_list("scope", "key", "failures"))
        self.assertEqual(sorted(r[0] for r in rows), ["account", "address"])
        self.assertTrue(all(r[2] == 1 for r in rows))
        for _, key, _ in rows:
            self.assertNotIn("p5-user", key)
            self.assertNotIn("203.0.113.77", key)

    def test_get_login_page_is_never_blocked(self):
        for _ in range(12):
            self.fail()
        self.assertEqual(self.client.get(self.url).status_code, 200)


class LoginThrottleConcurrencyTests(TransactionTestCase):
    @skipUnlessDBFeature("has_select_for_update")
    def test_parallel_failures_are_all_counted(self):
        from concurrent.futures import ThreadPoolExecutor
        from django.db import close_old_connections, connections

        def hit(_):
            close_old_connections()
            try:
                throttle.record_failure("account", "p5-race")
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(hit, range(20)))
        self.assertEqual(LoginThrottle.objects.get(scope="account").failures, 20)


class HealthzTests(TestCase):
    def test_ok_returns_only_status(self):
        response = self.client.get("/healthz/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, b"ok")
        self.assertTrue(response["Content-Type"].startswith("text/plain"))
        self.assertEqual(response["Cache-Control"], "no-store")

    def test_database_down_returns_503_without_details(self):
        with patch("pet.ops_views.connection.ensure_connection", side_effect=DatabaseError("secret host")):
            response = self.client.get("/healthz/")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.content, b"unavailable")

    @override_settings(SECURE_SSL_REDIRECT=True)
    def test_not_redirected_to_https(self):
        self.assertEqual(self.client.get("/healthz/").status_code, 200)
        self.assertEqual(self.client.get("/pets/").status_code, 301)


class TestSiteTests(TestCase):
    @override_settings(TEST_SITE=False)
    def test_banner_hidden_by_default(self):
        self.assertNotContains(self.client.get("/"), "test-site-banner")

    @override_settings(TEST_SITE=True)
    def test_banner_shown_on_public_and_console_pages(self):
        response = self.client.get("/")
        self.assertContains(response, "test-site-banner")
        self.assertContains(response, "测试环境")
        self.assertContains(response, "不提供真实领养")
        staff = User.objects.create_user("p5-staff", password="pw", is_staff=True)
        self.client.force_login(staff)
        self.assertContains(self.client.get(reverse("pet:console_dashboard")), "test-site-banner")

    @override_settings(TEST_SITE=False)
    def test_seed_refuses_outside_test_site(self):
        with self.assertRaises(CommandError):
            call_command("seed_test_site", "--pets", "3")
        self.assertFalse(Pet.objects.exists())
        self.assertFalse(User.objects.exists())

    @override_settings(TEST_SITE=True)
    def test_seed_creates_marked_synthetic_pets_and_accounts_idempotently(self):
        with tempfile.TemporaryDirectory() as folder:
            creds = Path(folder) / "accounts.json"
            call_command("seed_test_site", "--pets", "12", "--accounts-file", str(creds))
            call_command("seed_test_site", "--pets", "12", "--accounts-file", str(creds))
            accounts = json.loads(creds.read_text(encoding="utf-8"))
        pets = Pet.objects.all()
        self.assertEqual(pets.count(), 12)
        self.assertTrue(all(p.name.startswith("【测试】") and not p.is_demo and p.can_apply for p in pets))
        self.assertTrue(all(p.import_key.startswith("p5-test-") for p in pets))
        self.assertEqual(set(accounts), {"p5-applicant", "p5-entrant", "p5-reviewer"})
        self.assertTrue(User.objects.get(username="p5-entrant").is_staff)
        self.assertFalse(User.objects.get(username="p5-applicant").is_staff)
        self.assertTrue(self.client.login(username="p5-applicant", password=accounts["p5-applicant"]))


class ErrorPageAndLoggingTests(TestCase):
    @override_settings(DEBUG=False)
    def test_404_uses_site_page_without_debug_details(self):
        response = self.client.get("/no-such-page/")
        self.assertEqual(response.status_code, 404)
        self.assertContains(response, "页面不存在", status_code=404)
        self.assertNotContains(response, "URLconf", status_code=404)

    def test_500_page_renders_without_request_context(self):
        html = render_to_string("500.html")
        self.assertIn("服务暂时出了问题", html)

    def test_logging_goes_to_console_only(self):
        handlers = settings.LOGGING["handlers"]
        self.assertEqual({h["class"] for h in handlers.values()}, {"logging.StreamHandler"})
        self.assertIn("django.request", settings.LOGGING["loggers"])


class DeploySettingsTests(TestCase):
    """用子进程按不同环境变量加载 settings，验证生产安全配置不会被本地 HTTP 开关误用到域名上。"""

    def load(self, **env):
        import os
        import subprocess
        import sys
        base = {k: v for k, v in os.environ.items() if not k.startswith(("DJANGO_", "HG_"))}
        base.update({"DJANGO_DEBUG": "false", "DJANGO_SECRET_KEY": "k" * 60, **env})
        code = ("import json, hello_greeting.settings as s; g = lambda n: getattr(s, n, None) or False; "
                "print(json.dumps({'redirect': g('SECURE_SSL_REDIRECT'), 'session': g('SESSION_COOKIE_SECURE'), "
                "'csrf': g('CSRF_COOKIE_SECURE'), 'hsts': g('SECURE_HSTS_SECONDS') or 0, "
                "'proxies': s.TRUSTED_PROXY_IPS}))")
        done = subprocess.run([sys.executable, "-B", "-X", "utf8", "-c", code], cwd=settings.BASE_DIR, env=base,
                              capture_output=True, text=True, encoding="utf-8", errors="replace")
        return done.returncode, (json.loads(done.stdout) if done.returncode == 0 else done.stderr)

    def test_production_defaults_are_https(self):
        code, values = self.load(DJANGO_ALLOWED_HOSTS="pets.example.org")
        self.assertEqual(code, 0, values)
        self.assertTrue(values["redirect"] and values["session"] and values["csrf"])
        self.assertGreater(values["hsts"], 0)

    def test_local_http_switch_refuses_domain_names(self):
        code, error = self.load(DJANGO_HTTPS="false", DJANGO_ALLOWED_HOSTS="127.0.0.1,pets.example.org")
        self.assertNotEqual(code, 0)
        self.assertIn("DJANGO_HTTPS", error)

    def test_local_http_switch_allows_loopback_and_lan_addresses(self):
        code, values = self.load(DJANGO_HTTPS="false", DJANGO_ALLOWED_HOSTS="127.0.0.1,localhost,192.168.1.20",
                                 DJANGO_TRUSTED_PROXY_IPS="127.0.0.1")
        self.assertEqual(code, 0, values)
        self.assertFalse(values["redirect"] or values["session"] or values["csrf"])
        self.assertEqual(values["hsts"], 0)
        self.assertEqual(values["proxies"], ["127.0.0.1"])


class DeployFileTests(TestCase):
    def read(self, name):
        return (Path(settings.BASE_DIR) / "deploy" / name).read_text(encoding="utf-8")

    def test_both_nginx_configs_limit_body_pass_real_ip_and_never_map_private_media(self):
        for name in ("nginx.conf", "nginx-local-http.conf"):
            text = self.read(name)
            self.assertIn("client_max_body_size 55m;", text)
            self.assertIn("proxy_set_header X-Real-IP $remote_addr;", text)
            self.assertNotIn("$proxy_add_x_forwarded_for", text)
            for line in text.splitlines():
                if line.strip().startswith(("location", "alias", "root")):
                    self.assertNotIn("private_media", line, name)

    def test_local_http_config_keeps_port_in_host_for_csrf_origin_check(self):
        # 局域网/本机 HTTP 走非 80 端口时，浏览器 Origin 带端口；$host 会去掉端口，Django 的 CSRF Origin 校验因此 403。
        text = self.read("nginx-local-http.conf")
        self.assertIn("proxy_set_header Host $http_host;", text)
        self.assertNotIn("proxy_set_header Host $host;", text)

    def test_app_and_local_check_listen_on_loopback_only(self):
        self.assertIn("http-socket = 127.0.0.1:8001", self.read("uwsgi.ini"))
        self.assertIn("listen 127.0.0.1:8080;", self.read("nginx-local-http.conf"))

    def test_backup_unit_stops_writes_and_reports_failure(self):
        unit = self.read("hello-greeting-backup.service")
        self.assertIn("ExecStartPre=/bin/systemctl stop hello-greeting.service", unit)
        self.assertIn("ExecStopPost=/bin/systemctl start hello-greeting.service", unit)
        self.assertIn("OnFailure=hello-greeting-backup-failed.service", unit)
        self.assertNotIn("--execute", unit.split("# 默认只列出")[1].splitlines()[1])


class TimeZoneTests(TestCase):
    """负责人 2026-11-04 决定统一为首尔时间：与 Windows 主机及业务库已有时间一致，Linux 上 Django 也按此时区记录。"""

    def test_site_time_zone_is_seoul_and_naive_times_stay(self):
        self.assertEqual(settings.TIME_ZONE, "Asia/Seoul")
        self.assertFalse(settings.USE_TZ)

    def test_linux_process_time_follows_site_time_zone(self):
        import os
        import subprocess
        import sys
        if os.name == "nt":
            self.skipTest("Windows 上 Django 不能切换进程时区，以主机时区为准")
        code = ("import os; os.environ['DJANGO_SETTINGS_MODULE']='hello_greeting.settings'; import django; django.setup(); "
                "import time; print(time.strftime('%z'))")
        done = subprocess.run([sys.executable, "-B", "-c", code], cwd=settings.BASE_DIR, capture_output=True, text=True,
                              env={**os.environ, "TZ": "UTC"})
        self.assertEqual(done.stdout.strip(), "+0900", done.stderr)
