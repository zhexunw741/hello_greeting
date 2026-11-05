from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.core.validators import MinValueValidator, MaxValueValidator, URLValidator
from django.core.exceptions import SuspiciousFileOperation, ValidationError
from django.core.files.storage import default_storage
from django.contrib.staticfiles import finders
from django.db import IntegrityError, models, transaction
from django.utils.functional import cached_property
from pathlib import Path
from urllib.parse import unquote, urlsplit
import re
import secrets

class Userinfo(AbstractUser):
    phone = models.CharField("电话", max_length=20, blank=True)
    avatar = models.ImageField("头像", upload_to="avatars/", blank=True)

    def __str__(self):
        return self.username

# Pet-ID：HG- + 10 位 Crockford Base32 随机字符，不含姓名、电话、品种、地区或序号；生成后不改、不复用。
PET_CODE_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"


def generate_pet_code():
    return "HG-" + "".join(secrets.choice(PET_CODE_ALPHABET) for _ in range(10))


GRADE_CHOICES = [("show", "赛级"), ("pedigree", "血统级"), ("pet", "宠物级")]


class PetQuerySet(models.QuerySet):
    def bulk_create(self, objs, *args, **kwargs):
        # bulk_create 不经过 save()：在这里补 Pet-ID，碰撞由唯一约束兜底报错。
        objs = list(objs)
        for obj in objs:
            if not obj.pet_code:
                obj.pet_code = generate_pet_code()
        return super().bulk_create(objs, *args, **kwargs)


