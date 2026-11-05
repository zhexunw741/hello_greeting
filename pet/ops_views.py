"""P5 运维接口：最小健康检查，只返回状态，不返回密钥、库名、版本或路径。"""
from django.db import DatabaseError, connection
from django.http import HttpResponse
from django.views.decorators.http import require_safe


@require_safe
def healthz(request):
    try:
        connection.ensure_connection()
        ok = True
    except DatabaseError:
        ok = False
    response = HttpResponse(b"ok" if ok else b"unavailable", content_type="text/plain; charset=utf-8",
                            status=200 if ok else 503)
    response["Cache-Control"] = "no-store"
    return response
