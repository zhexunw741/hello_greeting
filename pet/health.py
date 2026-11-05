"""P4 健康档案服务：权限、行锁、版本推进、核验、归档与写文件补偿。

后台页面、Django admin 和测试都只经这里写健康档案。
"""
import re
from datetime import date, timedelta
from uuid import uuid4

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.base import ContentFile
from django.db import transaction

from .health_storage import private_health_storage, validate_upload
from .models import (AdoptionApplication, HEALTH_DECISION_CHOICES, HEALTH_EVENT_CHOICES, HEALTH_SOURCE_CHOICES,
                     HealthAccessLog, HealthAttachment, HealthFileCleanup, HealthRecord, HealthRecordLog,
                     HealthRecordRevision, HealthVerification)

STATE_LABELS = {
    "unknown": "未知（暂无记录）",
    "unverified": "未核验",
    "verified": "已核验",
    "rejected": "核验未通过",
    "revoked": "核验已撤销、待复核",
}
DISCLAIMER = "已核验只说明材料经过核查，不代表健康保证。"
EVENT_LABELS = dict(HEALTH_EVENT_CHOICES)
SOURCE_LABELS = dict(HEALTH_SOURCE_CHOICES)
CONTACT_PATTERN = re.compile(r"\d{7,}|@|微信|wechat|电话|手机", re.IGNORECASE)
FLAG_ACTIONS = {"visible_on": ("recipient_visible", True), "visible_off": ("recipient_visible", False),
                "archive": ("is_archived", True), "restore": ("is_archived", False)}


class HealthConflict(Exception):
    """页面提交的版本已不是当前版本：请刷新后再操作。"""


def is_active_admin(user):
    return bool(user is not None and user.is_authenticated and user.is_active and user.is_staff)


def _require_admin(actor):
    if not is_active_admin(actor):
        raise PermissionDenied("只有启用中的管理员可以操作健康档案")


def _text(value, limit, label, required=False):
    value = str(value or "").strip()
    if required and not value:
        raise ValidationError(f"请填写{label}")
    if len(value) > limit:
        raise ValidationError(f"{label}不能超过 {limit} 字")
    return value


def _clean_content(data):
    if "event_type" in data:
        raise ValidationError("事件类型创建后不能修改；误选请归档原记录后新建")
    date_known = bool(data.get("date_known"))
    occurred_on = data.get("occurred_on") or None
    if date_known and occurred_on is None:
        raise ValidationError("请填写日期，或勾选“日期未知”")
    if not date_known and occurred_on is not None:
        raise ValidationError("已勾选“日期未知”时不能同时填写日期")
    if occurred_on is not None and not isinstance(occurred_on, date):
        raise ValidationError("日期格式不正确")
    source_kind = data.get("source_kind")
    if source_kind not in SOURCE_LABELS:
        raise ValidationError("请选择来源类别")
    institution = _text(data.get("institution_name"), 100, "机构名称")
    if CONTACT_PATTERN.search(institution):
        raise ValidationError("机构名称只填写机构名，不要填写个人姓名、电话或其他联系方式")
    return {"date_known": date_known, "occurred_on": occurred_on, "source_kind": source_kind,
            "institution_name": institution, "summary": _text(data.get("summary"), 200, "内部摘要"),
            "internal_note": _text(data.get("internal_note"), 1000, "内部备注")}


def _validate_files(files, retained=0):
    files = [f for f in (files or []) if f]
    if len(files) + retained > settings.HEALTH_MAX_FILES:
        raise ValidationError(f"每个版本最多 {settings.HEALTH_MAX_FILES} 个附件")
    return [validate_upload(f) for f in files]


def _store(content, ext, written):
    today = date.today()
    name = private_health_storage.save(f"health/{today:%Y/%m}/{uuid4().hex}.{ext}", ContentFile(content))
    written.append(name)
    return name


def _attach(revision, actor, info, written):
    name = _store(info["content"], info["ext"], written)
    return HealthAttachment.objects.create(
        revision=revision, file=name, content_type=info["content_type"], size=info["size"], sha256=info["sha256"],
        original_name=info["original_name"], uploaded_by=actor,
        retention_review_on=date.today() + timedelta(days=settings.HEALTH_RETENTION_REVIEW_DAYS))


def _compensate(written):
    """事务已回滚：删除本次写出的文件；删不掉的登记为待清理。"""
    for name in written:
        try:
            private_health_storage.delete(name)
        except OSError as exc:
            HealthFileCleanup.objects.create(name=name[:200], error=str(exc)[:255] or exc.__class__.__name__)