class Pet(models.Model):
    import_key = models.CharField("导入标识", max_length=128, unique=True,
                                  null=True, blank=True, editable=False)
    name = models.CharField("名字", max_length=32)
    pet_type = models.CharField(max_length=10,
        choices=[("cat", "猫"), ("dog", "狗")])
    breed = models.CharField("品种", max_length=32, blank=True)
    age = models.PositiveSmallIntegerField("年龄（岁）", default=0)
    age_months = models.PositiveSmallIntegerField("月龄", null=True, blank=True,
        help_text="填写月龄时按月展示；留空则沿用年龄（岁）。")
    listing_type = models.CharField("分类", max_length=10, default="adoption",
        choices=[("adoption", "领养"), ("purchase", "购买")])
    price = models.DecimalField("展示价格（元）", max_digits=10, decimal_places=2,
        null=True, blank=True, validators=[MinValueValidator(0)])
    grade = models.CharField("成色（品相）", max_length=10, blank=True, default="",
        choices=GRADE_CHOICES, db_index=True,
        help_text="赛级 > 血统级 > 宠物级；留空表示待评估。")
    region = models.CharField("地区", max_length=64, blank=True)
    description = models.TextField("简介", max_length=2000, blank=True)
    is_demo = models.BooleanField("演示资料", default=False)
    source_data = models.JSONField("来源资料", default=dict, blank=True)
    gender = models.CharField(max_length=10, default="unknown",
        choices=[("male", "公"), ("female", "母"), ("unknown", "未知")])
    personality = models.CharField("性格", max_length=100, blank=True)
    health_status = models.CharField("健康信息", max_length=200, blank=True)
    vaccinated = models.BooleanField("已接种疫苗", default=False, null=True, blank=True)
    sterilized = models.BooleanField("已绝育", default=False, null=True, blank=True)
    image = models.ImageField(upload_to="pets/", blank=True)
    status = models.CharField(max_length=20, default="available",
        choices=[("available", "上架中"), ("offline", "已下架"), ("reserved", "已预留"),
                 ("adopted", "已领养")], db_index=True)
    create_time = models.DateTimeField("创建时间", auto_now_add=True)
    video=models.CharField(verbose_name="视频路径",max_length=500,blank=True,null=True,default="")
    pet_code = models.CharField("Pet-ID", max_length=16, unique=True, editable=False)

    objects = PetQuerySet.as_manager()

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        result = self._save_with_code(*args, **kwargs)
        if self.image:
            from . import images
            images.ensure_variants(self.image.name)  # 列表/详情用的缩小副本；读不了原图时页面退回原图
        return result

    def _save_with_code(self, *args, **kwargs):
        if self.pet_code:
            return super().save(*args, **kwargs)
        for _ in range(5):
            self.pet_code = generate_pet_code()
            try:
                # 保存点：碰撞只回滚这一次插入，外层事务仍可继续查询。
                with transaction.atomic():
                    return super().save(*args, **kwargs)
            except IntegrityError:
                if not Pet.objects.filter(pet_code=self.pet_code).exists():
                    raise
        raise IntegrityError("连续生成的 Pet-ID 均已被占用")

    @property
    def display_age(self):
        return f"{self.age_months}个月" if self.age_months is not None else f"{self.age}岁"

    @property
    def display_grade(self):
        return self.get_grade_display() if self.grade else "待评估"

    @property
    def personality_tags(self):
        return [tag.strip() for tag in re.split(r"[、,，|/\s]+", self.personality or "") if tag.strip()]

    @property
    def can_apply(self):
        return self.status == "available" and self.listing_type == "adoption" and not self.is_demo

    @property
    def demo_reviews(self):
        if not self.is_demo:
            return []
        return [text.strip() for text in str(self.source_data.get("reviews", "")).split("|") if text.strip()]

    @cached_property
    def display_image_url(self):
        """旧记录的文件丢失时返回空值，不向页面输出失效地址。"""
        if not self.image:
            return ""
        try:
            return self.image.url if self.image.storage.exists(self.image.name) else ""
        except (OSError, ValueError, SuspiciousFileOperation):
            return ""

    def _photo_variant_url(self, kind):
        if not self.display_image_url:
            return ""
        from . import images
        return images.variant_url(self.image.name, kind) or self.display_image_url

    @cached_property
    def display_card_url(self):
        """列表卡片用的缩小副本；还没有副本时退回原图，原图丢失时为空。"""
        return self._photo_variant_url("card")

    @cached_property
    def display_detail_url(self):
        """详情页完整显示用的副本（长边 ≤1600，已去 EXIF）。"""
        return self._photo_variant_url("detail")

    @cached_property
    def has_detail_copy(self):
        """详情副本确实存在时才给“查看大图”；原图读不了时不链接到坏文件。"""
        return bool(self.display_detail_url) and "/_sizes/" in self.display_detail_url

    @cached_property
    def video_links(self):
        """分别返回可播放地址和素材页面，不把搜索页或丢失文件交给播放器。"""
        value = (self.video or "").strip()
        metadata = self.source_data if isinstance(self.source_data, dict) else {}
        source = ""
        for candidate in (value, metadata.get("video_source", "")):
            if not isinstance(candidate, str) or re.search(r'%(?![0-9a-fA-F]{2})', candidate):
                continue
            try:
                URLValidator(schemes=["http", "https"])(candidate)
            except ValidationError:
                continue
            suffix = Path(urlsplit(candidate).path).suffix.lower()
            if candidate == value and suffix in {".mp4", ".webm", ".ogg", ".ogv"}:
                return value, ""
            if not source:
                source = candidate
        try:
            parsed = urlsplit(value)
            path = unquote(parsed.path)
            if parsed.scheme or parsed.netloc or '\\' in path or '..' in Path(path).parts:
                return "", source
            if Path(path).suffix.lower() not in {".mp4", ".webm", ".ogg", ".ogv"}:
                return "", source
            if path.startswith(settings.MEDIA_URL):
                name = path[len(settings.MEDIA_URL):]
                if default_storage.exists(name):
                    return default_storage.url(name), source
            elif path.startswith(settings.STATIC_URL):
                name = path[len(settings.STATIC_URL):]
                found = finders.find(name)
                if found and Path(found).is_file():
                    from django.templatetags.static import static
                    return static(name), source
        except (OSError, ValueError, SuspiciousFileOperation):
            pass
        return "", source

    @property
    def display_video_url(self):
        return self.video_links[0]

    @property
    def video_source_url(self):
        return self.video_links[1]

