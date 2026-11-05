"""P4 健康记录、修订、核验、私有附件与权限（H04–H16 及方案第 11 节补充）。

附件写入每个用例自己的临时 PRIVATE_MEDIA_ROOT；所有资料只进测试库。
"""
import os
import tempfile
import time
from datetime import date, timedelta
from io import BytesIO, StringIO
from pathlib import Path
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, SuspiciousFileOperation, ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.db import DatabaseError, IntegrityError, transaction
from django.test import TestCase, TransactionTestCase, override_settings, skipUnlessDBFeature
from django.urls import reverse
from PIL import Image

from . import health
from .models import (AdoptionApplication, HealthAccessLog, HealthAttachment, HealthFileCleanup,
                     HealthRecord, HealthRecordLog, HealthRecordRevision, HealthVerification, Pet)
from .services import approve_application, cancel_application

User = get_user_model()


def pdf_bytes(js=False, attachment=False, encrypt=False):
    from pypdf import PdfWriter
    writer = PdfWriter()
    writer.add_blank_page(width=72, height=72)
    if js:
        writer.add_js("app.alert('x');")
    if attachment:
        writer.add_attachment("inside.txt", b"hidden")
    if encrypt:
        writer.encrypt("pw")
    buffer = BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def png_bytes(size=(8, 6), mode="RGB"):
    buffer = BytesIO()
    Image.new(mode, size).save(buffer, format="PNG")
    return buffer.getvalue()


def upload(name, content):
    return SimpleUploadedFile(name, content, content_type="application/octet-stream")


def drain(response):
    """读完流式下载：测试客户端会在读完时安全关闭；手动 close() 会触发关闭数据库连接。"""
    return b"".join(response.streaming_content)


def data(**overrides):
    values = {"date_known": True, "occurred_on": date(2026, 3, 1), "source_kind": "institution",
              "institution_name": "示例动物医院", "summary": "内部摘要：第一针", "internal_note": "内部备注A"}
    values.update(overrides)
    return values