def _with_files(work):
    written = []
    try:
        with transaction.atomic():
            return work(written)
    except BaseException:
        _compensate(written)
        raise


def _locked(record_id, expected_revision_id):
    try:
        record = HealthRecord.objects.select_for_update().get(pk=record_id)
    except HealthRecord.DoesNotExist:
        raise ValidationError("健康记录不存在")
    if str(record.current_revision_id) != str(expected_revision_id):
        raise HealthConflict("页面内容已过期，请刷新后再操作")
    return record


def _log(record, actor, action, from_state="", to_state="", reason=""):
    HealthRecordLog.objects.create(record=record, actor=actor, action=action, from_state=from_state,
                                   to_state=to_state, reason=reason[:1000])


def revision_state(revision):
    if revision is None:
        return "unknown"
    last = revision.verifications.order_by("-pk").first()
    return last.decision if last else "unverified"


def create_health_record(*, actor, pet, event_type, data, files):
    _require_admin(actor)
    if event_type not in EVENT_LABELS:
        raise ValidationError("请选择事件类型")
    content = _clean_content(data)
    uploads = _validate_files(files)

    def work(written):
        record = HealthRecord.objects.create(pet=pet, event_type=event_type, created_by=actor)
        revision = HealthRecordRevision.objects.create(record=record, version=1, entered_by=actor, **content)
        record.current_revision = revision
        record.save(update_fields=["current_revision"])
        for info in uploads:
            _attach(revision, actor, info, written)
        _log(record, actor, "create", "", "v1")
        return record

    return _with_files(work)


def revise_health_record(*, actor, record_id, expected_revision_id, data, files, change_reason):
    _require_admin(actor)
    reason = _text(change_reason, 500, "修订原因", required=True)
    data = dict(data)
    retained_ids = {int(pk) for pk in data.pop("retained_attachment_ids", None) or []}
    content = _clean_content(data)
    uploads = _validate_files(files, retained=len(retained_ids))

    def work(written):
        record = _locked(record_id, expected_revision_id)
        if record.is_archived:
            raise ValidationError("已归档的记录不能修订，请先恢复")
        current = record.current_revision
        retained = list(current.attachments.filter(pk__in=retained_ids, is_archived=False))
        if len(retained) != len(retained_ids):
            raise ValidationError("只能保留本记录当前版本中未归档的附件")
        revision = HealthRecordRevision.objects.create(
            record=record, version=current.version + 1, entered_by=actor, change_reason=reason, **content)
        for old in retained:
            with private_health_storage.open(old.file.name, "rb") as handle:
                copied = handle.read()
            name = _store(copied, old.file.name.rsplit(".", 1)[-1], written)
            HealthAttachment.objects.create(
                revision=revision, file=name, content_type=old.content_type, size=old.size, sha256=old.sha256,
                original_name=old.original_name, uploaded_by=actor,
                retention_review_on=date.today() + timedelta(days=settings.HEALTH_RETENTION_REVIEW_DAYS))
        for info in uploads:
            _attach(revision, actor, info, written)
        record.current_revision = revision
        record.save(update_fields=["current_revision"])
        _log(record, actor, "revise", f"v{current.version}", f"v{revision.version}", reason)
        return revision

    return _with_files(work)


def review_health_revision(*, actor, record_id, expected_revision_id, decision, note):
    _require_admin(actor)
    if decision not in dict(HEALTH_DECISION_CHOICES):
        raise ValidationError("请选择核验结论")
    note = _text(note, 1000, "核验说明", required=True)
    with transaction.atomic():
        record = _locked(record_id, expected_revision_id)
        if record.is_archived:
            raise ValidationError("已归档的记录不能核验")
        revision = record.current_revision
        before = revision_state(revision)
        if decision in ("verified", "rejected") and revision.entered_by_id == actor.pk:
            raise PermissionDenied("录入者不能核验自己提交的版本，请由另一名管理员核验")
        if decision == "revoked" and before not in ("verified", "rejected"):
            raise ValidationError("当前版本还没有可撤销的核验结论")
        verification = HealthVerification.objects.create(revision=revision, decision=decision,
                                                         reviewed_by=actor, note=note)
        _log(record, actor, "review", before, decision, note)
        return verification