# 待审核 → 已通过·待交接 → 交接完成；待审核可拒绝，交接前可取消。
APPLICATION_STATUS_CHOICES = [
    ("pending", "待审核"), ("approved", "已通过·待交接"), ("completed", "交接完成"),
    ("rejected", "未通过"), ("cancelled", "已取消")]


class AdoptionApplication(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT, related_name="applications")
    pet = models.ForeignKey(Pet, on_delete=models.PROTECT,
        related_name="applications")
    reason = models.TextField("申请理由", max_length=2000)
    experience = models.CharField("养宠经验", max_length=100, blank=True)
    status = models.CharField(max_length=20, default="pending",
        choices=APPLICATION_STATUS_CHOICES, db_index=True)
    create_time = models.DateTimeField("创建时间", auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(
            fields=["user", "pet"], name="one_application_per_user_pet")]
        ordering = ["-create_time"]

    @property
    def last_log(self):
        """最近一次状态变化；配合 prefetch_related("logs") 使用，避免逐条查询。"""
        logs = list(self.logs.all())
        return logs[-1] if logs else None


class ApplicationLog(models.Model):
    """申请状态变化记录：只追加，不修改、不删除。"""
    application = models.ForeignKey(AdoptionApplication, on_delete=models.PROTECT,
        related_name="logs", verbose_name="申请")
    from_status = models.CharField("原状态", max_length=20, blank=True,
        choices=APPLICATION_STATUS_CHOICES)
    to_status = models.CharField("新状态", max_length=20, choices=APPLICATION_STATUS_CHOICES)
    operator = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
        related_name="application_logs", verbose_name="操作人")
    note = models.CharField("原因/说明", max_length=500, blank=True)
    create_time = models.DateTimeField("操作时间", auto_now_add=True)

    class Meta:
        ordering = ["create_time", "pk"]
        verbose_name = verbose_name_plural = "申请状态记录"

    def __str__(self):
        return f"申请 #{self.application_id}：{self.from_status or '提交'} → {self.to_status}"

class Feedback(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT, related_name="feedbacks")
    score = models.PositiveSmallIntegerField("推荐意愿（1～10）",
        validators=[MinValueValidator(1), MaxValueValidator(10)])
    content = models.TextField("体验反馈", max_length=2000)
    create_time = models.DateTimeField("创建时间", auto_now_add=True)

    class Meta:
        ordering = ["-create_time"]
        constraints = [models.CheckConstraint(
            condition=models.Q(score__gte=1, score__lte=10),
            name="feedback_score_1_10")]

    def __str__(self):
        return f"反馈 #{self.pk} · {self.score}分"


# ---------- P4 健康档案：事件 → 只追加的内容版本 → 追加式核验 / 私有附件 / 只追加日志 ----------

HEALTH_EVENT_CHOICES = [("vaccine", "疫苗"), ("deworm", "驱虫"), ("sterilization", "绝育"), ("checkup", "检查")]
HEALTH_SOURCE_CHOICES = [("institution", "机构记录"), ("owner_statement", "来源方陈述"),
                         ("platform_check", "平台检查"), ("unknown", "来源未知")]
HEALTH_DECISION_CHOICES = [("verified", "已核验"), ("rejected", "核验未通过"), ("revoked", "撤销核验")]


class AppendOnlyModel(models.Model):
    """只追加：创建后不能经 ORM 修改或删除（不声称能阻挡直接操作数据库的管理员）。"""

    class Meta:
        abstract = True

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError("历史记录只追加，不能修改")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("历史记录只追加，不能删除")


