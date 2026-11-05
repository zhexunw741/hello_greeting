from django.urls import path
from django.contrib.auth import views as auth_views
from . import views

app_name = "pet"
urlpatterns = [
    path("", views.home, name="home"),
    path("register/", views.register, name="register"),
    path("login/", auth_views.LoginView.as_view(
        template_name="login.html"), name="login"),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
]
# pet/urls.py：接在上一页 urlpatterns 后
urlpatterns += [
    path("pets/", views.pet_list, name="pet_list"),
    path("pets/<int:pk>/", views.pet_detail, name="pet_detail"),
    path("match/", views.match, name="match"),
    path("adopt/<int:pet_id>/", views.adoption_apply,
         name="adoption_apply"),
    path("my/applications/", views.my_applications,
         name="my_applications"),
    path("my/applications/<int:pk>/cancel/", views.application_cancel,
         name="application_cancel"),
    path("feedback/", views.feedback, name="feedback"),
]

# 后台管理系统（仅管理员）
from . import console
urlpatterns += [
    path("manage/", console.dashboard, name="console_dashboard"),
    path("manage/users/", console.user_list, name="console_users"),
    path("manage/users/<int:pk>/", console.user_edit, name="console_user_edit"),
    path("manage/users/<int:pk>/action/", console.user_action, name="console_user_action"),
    path("manage/pets/", console.pet_list, name="console_pets"),
    path("manage/pets/new/", console.pet_edit, name="console_pet_new"),
    path("manage/pets/<int:pk>/", console.pet_edit, name="console_pet_edit"),
    path("manage/pets/listing/", console.pet_listing, name="console_pet_listing"),
    path("manage/applications/", console.application_list, name="console_applications"),
    path("manage/applications/<int:pk>/action/", console.application_action, name="console_application_action"),
]

# P4 健康档案：公开摘要、附件下载与后台维护
from . import health_views
urlpatterns += [
    path("p/<str:pet_code>/health/", health_views.pet_health_summary, name="pet_health_summary"),
    path("health/attachments/<int:pk>/", health_views.attachment_download, name="health_attachment"),
    path("manage/pets/<int:pk>/health/", health_views.console_health_list, name="console_health_list"),
    path("manage/pets/<int:pk>/health/new/", health_views.console_health_new, name="console_health_new"),
    path("manage/health/<int:pk>/", health_views.console_health_detail, name="console_health_detail"),
    path("manage/health/<int:pk>/revise/", health_views.console_health_revise, name="console_health_revise"),
    path("manage/health/<int:pk>/review/", health_views.console_health_review, name="console_health_review"),
    path("manage/health/<int:pk>/archive/", health_views.console_health_archive, name="console_health_archive"),
    path("manage/health/attachments/<int:pk>/", health_views.console_health_attachment,
         name="console_health_attachment"),
    path("manage/health/attachments/<int:pk>/download/", health_views.console_download,
         name="console_health_download"),
]
