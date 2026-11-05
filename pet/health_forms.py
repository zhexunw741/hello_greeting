"""P4 健康档案后台表单：显式字段，转成服务层需要的数据，不直接保存模型。"""
from django import forms

from .models import HEALTH_DECISION_CHOICES, HEALTH_EVENT_CHOICES, HEALTH_SOURCE_CHOICES


class MultipleFileInput(forms.ClearableFileInput):
    allow_multiple_selected = True


class MultipleFileField(forms.FileField):
    def __init__(self, *args, **kwargs):
        kwargs.setdefault("widget", MultipleFileInput(attrs={"accept": ".pdf,.jpg,.jpeg,.png"}))
        super().__init__(*args, **kwargs)

    def clean(self, data, initial=None):
        single = super().clean
        if isinstance(data, (list, tuple)):
            return [single(item, initial) for item in data if item]
        return [single(data, initial)] if data else []


class HealthContentForm(forms.Form):
    occurred_on = forms.DateField(label="发生日期", required=False,
                                  widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"))
    date_unknown = forms.BooleanField(label="日期未知", required=False)
    source_kind = forms.ChoiceField(label="来源类别", choices=HEALTH_SOURCE_CHOICES)
    institution_name = forms.CharField(label="机构名称", max_length=100, required=False,
                                       help_text="只填写机构名称，不要填写个人姓名、电话或其他联系方式；未知可留空。")
    summary = forms.CharField(label="内部摘要（不公开）", max_length=200, required=False,
                              widget=forms.Textarea(attrs={"rows": 2}))
    internal_note = forms.CharField(label="内部备注（不公开）", max_length=1000, required=False,
                                    widget=forms.Textarea(attrs={"rows": 3}))
    files = MultipleFileField(label="附件", required=False,
                              help_text="PDF、JPEG、PNG，每个版本最多 5 个、单个不超过 10 MB。"
                                        "上传前请遮盖报告中的主人姓名、电话、住址和证件号。")

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("date_unknown") and cleaned.get("occurred_on"):
            self.add_error("occurred_on", "已勾选“日期未知”时请清空日期")
        elif not cleaned.get("date_unknown") and not cleaned.get("occurred_on") and "occurred_on" not in self.errors:
            self.add_error("occurred_on", "请填写日期，或勾选“日期未知”")
        return cleaned

    def service_data(self):
        data = self.cleaned_data
        return {"date_known": not data["date_unknown"], "occurred_on": None if data["date_unknown"] else data["occurred_on"],
                "source_kind": data["source_kind"], "institution_name": data["institution_name"],
                "summary": data["summary"], "internal_note": data["internal_note"]}


class HealthCreateForm(HealthContentForm):
    event_type = forms.ChoiceField(label="事件类型", choices=HEALTH_EVENT_CHOICES,
                                   help_text="创建后不能修改；选错时请归档本记录并新建。")
    field_order = ["event_type"]


class HealthReviseForm(HealthContentForm):
    expected_revision_id = forms.IntegerField(widget=forms.HiddenInput)
    retained_attachment_ids = forms.MultipleChoiceField(label="保留当前附件（复制到新版本，需重新核验）",
                                                        required=False, widget=forms.CheckboxSelectMultiple)
    change_reason = forms.CharField(label="修订原因", max_length=500, widget=forms.Textarea(attrs={"rows": 2}))

    def __init__(self, *args, attachments=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["retained_attachment_ids"].choices = [
            (str(a.pk), f"#{a.pk} {a.original_name}") for a in attachments]

    @classmethod
    def initial_for(cls, revision):
        return {"expected_revision_id": revision.pk, "occurred_on": revision.occurred_on,
                "date_unknown": not revision.date_known, "source_kind": revision.source_kind,
                "institution_name": revision.institution_name, "summary": revision.summary,
                "internal_note": revision.internal_note}

    def service_data(self):
        data = super().service_data()
        data["retained_attachment_ids"] = [int(pk) for pk in self.cleaned_data["retained_attachment_ids"]]
        return data


class HealthReviewForm(forms.Form):
    expected_revision_id = forms.IntegerField(widget=forms.HiddenInput)
    decision = forms.ChoiceField(label="核验结论", choices=HEALTH_DECISION_CHOICES)
    note = forms.CharField(label="说明", max_length=1000, widget=forms.Textarea(attrs={"rows": 2}))


class HealthArchiveForm(forms.Form):
    reason = forms.CharField(label="原因", max_length=500)


class AttachmentActionForm(forms.Form):
    action = forms.ChoiceField(choices=[("visible_on", "开放给申请人"), ("visible_off", "取消开放"),
                                        ("archive", "归档"), ("restore", "恢复")])
    reason = forms.CharField(max_length=500, required=False)
