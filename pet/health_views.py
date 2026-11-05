"""P4 健康档案页面：公开摘要、附件下载（逐请求判权并先写日志）与后台录入/修订/核验/归档。"""
from functools import wraps
from pathlib import Path

from django.conf import settings
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import DatabaseError
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from . import health
from .console import staff_required
from .health_forms import (AttachmentActionForm, HealthArchiveForm, HealthCreateForm, HealthReviewForm,
                           HealthReviseForm)
from .models import HealthAccessLog, HealthAttachment, HealthRecord, Pet


def limit_request_size(view):
    """请求体超过附件总上限时，在解析表单之前直接拒绝。"""
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        try:
            length = int(request.META.get("CONTENT_LENGTH") or 0)
        except ValueError:
            length = 0
        if length > settings.HEALTH_MAX_REQUEST_BYTES:
            return HttpResponse("上传内容过大：每个版本最多 5 个附件，单个不超过 10 MB。", status=413)
        return view(request, *args, **kwargs)
    return wrapped


# ---------- 公开摘要 ----------

@require_GET
def pet_health_summary(request, pet_code):
    pet = get_object_or_404(Pet, pet_code=pet_code)
    if not health.pet_visible_to(request.user, pet):
        raise Http404("宠物已下架")
    return render(request, "health_summary.html", {
        "pet": pet, "events": health.public_events(pet, request.user),
        "legacy": health.legacy_health(pet), "disclaimer": health.DISCLAIMER})


# ---------- 下载 ----------

def _serve(request, pk):
    attachment = HealthAttachment.objects.select_related("revision__record").filter(pk=pk).first()
    user = request.user if request.user.is_authenticated else None
    reason = health.download_denial_reason(user=request.user, attachment=attachment)
    try:
        # 先写日志：日志写不进去就不发送附件（失败关闭）。
        HealthAccessLog.objects.create(attachment=attachment, requested_id=pk, user=user, action="download",
                                       result="denied" if reason else "allowed", reason=reason or "")
    except DatabaseError:
        return HttpResponse("暂时无法下载，请稍后再试。", status=503)
    if reason:
        raise Http404("附件不存在")
    handle = attachment.file.storage.open(attachment.file.name, "rb")
    response = FileResponse(handle, as_attachment=True, filename=Path(attachment.file.name).name,
                            content_type=attachment.content_type)
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "private, no-store"
    return response


@require_GET
def attachment_download(request, pk):
    return _serve(request, pk)


@staff_required
@require_GET
def console_download(request, pk):
    return _serve(request, pk)


# ---------- 后台 ----------

def _pet_context(pet, **extra):
    return {"pet": pet, "section": "pets", **extra}


def _record_context(record, **extra):
    revisions = list(record.revisions.select_related("entered_by").prefetch_related(
        "verifications__reviewed_by", "attachments").order_by("-version"))
    for revision in revisions:
        revision.state = health.revision_state(revision)
        revision.state_label = health.STATE_LABELS[revision.state]
    current = record.current_revision
    context = {
        "record": record, "pet": record.pet, "section": "pets", "revisions": revisions,
        "current": current, "current_state": health.revision_state(current),
        "current_state_label": health.STATE_LABELS[health.revision_state(current)], "disclaimer": health.DISCLAIMER,
        "record_logs": record.logs.select_related("actor").order_by("-pk"),
        "access_logs": HealthAccessLog.objects.filter(attachment__revision__record=record)
                       .select_related("user", "attachment").order_by("-pk")[:50],
        "revise_form": HealthReviseForm(initial=HealthReviseForm.initial_for(current),
                                        attachments=current.attachments.filter(is_archived=False)),
        "review_form": HealthReviewForm(initial={"expected_revision_id": current.pk}),
        "archive_form": HealthArchiveForm(),
    }
    context.update(extra)
    return context


@staff_required
@require_GET
def console_health_list(request, pk):
    pet = get_object_or_404(Pet, pk=pk)
    records = list(pet.health_records.select_related("current_revision", "created_by").order_by("-created_at", "-pk"))
    for record in records:
        record.state_label = health.STATE_LABELS[health.revision_state(record.current_revision)]
    return render(request, "console/health/list.html", _pet_context(pet, records=records))


@staff_required
@limit_request_size
@require_http_methods(["GET", "POST"])
def console_health_new(request, pk):
    pet = get_object_or_404(Pet, pk=pk)
    form = HealthCreateForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        try:
            record = health.create_health_record(actor=request.user, pet=pet,
                                                 event_type=form.cleaned_data["event_type"],
                                                 data=form.service_data(), files=form.cleaned_data["files"])
        except ValidationError as exc:
            form.add_error(None, exc)
        else:
            messages.success(request, "已新增健康记录，等待另一名管理员核验。")
            return redirect("pet:console_health_detail", pk=record.pk)
    return render(request, "console/health/form.html", _pet_context(pet, form=form, mode="create"))


