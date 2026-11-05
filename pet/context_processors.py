from django.conf import settings


def test_site(request):
    """测试站标识：HG_TEST_SITE=true 时所有页面顶部显示，业务站默认关闭。"""
    return {"test_site": settings.TEST_SITE, "test_site_label": settings.TEST_SITE_LABEL}
