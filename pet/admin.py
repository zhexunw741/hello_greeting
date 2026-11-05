from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from django.core.exceptions import ValidationError
from django.db import transaction
from .models import (Userinfo, Pet, AdoptionApplication, ApplicationLog, Feedback, HealthAccessLog,
                     HealthAttachment, HealthRecord, HealthRecordLog, HealthRecordRevision, HealthVerification,
                     LoginThrottle)
from .services import approve_application, set_pet_listed

@admin.register(Userinfo)
class UserinfoAdmin(UserAdmin):
    search_fields = UserAdmin.search_fields + ("phone",)
    fieldsets = UserAdmin.fieldsets + (("联系信息", {
        "fields": ("phone", "avatar")}),)
    add_fieldsets = UserAdmin.add_fieldsets + (("联系信息", {
        "fields": ("phone", "avatar")}),)

@admin.register(Pet)
class PetAdmin(admin.ModelAdmin):
    list_display = ("name", "pet_type", "breed", "display_age", "gender", "listing_type", "price", "grade", "is_demo", "status")
    list_filter = ("pet_type", "gender", "listing_type", "grade", "is_demo", "status")
    readonly_fields = ("pet_code", "status", "import_key", "source_data")
    search_fields = ("name", "breed", "personality", "import_key", "pet_code")
    actions = ["list_selected", "unlist_selected"]

    def _set_listed(self, request, queryset, listed):
        for pet in queryset:
            try:
                set_pet_listed(pet.pk, listed)
            except ValidationError as exc:
                self.message_user(request, exc.messages[0], level="ERROR")

    @admin.action(description="上架选中宠物", permissions=["change"])
    def list_selected(self, request, queryset):
        self._set_listed(request, queryset, True)

    @admin.action(description="下架选中宠物", permissions=["change"])
    def unlist_selected(self, request, queryset):
        self._set_listed(request, queryset, False)

    @transaction.atomic
    def save_model(self, request, obj, form, change):
        if change:
            current = Pet.objects.select_for_update().get(pk=obj.pk)
            # 资料编辑不能用旧页面中的只读字段覆盖刚完成的审核/导入。
            for name in self.readonly_fields:
                setattr(obj, name, getattr(current, name))
        super().save_model(request, obj, form, change)

@admin.register(Feedback)
class FeedbackAdmin(admin.ModelAdmin):
    list_display = ("user", "score", "create_time")
    list_filter = ("score", "create_time")
    search_fields = ("user__username", "content")
    readonly_fields = ("user", "create_time")

    def has_add_permission(self, request):
        return False

class ApplicationLogInline(admin.TabularInline):
    model = ApplicationLog
    fields = readonly_fields = ("create_time", "from_status", "to_status", "operator", "note")
    extra = 0
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(AdoptionApplication)
class ApplicationAdmin(admin.ModelAdmin):
    list_display = ("user", "pet", "status", "create_time")
    readonly_fields = ("user", "pet", "reason", "experience", "status", "create_time")
    list_filter = ("status", "create_time")
    search_fields = ("user__username", "pet__name")
    # 拒绝、取消须填写原因，交接需逐条确认，统一在后台管理系统 /manage/applications/ 操作。
    actions = ["approve_selected"]
    inlines = [ApplicationLogInline]

    def save_model(self, request, obj, form, change):
        # 全部业务字段均只读；状态变更只能经过审核 action。
        if change:
            obj.refresh_from_db()

    def has_add_permission(self, request):
        return False  # 申请由前台创建

    def has_delete_permission(self, request, obj=None):
        return False

    @admin.action(description="审核通过选中申请", permissions=["change"])
    def approve_selected(self, request, queryset):
        for item in queryset:
            try:
                approve_application(item.pk, request.user)
            except ValidationError as exc:
                self.message_user(request, exc.messages[0], level="ERROR")


class ReadOnlyHistoryAdmin(admin.ModelAdmin):
    """健康档案在 Django admin 只读：录入、修订、核验、归档都走后台管理系统的服务入口。"""

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(HealthRecord)
class HealthRecordAdmin(ReadOnlyHistoryAdmin):
    list_display = ("pk", "pet", "event_type", "current_revision", "is_archived", "created_at")
    list_filter = ("event_type", "is_archived")
    search_fields = ("pet__name", "pet__pet_code")


@admin.register(HealthRecordRevision)
class HealthRecordRevisionAdmin(ReadOnlyHistoryAdmin):
    list_display = ("record", "version", "occurred_on", "source_kind", "entered_by", "entered_at")


@admin.register(HealthVerification)
class HealthVerificationAdmin(ReadOnlyHistoryAdmin):
    list_display = ("revision", "decision", "reviewed_by", "reviewed_at")


@admin.register(HealthAttachment)
class HealthAttachmentAdmin(ReadOnlyHistoryAdmin):
    list_display = ("pk", "revision", "content_type", "size", "is_archived", "recipient_visible", "retention_review_on")
    exclude = ("file",)  # 不在 admin 渲染文件链接；下载只经权限视图


@admin.register(HealthAccessLog)
class HealthAccessLogAdmin(ReadOnlyHistoryAdmin):
    list_display = ("created_at", "requested_id", "user", "action", "result", "reason")
    list_filter = ("action", "result")


@admin.register(HealthRecordLog)
class HealthRecordLogAdmin(ReadOnlyHistoryAdmin):
    list_display = ("created_at", "record", "actor", "action", "from_state", "to_state")


@admin.register(LoginThrottle)
class LoginThrottleAdmin(admin.ModelAdmin):
    """登录失败计数：只能查看或删除（删除即提前解除限制），不能新增或修改。"""
    list_display = ("scope", "failures", "window_start")
    list_filter = ("scope",)

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False