class PrivateRootMixin:
    def use_private_root(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.private = Path(folder.name) / "private"
        override = override_settings(PRIVATE_MEDIA_ROOT=self.private)
        override.enable()
        self.addCleanup(override.disable)


class HealthBase(PrivateRootMixin, TestCase):
    def setUp(self):
        self.use_private_root()
        self.entrant = User.objects.create_user("p4-entrant", password="pw", is_staff=True)
        self.reviewer = User.objects.create_user("p4-reviewer", password="pw", is_staff=True)
        self.root = User.objects.create_user("p4-root", password="pw", is_staff=True, is_superuser=True)
        self.member = User.objects.create_user("p4-member", password="pw", phone="13912345678")
        self.applicant = User.objects.create_user("p4-applicant", password="pw")
        self.pet = Pet.objects.create(name="档案猫", pet_type="cat", vaccinated=True, sterilized=False)

    def record(self, files=(), pet=None, event_type="vaccine", actor=None, **overrides):
        return health.create_health_record(actor=actor or self.entrant, pet=pet or self.pet, event_type=event_type,
                                           data=data(**overrides), files=list(files))

    def verify(self, record, actor=None, decision="verified", note="材料与原件一致"):
        record.refresh_from_db()
        return health.review_health_revision(actor=actor or self.reviewer, record_id=record.pk,
                                             expected_revision_id=record.current_revision_id,
                                             decision=decision, note=note)

    def revise(self, record, actor=None, files=(), reason="补充机构名称", extra=None, **overrides):
        record.refresh_from_db()
        return health.revise_health_record(actor=actor or self.entrant, record_id=record.pk,
                                           expected_revision_id=record.current_revision_id,
                                           data={**data(**overrides), **(extra or {})}, files=list(files),
                                           change_reason=reason)

    def approve(self, user=None):
        application = AdoptionApplication.objects.create(user=user or self.applicant, pet=self.pet, reason="想领养")
        approve_application(application.pk, self.reviewer)
        return application

    def stored_files(self):
        return sorted(p for p in self.private.rglob("*") if p.is_file()) if self.private.exists() else []


class HealthRecordTests(HealthBase):
    def test_h04_unknown_unverified_verified_rejected_revoked_have_distinct_text(self):
        self.assertEqual(health.pet_health_events(self.pet), [])
        record = self.record()

        def state():
            return health.revision_state(HealthRecord.objects.get(pk=record.pk).current_revision)

        self.assertEqual(state(), "unverified")
        self.verify(record)
        self.assertEqual(state(), "verified")
        self.verify(record, decision="revoked", note="原件需重新确认")
        self.assertEqual(state(), "revoked")
        self.verify(record, decision="rejected", note="机构印章不清")
        self.assertEqual(state(), "rejected")
        labels = health.STATE_LABELS
        self.assertEqual(len({labels[k] for k in ("unknown", "unverified", "verified", "rejected", "revoked")}), 5)
        self.assertEqual(labels["revoked"], "核验已撤销、待复核")

    def test_h05_unknown_date_must_be_explicit(self):
        with self.assertRaises(ValidationError):
            self.record(date_known=False, occurred_on=date(2026, 1, 1))
        with self.assertRaises(ValidationError):
            self.record(date_known=True, occurred_on=None)
        record = self.record(date_known=False, occurred_on=None)
        self.assertIsNone(record.current_revision.occurred_on)
        with self.assertRaises(IntegrityError), transaction.atomic():
            HealthRecordRevision.objects.bulk_create([HealthRecordRevision(
                record=record, version=9, date_known=False, occurred_on=date(2026, 1, 1),
                source_kind="unknown", entered_by=self.entrant)])

    def test_h06_legacy_booleans_create_no_records(self):
        self.assertEqual(HealthRecord.objects.count(), 0)
        self.assertEqual(health.legacy_health(self.pet), [("疫苗", "是"), ("绝育", "否")])
        unknown = Pet.objects.create(name="未知猫", pet_type="cat", vaccinated=None, sterilized=None)
        self.assertEqual(health.legacy_health(unknown), [("疫苗", "未知"), ("绝育", "未知")])

    def test_h07_revision_is_append_only_and_resets_verification(self):
        record = self.record()
        first = record.current_revision
        self.verify(record)
        second = self.revise(record, actor=self.reviewer, institution_name="第二家医院")
        record.refresh_from_db()
        self.assertEqual((second.version, record.current_revision_id), (2, second.pk))
        self.assertEqual(health.revision_state(second), "unverified")
        first.refresh_from_db()
        self.assertEqual((first.institution_name, first.entered_by, first.version), ("示例动物医院", self.entrant, 1))
        first.institution_name = "篡改"
        with self.assertRaises(ValidationError):
            first.save()
        with self.assertRaises(ValidationError):
            first.delete()
        with self.assertRaises(ValidationError):
            self.revise(record, reason="")
        with self.assertRaises(ValidationError):
            self.revise(record, reason="改类型", extra={"event_type": "deworm"})
        record.refresh_from_db()
        self.assertEqual((record.event_type, record.current_revision_id), ("vaccine", second.pk))

    def test_h08_entrant_cannot_verify_own_revision(self):
        record = self.record()
        with self.assertRaises(PermissionDenied):
            self.verify(record, actor=self.entrant)
        with self.assertRaises(ValidationError):
            self.verify(record, decision="rejected", note="")
        with self.assertRaises(PermissionDenied):
            self.verify(record, actor=self.member)
        self.reviewer.is_active = False
        self.reviewer.save()
        with self.assertRaises(PermissionDenied):
            self.verify(record)
        self.assertFalse(HealthVerification.objects.exists())
        self.assertEqual(self.verify(record, actor=self.root).decision, "verified")

    def test_superuser_entrant_also_cannot_verify_own(self):
        record = self.record(actor=self.root, event_type="checkup")
        with self.assertRaises(PermissionDenied):
            self.verify(record, actor=self.root)

    def test_single_admin_can_enter_and_record_stays_unverified(self):
        User.objects.exclude(pk=self.entrant.pk).update(is_staff=False, is_superuser=False)
        record = self.record()
        self.assertEqual(health.revision_state(record.current_revision), "unverified")
        self.assertEqual(User.objects.filter(is_staff=True).count(), 1)

    def test_stale_expected_revision_conflicts_and_old_version_cannot_be_reviewed(self):
        record = self.record()
        old = record.current_revision_id
        self.revise(record)
        with self.assertRaises(health.HealthConflict):
            health.revise_health_record(actor=self.entrant, record_id=record.pk, expected_revision_id=old,
                                        data=data(), files=[], change_reason="过期页面")
        with self.assertRaises(health.HealthConflict):
            health.review_health_revision(actor=self.reviewer, record_id=record.pk, expected_revision_id=old,
                                          decision="verified", note="旧版本")
        self.assertEqual(HealthRecordRevision.objects.filter(record=record).count(), 2)

    def test_revision_pointer_cannot_cross_records(self):
        one, two = self.record(), self.record()
        one.current_revision = two.current_revision
        with self.assertRaises(ValidationError):
            one.save()

    def test_archive_requires_reason_and_logs_both_directions(self):
        record = self.record()
        with self.assertRaises(ValidationError):
            health.set_health_archived(actor=self.entrant, record_id=record.pk, archived=True, reason="")
        with self.assertRaises(PermissionDenied):
            health.set_health_archived(actor=self.member, record_id=record.pk, archived=True, reason="x")
        health.set_health_archived(actor=self.entrant, record_id=record.pk, archived=True, reason="类型选错，见新记录")
        self.assertEqual(health.pet_health_events(self.pet), [])
        health.set_health_archived(actor=self.reviewer, record_id=record.pk, archived=False, reason="误归档")
        logs = list(HealthRecordLog.objects.filter(record=record, action__in=["archive", "restore"])
                    .order_by("pk").values_list("action", "from_state", "to_state", "actor__username"))
        self.assertEqual(logs, [("archive", "active", "archived", "p4-entrant"),
                                ("restore", "archived", "active", "p4-reviewer")])
        self.assertEqual(health.pet_health_events(self.pet)[0].pk, record.pk)

    def test_multiple_events_per_type_sorted_with_unknown_dates_last(self):
        a = self.record(occurred_on=date(2025, 1, 1))
        b = self.record(occurred_on=date(2026, 5, 1))
        c = self.record(date_known=False, occurred_on=None)
        d = self.record(occurred_on=date(2026, 5, 1))
        archived = self.record(occurred_on=date(2027, 1, 1))
        health.set_health_archived(actor=self.entrant, record_id=archived.pk, archived=True, reason="重复录入")
        self.assertEqual([r.pk for r in health.pet_health_events(self.pet)], [d.pk, b.pk, a.pk, c.pk])

    def test_institution_name_rejects_contact_details(self):
        for bad in ("张医生 13800000000", "联系 a@b.com"):
            with self.subTest(bad=bad), self.assertRaises(ValidationError):
                self.record(institution_name=bad)

    def test_django_admin_history_is_read_only(self):
        from django.contrib import admin as django_admin
        from django.test import RequestFactory
        request = RequestFactory().get("/")
        request.user = self.root
        for model in (HealthRecordRevision, HealthVerification, HealthAttachment, HealthAccessLog, HealthRecordLog):
            model_admin = django_admin.site._registry[model]
            self.assertFalse(model_admin.has_add_permission(request))
            self.assertFalse(model_admin.has_change_permission(request))
            self.assertFalse(model_admin.has_delete_permission(request))
        record_admin = django_admin.site._registry[HealthRecord]
        self.assertFalse(record_admin.has_delete_permission(request))
        self.assertFalse(record_admin.has_add_permission(request))
        self.assertFalse(record_admin.has_change_permission(request))


class HealthUploadTests(HealthBase):
    def test_valid_pdf_and_png_are_stored_privately_with_random_names(self):
        record = self.record(files=[upload("报告 张三 13800000000.pdf", pdf_bytes()), upload("照片.png", png_bytes())])
        attachments = list(record.current_revision.attachments.all())
        self.assertEqual(len(attachments), 2)
        for attachment in attachments:
            self.assertRegex(Path(attachment.file.name).name, r"^[0-9a-f]{32}\.(pdf|png)$")
            self.assertNotIn("13800000000", attachment.file.name)
            self.assertEqual(attachment.retention_review_on, attachment.uploaded_at.date() + timedelta(days=365))
            self.assertFalse(attachment.recipient_visible)
            path = Path(attachment.file.path).resolve()
            self.assertTrue(path.is_relative_to(self.private.resolve()))
            self.assertFalse(path.is_relative_to(Path(settings.MEDIA_ROOT).resolve()))
        pdf = record.current_revision.attachments.get(content_type="application/pdf")
        self.assertEqual(pdf.original_name, "报告 张三 13800000000.pdf")
        self.assertEqual(len(pdf.sha256), 64)

    def test_h12_rejects_fakes_oversize_and_too_many_without_writing(self):
        bad = [
            ("text.pdf", b"hello, not a pdf"),
            ("fake.pdf", b"%PDF-1.7\n this is not really a pdf"),
            ("broken.pdf", pdf_bytes()[:60]),
            ("enc.pdf", pdf_bytes(encrypt=True)),
            ("js.pdf", pdf_bytes(js=True)),
            ("embedded.pdf", pdf_bytes(attachment=True)),
            ("app.png", b"MZ\x90\x00\x03\x00\x00\x00" + b"\x00" * 64),
            ("broken.png", png_bytes()[:30]),
            ("huge.png", png_bytes(size=(6000, 5000), mode="1")),
            ("big.pdf", b"%PDF-" + b"0" * (10 * 1024 * 1024)),
            ("pic.gif", b"GIF89a" + b"\x00" * 20),
        ]
        for name, content in bad:
            with self.subTest(name=name), self.assertRaises(ValidationError):
                self.record(files=[upload(name, content)])
        with self.assertRaises(ValidationError):
            self.record(files=[upload(f"{i}.png", png_bytes()) for i in range(6)])
        self.assertEqual(self.stored_files(), [])
        self.assertEqual(HealthRecord.objects.count(), 0)

    def test_disk_failure_mid_write_rolls_back_and_cleans(self):
        storage = HealthAttachment._meta.get_field("file").storage
        original = storage._save
        calls = []

        def flaky(name, content):
            calls.append(name)
            if len(calls) == 2:
                raise OSError("模拟磁盘写入失败")
            return original(name, content)

        with patch.object(storage, "_save", side_effect=flaky), self.assertRaises(OSError):
            self.record(files=[upload("a.png", png_bytes()), upload("b.png", png_bytes())])
        self.assertEqual(self.stored_files(), [])
        self.assertEqual(HealthRecord.objects.count(), 0)

    def test_database_failure_after_write_cleans_files_and_records_cleanup_failure(self):
        storage = HealthAttachment._meta.get_field("file").storage
        with patch.object(HealthAttachment, "save", side_effect=DatabaseError("模拟数据库失败")), \
                self.assertRaises(DatabaseError):
            self.record(files=[upload("a.png", png_bytes())])
        self.assertEqual(self.stored_files(), [])
        with patch.object(HealthAttachment, "save", side_effect=DatabaseError("模拟数据库失败")), \
                patch.object(storage, "delete", side_effect=OSError("删不掉")), self.assertRaises(DatabaseError):
            self.record(files=[upload("b.png", png_bytes())])
        self.assertEqual(HealthFileCleanup.objects.count(), 1)
        self.assertEqual(len(self.stored_files()), 1)

    def test_revision_keeps_selected_attachments_as_new_copies(self):
        record = self.record(files=[upload("a.pdf", pdf_bytes()), upload("b.png", png_bytes())])
        old = list(record.current_revision.attachments.order_by("pk"))
        health.set_attachment_flag(actor=self.entrant, attachment_id=old[0].pk, action="visible_on")
        second = self.revise(record, files=[upload("c.png", png_bytes())], reason="补报告",
                             extra={"retained_attachment_ids": [old[0].pk]})
        copies = list(second.attachments.order_by("pk"))
        self.assertEqual(len(copies), 2)
        self.assertEqual(copies[0].sha256, old[0].sha256)
        self.assertNotEqual(copies[0].file.name, old[0].file.name)
        self.assertFalse(any(a.recipient_visible for a in copies))
        self.assertEqual(HealthAttachment.objects.filter(revision=old[0].revision).count(), 2)
        foreign = self.record(files=[upload("x.png", png_bytes())]).current_revision.attachments.get().pk
        for retained, files in (([foreign], []), ([c.pk for c in copies],
                                                  [upload(f"{i}.png", png_bytes()) for i in range(4)])):
            with self.subTest(retained=retained), self.assertRaises(ValidationError):
                self.revise(record, files=files, reason="越界", extra={"retained_attachment_ids": retained})
        storage = HealthAttachment._meta.get_field("file").storage
        before = len(self.stored_files())
        with patch.object(storage, "open", side_effect=OSError("复制失败")), self.assertRaises(OSError):
            self.revise(record, files=[upload("d.png", png_bytes())], reason="复制失败",
                        extra={"retained_attachment_ids": [copies[0].pk]})
        self.assertEqual(len(self.stored_files()), before)
        self.assertEqual(HealthRecordRevision.objects.filter(record=record).count(), 2)

    def test_h11_private_storage_has_no_url_and_rejects_traversal(self):
        storage = HealthAttachment._meta.get_field("file").storage
        with self.assertRaises(NotImplementedError):
            storage.url("x.pdf")
        with self.assertRaises(SuspiciousFileOperation):
            storage.path("../../escape.pdf")
        name = self.record(files=[upload("a.pdf", pdf_bytes())]).current_revision.attachments.get().file.name
        self.assertEqual(self.client.get("/media/" + name).status_code, 404)
        self.assertEqual(self.client.get("/media/../private_media/" + name).status_code, 404)

    def test_h11_system_check_rejects_private_root_inside_public_dirs(self):
        from .health_storage import check_private_media_root
        with override_settings(PRIVATE_MEDIA_ROOT=Path(settings.MEDIA_ROOT) / "private"):
            self.assertEqual([e.id for e in check_private_media_root(None)], ["pet.E001"])
        with override_settings(PRIVATE_MEDIA_ROOT=Path(settings.STATIC_ROOT) / "private"):
            self.assertEqual([e.id for e in check_private_media_root(None)], ["pet.E001"])
        self.assertEqual(check_private_media_root(None), [])


class HealthDownloadTests(HealthBase):
    def setUp(self):
        super().setUp()
        self.rec = self.record(files=[upload("报告-原名.pdf", pdf_bytes())])
        self.attachment = self.rec.current_revision.attachments.get()
        self.url = reverse("pet:health_attachment", args=[self.attachment.pk])

    def open_to_applicant(self):
        self.verify(self.rec)
        health.set_attachment_flag(actor=self.entrant, attachment_id=self.attachment.pk, action="visible_on")
        return self.approve()

    def denied(self, user=None, url=None):
        if user:
            self.client.force_login(user)
        before = HealthAccessLog.objects.filter(result="denied").count()
        response = self.client.get(url or self.url)
        self.assertEqual(response.status_code, 404)
        self.assertEqual(HealthAccessLog.objects.filter(result="denied").count(), before + 1)
        self.client.logout()

    def test_h09_anonymous_member_and_rejected_applicant_get_404_with_log(self):
        self.open_to_applicant()
        self.denied()
        log = HealthAccessLog.objects.filter(result="denied").latest("pk")
        self.assertIsNone(log.user)
        self.assertEqual(log.requested_id, self.attachment.pk)
        self.denied(self.member)
        rejected = User.objects.create_user("p4-rejected")
        AdoptionApplication.objects.create(user=rejected, pet=self.pet, reason="x", status="rejected")
        self.denied(rejected)
        self.denied(self.member, reverse("pet:health_attachment", args=[999999]))
        missing = HealthAccessLog.objects.latest("pk")
        self.assertIsNone(missing.attachment)
        self.assertEqual(missing.requested_id, 999999)

    def test_h10_applicant_downloads_only_current_verified_visible_attachment(self):
        self.open_to_applicant()
        self.client.force_login(self.applicant)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(b"".join(response.streaming_content)[:5], b"%PDF-")
        self.client.logout()
        other_pet = Pet.objects.create(name="别的猫", pet_type="cat")
        other = self.record(pet=other_pet, files=[upload("o.pdf", pdf_bytes())])
        self.verify(other)
        other_attachment = other.current_revision.attachments.get()
        health.set_attachment_flag(actor=self.entrant, attachment_id=other_attachment.pk, action="visible_on")
        self.denied(self.applicant, reverse("pet:health_attachment", args=[other_attachment.pk]))
        health.set_attachment_flag(actor=self.entrant, attachment_id=self.attachment.pk, action="visible_off")
        self.denied(self.applicant)
        health.set_attachment_flag(actor=self.entrant, attachment_id=self.attachment.pk, action="visible_on")
        self.verify(self.rec, decision="revoked", note="待复核")
        self.denied(self.applicant)
        self.verify(self.rec)
        self.revise(self.rec, actor=self.reviewer)
        self.denied(self.applicant)  # 旧版本附件

    def test_h10_inactive_archive_and_cancel_remove_access_immediately(self):
        application = self.open_to_applicant()
        self.client.force_login(self.applicant)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        drain(response)
        self.client.logout()
        self.applicant.is_active = False
        self.applicant.save()
        self.denied(self.applicant)
        self.assertFalse(health.can_download_attachment(user=self.applicant, attachment=self.attachment))
        self.applicant.is_active = True
        self.applicant.save()
        health.set_health_archived(actor=self.entrant, record_id=self.rec.pk, archived=True, reason="归档测试")
        self.denied(self.applicant)
        health.set_health_archived(actor=self.entrant, record_id=self.rec.pk, archived=False, reason="恢复")
        cancel_application(application.pk, self.reviewer, "管理员代为取消")
        self.denied(self.applicant)

    def test_h13_admin_download_headers_and_random_filename(self):
        self.client.force_login(self.entrant)
        response = self.client.get(reverse("pet:console_health_download", args=[self.attachment.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertIn("attachment;", response["Content-Disposition"])
        self.assertNotIn("原名", response["Content-Disposition"])
        self.assertRegex(response["Content-Disposition"], r'filename="[0-9a-f]{32}\.pdf"')
        self.assertEqual(response["X-Content-Type-Options"], "nosniff")
        self.assertIn("no-store", response["Cache-Control"])
        self.assertIn("private", response["Cache-Control"])
        drain(response)
        self.assertEqual(HealthAccessLog.objects.filter(result="allowed", user=self.entrant).count(), 1)
        self.client.force_login(self.applicant)
        self.assertEqual(self.client.get(reverse("pet:console_health_download",
                                                 args=[self.attachment.pk])).status_code, 403)

    def test_h15_archived_attachment_only_for_active_superuser(self):
        health.set_attachment_flag(actor=self.entrant, attachment_id=self.attachment.pk, action="archive",
                                   reason="重复上传")
        url = reverse("pet:console_health_download", args=[self.attachment.pk])
        self.client.force_login(self.reviewer)
        self.assertEqual(self.client.get(url).status_code, 404)
        self.client.force_login(self.root)
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        drain(response)
        health.set_attachment_flag(actor=self.entrant, attachment_id=self.attachment.pk, action="restore",
                                   reason="误操作")
        actions = list(HealthAccessLog.objects.filter(attachment=self.attachment, action__in=["archive", "restore"])
                       .order_by("pk").values_list("action", flat=True))
        self.assertEqual(actions, ["archive", "restore"])
        with self.assertRaises(ValidationError):
            health.set_attachment_flag(actor=self.entrant, attachment_id=self.attachment.pk, action="archive")
        self.root.is_active = False
        self.root.save()
        self.assertFalse(health.can_download_attachment(user=self.root, attachment=self.attachment))

    def test_visibility_toggle_is_logged(self):
        health.set_attachment_flag(actor=self.entrant, attachment_id=self.attachment.pk, action="visible_on")
        health.set_attachment_flag(actor=self.entrant, attachment_id=self.attachment.pk, action="visible_off")
        self.assertEqual(list(HealthAccessLog.objects.filter(attachment=self.attachment).order_by("pk")
                              .values_list("action", flat=True)), ["visible_on", "visible_off"])
        with self.assertRaises(PermissionDenied):
            health.set_attachment_flag(actor=self.member, attachment_id=self.attachment.pk, action="visible_on")

    def test_log_failure_fails_closed(self):
        self.client.force_login(self.entrant)
        with patch.object(HealthAccessLog.objects, "create", side_effect=DatabaseError("日志不可写")):
            response = self.client.get(reverse("pet:console_health_download", args=[self.attachment.pk]))
        self.assertNotEqual(response.status_code, 200)
        self.assertFalse(getattr(response, "streaming", False))

    def test_h14_public_pages_hide_internal_fields(self):
        self.verify(self.rec)
        for url in (reverse("pet:pet_detail", args=[self.pet.pk]),
                    reverse("pet:pet_health_summary", args=[self.pet.pet_code])):
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertContains(response, "已核验")
                self.assertContains(response, "示例动物医院")
                self.assertContains(response, self.pet.pet_code)
                self.assertContains(response, "已核验只说明材料经过核查，不代表健康保证")
                for secret in ("内部备注A", "内部摘要：第一针", "p4-entrant", "p4-reviewer", "报告-原名",
                               "13912345678", self.attachment.file.name):
                    self.assertNotContains(response, secret)

    def test_h06_detail_labels_legacy_values_unverified(self):
        response = self.client.get(reverse("pet:pet_detail", args=[self.pet.pk]))
        self.assertContains(response, "旧资料（来源未知、未核验）")
        self.assertNotContains(response, "疫苗：已接种")

    def test_offline_pet_summary_follows_detail_visibility(self):
        self.pet.status = "offline"
        self.pet.save()
        url = reverse("pet:pet_health_summary", args=[self.pet.pet_code])
        self.assertEqual(self.client.get(url).status_code, 404)
        self.client.force_login(self.member)
        self.assertEqual(self.client.get(url).status_code, 404)
        AdoptionApplication.objects.create(user=self.member, pet=self.pet, reason="已申请")
        self.assertEqual(self.client.get(url).status_code, 200)
        self.member.is_active = False
        self.member.save()
        self.client.force_login(self.entrant)
        self.assertEqual(self.client.get(url).status_code, 200)
        self.assertEqual(self.client.get(reverse("pet:pet_health_summary", args=["HG-0000000000"])).status_code, 404)

    def test_applicant_sees_download_link_on_detail_only_when_allowed(self):
        link = reverse("pet:health_attachment", args=[self.attachment.pk])
        self.client.force_login(self.applicant)
        self.assertNotContains(self.client.get(reverse("pet:pet_detail", args=[self.pet.pk])), link)
        self.open_to_applicant()
        self.assertContains(self.client.get(reverse("pet:pet_detail", args=[self.pet.pk])), link)


class HealthConsoleTests(HealthBase):
    def test_full_flow_entrant_then_reviewer_via_console(self):
        self.client.force_login(self.entrant)
        new_url = reverse("pet:console_health_new", args=[self.pet.pk])
        self.assertEqual(self.client.get(new_url).status_code, 200)
        response = self.client.post(new_url, {
            "event_type": "vaccine", "occurred_on": "2026-03-01", "source_kind": "institution",
            "institution_name": "示例动物医院", "summary": "第一针", "internal_note": "",
            "files": [upload("r.pdf", pdf_bytes())]})
        record = HealthRecord.objects.get()
        self.assertRedirects(response, reverse("pet:console_health_detail", args=[record.pk]))
        review_url = reverse("pet:console_health_review", args=[record.pk])
        payload = {"decision": "verified", "note": "与原件一致", "expected_revision_id": record.current_revision_id}
        self.assertEqual(self.client.post(review_url, payload).status_code, 403)
        self.client.force_login(self.reviewer)
        self.assertEqual(self.client.get(review_url).status_code, 405)
        self.assertRedirects(self.client.post(review_url, payload),
                             reverse("pet:console_health_detail", args=[record.pk]))
        self.assertEqual(health.revision_state(HealthRecord.objects.get().current_revision), "verified")
        detail = self.client.get(reverse("pet:console_health_detail", args=[record.pk]))
        self.assertContains(detail, "p4-entrant")
        self.assertContains(detail, "r.pdf")
        self.assertContains(self.client.get(reverse("pet:console_pet_edit", args=[self.pet.pk])), self.pet.pet_code)

    def test_unknown_date_checkbox_and_stale_page_conflict(self):
        self.client.force_login(self.entrant)
        new_url = reverse("pet:console_health_new", args=[self.pet.pk])
        response = self.client.post(new_url, {"event_type": "deworm", "source_kind": "unknown"})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "请填写日期，或勾选“日期未知”")
        self.client.post(new_url, {"event_type": "deworm", "source_kind": "unknown", "date_unknown": "on"})
        record = HealthRecord.objects.get()
        stale = record.current_revision_id
        revise_url = reverse("pet:console_health_revise", args=[record.pk])
        payload = {"date_unknown": "on", "source_kind": "unknown", "change_reason": "补充",
                   "expected_revision_id": stale}
        self.assertEqual(self.client.post(revise_url, payload).status_code, 302)
        conflict = self.client.post(revise_url, payload)
        self.assertContains(conflict, "请刷新", status_code=409)

    def stale_revise_payload(self, record, retained):
        return {"occurred_on": "2026-03-01", "source_kind": "institution", "institution_name": "示例动物医院",
                "change_reason": "甲的旧页面", "expected_revision_id": record.current_revision_id,
                "retained_attachment_ids": [str(pk) for pk in retained]}

    def test_stale_revise_retaining_old_attachment_returns_409(self):
        record = self.record(files=[upload("r.pdf", pdf_bytes())])
        v1_attachment = record.current_revision.attachments.get()
        payload = self.stale_revise_payload(record, [v1_attachment.pk])
        self.revise(record, actor=self.reviewer, extra={"retained_attachment_ids": [v1_attachment.pk]})
        revisions, attachments, files = HealthRecordRevision.objects.count(), HealthAttachment.objects.count(), \
            len(self.stored_files())
        self.client.force_login(self.entrant)
        conflict = self.client.post(reverse("pet:console_health_revise", args=[record.pk]), payload)
        self.assertContains(conflict, "请刷新", status_code=409)
        self.assertEqual(HealthRecordRevision.objects.count(), revisions)
        self.assertEqual(HealthAttachment.objects.count(), attachments)
        self.assertEqual(len(self.stored_files()), files)

    def test_current_revise_with_foreign_attachment_id_is_still_rejected(self):
        record = self.record(files=[upload("r.pdf", pdf_bytes())])
        other = self.record(files=[upload("o.pdf", pdf_bytes())], event_type="deworm")
        foreign = other.current_revision.attachments.get()
        self.client.force_login(self.entrant)
        response = self.client.post(reverse("pet:console_health_revise", args=[record.pk]),
                                    self.stale_revise_payload(record, [foreign.pk]))
        self.assertEqual(response.status_code, 400)
        self.assertEqual(HealthRecord.objects.get(pk=record.pk).current_revision.version, 1)

    def test_member_cannot_reach_console_health_and_get_is_safe(self):
        record = self.record()
        self.client.force_login(self.member)
        self.assertEqual(self.client.get(reverse("pet:console_health_list", args=[self.pet.pk])).status_code, 403)
        self.client.force_login(self.entrant)
        for name in ("console_health_archive", "console_health_review"):
            self.assertEqual(self.client.get(reverse(f"pet:{name}", args=[record.pk])).status_code, 405)
        self.assertFalse(HealthRecordLog.objects.filter(action="archive").exists())

    def test_request_over_55_mib_is_rejected_before_parsing(self):
        self.client.force_login(self.entrant)
        response = self.client.post(reverse("pet:console_health_new", args=[self.pet.pk]), {},
                                    CONTENT_LENGTH=str(56 * 1024 * 1024))
        self.assertEqual(response.status_code, 413)

    def test_upload_settings_cover_request_limit(self):
        self.assertGreaterEqual(settings.HEALTH_MAX_REQUEST_BYTES, 5 * 10 * 1024 * 1024)
        nginx = (Path(settings.BASE_DIR) / "deploy" / "nginx.conf").read_text(encoding="utf-8")
        self.assertIn("client_max_body_size 55m;", nginx)
        for line in nginx.splitlines():
            if line.strip().startswith(("location", "alias", "root")):
                self.assertNotIn("private_media", line)


class HealthAuditCommandTests(HealthBase):
    def test_orphan_cleanup_is_dry_run_by_default_and_protects_referenced_files(self):
        record = self.record(files=[upload("a.png", png_bytes())])
        referenced = Path(record.current_revision.attachments.get().file.path)
        orphan_dir = referenced.parent
        old_orphan, fresh_orphan = orphan_dir / "old.pdf", orphan_dir / "fresh.pdf"
        for path in (old_orphan, fresh_orphan):
            path.write_bytes(b"orphan")
        old = time.time() - 2 * 86400
        for path in (old_orphan, referenced):
            os.utime(path, (old, old))
        outside = self.private.parent / "outside.pdf"
        outside.write_bytes(b"outside")
        os.utime(outside, (old, old))
        out = StringIO()
        call_command("audit_health_files", stdout=out)
        self.assertIn("old.pdf", out.getvalue())
        self.assertNotIn("fresh.pdf", out.getvalue())
        self.assertTrue(old_orphan.exists())
        call_command("audit_health_files", "--execute", stdout=StringIO())
        self.assertFalse(old_orphan.exists())
        self.assertTrue(fresh_orphan.exists())
        self.assertTrue(referenced.exists())
        self.assertTrue(outside.exists())

    def test_retention_review_list(self):
        record = self.record(files=[upload("a.png", png_bytes())])
        HealthAttachment.objects.update(retention_review_on=date(2020, 1, 1))
        out = StringIO()
        call_command("audit_health_files", stdout=out)
        self.assertIn("到期复核", out.getvalue())
        self.assertIn(f"#{record.current_revision.attachments.get().pk}", out.getvalue())


class HealthConcurrencyTests(PrivateRootMixin, TransactionTestCase):
    @skipUnlessDBFeature("has_select_for_update")
    def test_two_parallel_revisions_only_one_wins(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        from django.db import close_old_connections, connections
        self.use_private_root()
        entrant = User.objects.create_user("c-entrant", is_staff=True)
        pet = Pet.objects.create(name="并发猫", pet_type="cat")
        record = health.create_health_record(actor=entrant, pet=pet, event_type="checkup", data=data(), files=[])
        expected = record.current_revision_id
        barrier = Barrier(2)

        def revise(reason):
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                try:
                    health.revise_health_record(actor=entrant, record_id=record.pk, expected_revision_id=expected,
                                                data=data(), files=[], change_reason=reason)
                    return True
                except health.HealthConflict:
                    return False
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(revise, ["甲", "乙"])), [False, True])
        self.assertEqual(HealthRecordRevision.objects.filter(record=record).count(), 2)


class MatchIgnoresHealthTests(HealthBase):
    def test_h16_matching_unaffected_by_health_records(self):
        from .matching import MatchPreferences, calculate_match_v2
        prefs = MatchPreferences(pet_type="cat")
        before = calculate_match_v2(self.pet, prefs)
        self.verify(self.record())
        after = calculate_match_v2(Pet.objects.get(pk=self.pet.pk), prefs)
        self.assertEqual((before["score"], before["reasons"]), (after["score"], after["reasons"]))
