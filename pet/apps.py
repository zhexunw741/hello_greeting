from django.apps import AppConfig


class PetConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'pet'

    def ready(self):
        from . import health_storage  # noqa: F401  注册私有附件目录的系统检查
        from . import throttle  # noqa: F401  注册登录失败/成功信号