def set_health_archived(*, actor, record_id, archived, reason):
    _require_admin(actor)
    reason = _text(reason, 500, "原因", required=True)
    with transaction.atomic():
        try:
            record = HealthRecord.objects.select_for_update().get(pk=record_id)
        except HealthRecord.DoesNotExist:
            raise ValidationError("健康记录不存在")
        if record.is_archived == bool(archived):
            raise ValidationError("记录已经是该状态")
        before = "archived" if record.is_archived else "active"
        record.is_archived = bool(archived)
        record.save(update_fields=["is_archived"])
        _log(record, actor, "archive" if archived else "restore", before,
             "archived" if archived else "active", reason)
        return record


def set_attachment_flag(*, actor, attachment_id, action, reason=""):
    _require_admin(actor)
    if action not in FLAG_ACTIONS:
        raise ValidationError("未知操作")
    field, value = FLAG_ACTIONS[action]
    note = _text(reason, 500, "原因", required=field == "is_archived")
    with transaction.atomic():
        try:
            attachment = HealthAttachment.objects.select_for_update().get(pk=attachment_id)
        except HealthAttachment.DoesNotExist:
            raise ValidationError("附件不存在")
        if getattr(attachment, field) == value:
            raise ValidationError("附件已经是该状态")
        setattr(attachment, field, value)
        attachment.save(update_fields=[field])
        HealthAccessLog.objects.create(attachment=attachment, requested_id=attachment.pk, user=actor,
                                       action=action, result="allowed", reason="admin_change", note=note)
        return attachment


def download_denial_reason(*, user, attachment):
    """返回 None 表示允许；否则为固定原因码。每次请求重新判权。"""
    if attachment is None:
        return "not_found"
    if user is None or not user.is_authenticated:
        return "anonymous"
    if not user.is_active:
        return "inactive"
    revision = attachment.revision
    record = revision.record
    if attachment.is_archived or record.is_archived:
        return None if (user.is_superuser and user.is_staff) else "archived"
    if user.is_staff:
        return None
    if not attachment.recipient_visible:
        return "not_opened"
    if record.current_revision_id != revision.pk:
        return "old_revision"
    if revision_state(revision) != "verified":
        return "not_verified"
    if not AdoptionApplication.objects.filter(user=user, pet_id=record.pet_id,
                                              status__in=["approved", "completed"]).exists():
        return "no_application"
    return None


def can_download_attachment(*, user, attachment):
    return download_denial_reason(user=user, attachment=attachment) is None


def pet_visible_to(user, pet):
    """与详情页相同：已下架宠物只对启用中的管理员或已申请过该宠物的启用用户可见。"""
    if pet.status != "offline":
        return True
    if user is None or not user.is_authenticated or not user.is_active:
        return False
    return user.is_staff or AdoptionApplication.objects.filter(user=user, pet=pet).exists()


def pet_health_events(pet):
    """全部未归档事件，各取自身当前版本；日期降序、未知日期置后，再按创建时间与主键降序。"""
    records = list(pet.health_records.filter(is_archived=False, current_revision__isnull=False)
                   .select_related("current_revision"))
    records.sort(key=lambda r: (r.created_at, r.pk), reverse=True)
    records.sort(key=lambda r: r.current_revision.occurred_on or date.min, reverse=True)
    records.sort(key=lambda r: r.current_revision.occurred_on is None)
    return records


def public_events(pet, user=None):
    """公开摘要只含固定字段；附件链接只给当前有权下载的用户。"""
    events = []
    for record in pet_health_events(pet):
        revision = record.current_revision
        state = revision_state(revision)
        downloads = []
        if user is not None and user.is_authenticated:
            downloads = [a for a in revision.attachments.filter(is_archived=False)
                         if can_download_attachment(user=user, attachment=a)]
        events.append({"event": EVENT_LABELS[record.event_type], "occurred_on": revision.occurred_on,
                       "source": SOURCE_LABELS[revision.source_kind], "institution": revision.institution_name,
                       "state": state, "state_label": STATE_LABELS[state], "version": revision.version,
                       "downloads": [{"pk": a.pk, "kind": "PDF" if a.content_type == "application/pdf" else "图片"}
                                     for a in downloads]})
    return events


def _yes_no(value):
    return "未知" if value is None else ("是" if value else "否")


def legacy_health(pet):
    """旧布尔字段三态展示：是 / 否 / 未知；不推断为临床证明，也不生成健康记录。"""
    return [("疫苗", _yes_no(pet.vaccinated)), ("绝育", _yes_no(pet.sterilized))]