@staff_required
@require_GET
def console_health_detail(request, pk):
    record = get_object_or_404(HealthRecord.objects.select_related("pet", "current_revision"), pk=pk)
    return render(request, "console/health/detail.html", _record_context(record))


def _detail_error(request, record, message, status, **forms):
    record.refresh_from_db()
    context = _record_context(record, error=message, **forms)
    return render(request, "console/health/detail.html", context, status=status)


@staff_required
@limit_request_size
@require_http_methods(["GET", "POST"])
def console_health_revise(request, pk):
    record = get_object_or_404(HealthRecord.objects.select_related("pet", "current_revision"), pk=pk)
    attachments = record.current_revision.attachments.filter(is_archived=False)
    if request.method == "GET":
        form = HealthReviseForm(initial=HealthReviseForm.initial_for(record.current_revision), attachments=attachments)
        return render(request, "console/health/form.html", {**_record_context(record), "form": form, "mode": "revise"})
    # 先比较版本再校验附件：旧页面勾选的是旧版本附件，按当前版本校验会被误判为 400。
    # 服务层仍在行锁内二次检查，防止这里与保存之间的竞态。
    submitted = request.POST.get("expected_revision_id", "")
    if submitted.isdigit() and int(submitted) != record.current_revision_id:
        return _detail_error(request, record, "页面内容已过期，请刷新后再操作。", 409)
    form = HealthReviseForm(request.POST, request.FILES, attachments=attachments)
    if form.is_valid():
        try:
            health.revise_health_record(actor=request.user, record_id=record.pk,
                                        expected_revision_id=form.cleaned_data["expected_revision_id"],
                                        data=form.service_data(), files=form.cleaned_data["files"],
                                        change_reason=form.cleaned_data["change_reason"])
        except health.HealthConflict:
            return _detail_error(request, record, "页面内容已过期，请刷新后再操作。", 409)
        except ValidationError as exc:
            form.add_error(None, exc)
        else:
            messages.success(request, "已保存新版本；新版本需要重新核验。")
            return redirect("pet:console_health_detail", pk=record.pk)
    return render(request, "console/health/form.html", {**_record_context(record), "form": form, "mode": "revise"},
                  status=400)


@staff_required
@require_POST
def console_health_review(request, pk):
    record = get_object_or_404(HealthRecord.objects.select_related("pet", "current_revision"), pk=pk)
    form = HealthReviewForm(request.POST)
    if not form.is_valid():
        return _detail_error(request, record, "请填写核验结论和说明。", 400, review_form=form)
    try:
        health.review_health_revision(actor=request.user, record_id=record.pk,
                                      expected_revision_id=form.cleaned_data["expected_revision_id"],
                                      decision=form.cleaned_data["decision"], note=form.cleaned_data["note"])
    except health.HealthConflict:
        return _detail_error(request, record, "页面内容已过期，请刷新后再操作。", 409)
    except PermissionDenied as exc:
        return _detail_error(request, record, str(exc), 403)
    except ValidationError as exc:
        return _detail_error(request, record, "；".join(exc.messages), 400)
    messages.success(request, "已记录核验结论。")
    return redirect("pet:console_health_detail", pk=record.pk)


@staff_required
@require_POST
def console_health_archive(request, pk):
    record = get_object_or_404(HealthRecord.objects.select_related("pet", "current_revision"), pk=pk)
    form = HealthArchiveForm(request.POST)
    if not form.is_valid():
        return _detail_error(request, record, "请填写归档或恢复的原因。", 400, archive_form=form)
    try:
        health.set_health_archived(actor=request.user, record_id=record.pk, archived=not record.is_archived,
                                   reason=form.cleaned_data["reason"])
    except ValidationError as exc:
        return _detail_error(request, record, "；".join(exc.messages), 400)
    messages.success(request, "已恢复记录。" if record.is_archived else "已归档记录。")
    return redirect("pet:console_health_detail", pk=record.pk)


@staff_required
@require_POST
def console_health_attachment(request, pk):
    attachment = get_object_or_404(HealthAttachment.objects.select_related("revision__record"), pk=pk)
    record = attachment.revision.record
    form = AttachmentActionForm(request.POST)
    if not form.is_valid():
        return _detail_error(request, record, "未知的附件操作。", 400)
    try:
        health.set_attachment_flag(actor=request.user, attachment_id=pk, action=form.cleaned_data["action"],
                                   reason=form.cleaned_data["reason"])
    except ValidationError as exc:
        return _detail_error(request, record, "；".join(exc.messages), 400)
    messages.success(request, "已更新附件状态。")
    return redirect("pet:console_health_detail", pk=record.pk)