class HealthRecord(models.Model):
    """一件健康事件；内容在版本里，事件类型创建后不可改。"""
    pet = models.ForeignKey(Pet, on_delete=models.PROTECT, related_name="health_records", verbose_name="宠物")
    event_type = models.CharField("事件类型", max_length=20, choices=HEALTH_EVENT_CHOICES)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
                                   related_name="health_records_created", verbose_name="创建人")
    created_at = models.DateTimeField("创建时间", auto_now_add=True)
    current_revision = models.ForeignKey("HealthRecordRevision", on_delete=models.PROTECT, null=True, blank=True,
                                         related_name="+", verbose_name="当前版本")
    is_archived = models.BooleanField("已归档", default=False)

    class Meta:
        ordering = ["-created_at", "-pk"]
        verbose_name = verbose_name_plural = "健康记录"

    def __str__(self):
        return f"{self.pet} · {self.get_event_type_display()} #{self.pk}"

    def save(self, *args, **kwargs):
        if self.current_revision_id is not None:
            revision = HealthRecordRevision.objects.filter(pk=self.current_revision_id).values_list(
                "record_id", flat=True).first()
            if revision != self.pk:
                raise ValidationError("当前版本必须属于本记录")
        if not self._state.adding:
            stored = HealthRecord.objects.filter(pk=self.pk).values_list("event_type", flat=True).first()
            if stored is not None and stored != self.event_type:
                raise ValidationError("事件类型创建后不能修改")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("健康记录只能归档，不能删除")


class HealthRecordRevision(AppendOnlyModel):
    record = models.ForeignKey(HealthRecord, on_delete=models.PROTECT, related_name="revisions", verbose_name="记录")
    version = models.PositiveIntegerField("版本")
    date_known = models.BooleanField("日期已知", default=True)
    occurred_on = models.DateField("发生日期", null=True, blank=True)
    source_kind = models.CharField("来源类别", max_length=20, choices=HEALTH_SOURCE_CHOICES)
    institution_name = models.CharField("机构名称", max_length=100, blank=True)
    summary = models.CharField("内部摘要", max_length=200, blank=True)
    internal_note = models.TextField("内部备注", max_length=1000, blank=True)
    change_reason = models.CharField("修订原因", max_length=500, blank=True)
    entered_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
                                   related_name="health_revisions_entered", verbose_name="录入人")
    entered_at = models.DateTimeField("录入时间", auto_now_add=True)

    class Meta:
        ordering = ["record", "version"]
        verbose_name = verbose_name_plural = "健康记录版本"
        constraints = [
            models.UniqueConstraint(fields=["record", "version"], name="health_revision_unique_version"),
            models.CheckConstraint(
                condition=models.Q(date_known=True, occurred_on__isnull=False)
                | models.Q(date_known=False, occurred_on__isnull=True),
                name="health_revision_date_known"),
        ]

    def __str__(self):
        return f"{self.record} v{self.version}"


class HealthVerification(AppendOnlyModel):
    """核验事件：某版本最后一个事件决定其状态；没有事件即未核验。"""
    revision = models.ForeignKey(HealthRecordRevision, on_delete=models.PROTECT, related_name="verifications",
                                 verbose_name="版本")
    decision = models.CharField("结论", max_length=20, choices=HEALTH_DECISION_CHOICES)
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
                                    related_name="health_reviews", verbose_name="核验人")
    reviewed_at = models.DateTimeField("核验时间", auto_now_add=True)
    note = models.TextField("说明", max_length=1000)

    class Meta:
        ordering = ["pk"]
        verbose_name = verbose_name_plural = "健康记录核验"
        constraints = [models.CheckConstraint(condition=~models.Q(note=""), name="health_verification_note")]


def _private_health_storage():
    from .health_storage import private_health_storage
    return private_health_storage


class HealthAttachment(models.Model):
    """私有附件：文件名为随机 UUID，原名只给管理员看；只能经权限视图下载。"""
    MUTABLE_FIELDS = {"is_archived", "recipient_visible"}
    revision = models.ForeignKey(HealthRecordRevision, on_delete=models.PROTECT, related_name="attachments",
                                 verbose_name="版本")
    file = models.FileField("文件", upload_to="health/", storage=_private_health_storage, max_length=200)
    content_type = models.CharField("类型", max_length=40)
    size = models.PositiveIntegerField("大小（字节）")
    sha256 = models.CharField("SHA-256", max_length=64)
    original_name = models.CharField("原文件名", max_length=100)
    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
                                    related_name="health_attachments_uploaded", verbose_name="上传人")
    uploaded_at = models.DateTimeField("上传时间", auto_now_add=True)
    is_archived = models.BooleanField("已归档", default=False)
    recipient_visible = models.BooleanField("已遮盖并开放给申请人", default=False)
    retention_review_on = models.DateField("保留复核日期")

    class Meta:
        ordering = ["pk"]
        verbose_name = verbose_name_plural = "健康记录附件"

    def __str__(self):
        return f"附件 #{self.pk}"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            fields = set(kwargs.get("update_fields") or ())
            if not fields or not fields <= self.MUTABLE_FIELDS:
                raise ValidationError("附件内容不能修改，只能调整归档或开放状态")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("附件只能归档，不能删除")


HEALTH_ACCESS_ACTIONS = [("download", "下载"), ("archive", "归档"), ("restore", "恢复"),
                         ("visible_on", "开放给申请人"), ("visible_off", "取消开放")]


class HealthAccessLog(AppendOnlyModel):
    """附件访问与状态变化日志；拒绝请求只记数值 ID 和固定原因码。"""
    attachment = models.ForeignKey(HealthAttachment, on_delete=models.PROTECT, null=True, blank=True,
                                   related_name="access_logs", verbose_name="附件")
    requested_id = models.PositiveBigIntegerField("请求的附件 ID")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True,
                             related_name="health_access_logs", verbose_name="用户")
    action = models.CharField("动作", max_length=20, choices=HEALTH_ACCESS_ACTIONS)
    result = models.CharField("结果", max_length=10, choices=[("allowed", "允许"), ("denied", "拒绝")])
    reason = models.CharField("原因码", max_length=40, blank=True)
    note = models.CharField("操作说明", max_length=500, blank=True)
    created_at = models.DateTimeField("时间", auto_now_add=True)

    class Meta:
        ordering = ["pk"]
        verbose_name = verbose_name_plural = "健康附件访问日志"


class HealthRecordLog(AppendOnlyModel):
    record = models.ForeignKey(HealthRecord, on_delete=models.PROTECT, related_name="logs", verbose_name="记录")
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
                              related_name="health_record_logs", verbose_name="操作人")
    action = models.CharField("动作", max_length=20, choices=[
        ("create", "创建"), ("revise", "修订"), ("review", "核验"), ("archive", "归档"), ("restore", "恢复")])
    from_state = models.CharField("原状态", max_length=20, blank=True)
    to_state = models.CharField("新状态", max_length=20, blank=True)
    reason = models.CharField("原因/说明", max_length=1000, blank=True)
    created_at = models.DateTimeField("时间", auto_now_add=True)

    class Meta:
        ordering = ["pk"]
        verbose_name = verbose_name_plural = "健康记录操作日志"


class HealthFileCleanup(models.Model):
    """事务回滚后未能删除的私有文件，留待管理员处理。"""
    name = models.CharField("文件", max_length=200)
    error = models.CharField("错误", max_length=255)
    created_at = models.DateTimeField("时间", auto_now_add=True)
    resolved = models.BooleanField("已处理", default=False)

    class Meta:
        ordering = ["-pk"]
        verbose_name = verbose_name_plural = "待清理私有文件"


class LoginThrottle(models.Model):
    """P5 登录失败计数：按账号摘要、客户端地址摘要分别计数；存数据库，多个 worker 共享同一份状态。
    key 是带站点密钥的 HMAC，不保存用户名或地址原文。"""
    scope = models.CharField("范围", max_length=10, choices=[("account", "账号"), ("address", "地址")])
    key = models.CharField("摘要", max_length=64)
    window_start = models.DateTimeField("计数窗口开始")
    failures = models.PositiveIntegerField("失败次数", default=0)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["scope", "key"], name="login_throttle_unique_key")]
        verbose_name = verbose_name_plural = "登录失败计数"

    def __str__(self):
        return f"{self.get_scope_display()} · {self.failures} 次"
