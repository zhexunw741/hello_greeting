from django import forms
from django.contrib.auth.forms import UserCreationForm
from .models import Userinfo, AdoptionApplication, Feedback, Pet

class RegisterForm(UserCreationForm):
    class Meta(UserCreationForm.Meta):
        model = Userinfo
        fields = ("username", "phone")

class AdoptionForm(forms.ModelForm):
    class Meta:
        model = AdoptionApplication
        fields = ("reason", "experience")
        widgets = {
            "reason": forms.Textarea(attrs={"rows": 5, "placeholder": "请说明生活环境和照顾计划"}),
            "experience": forms.TextInput(attrs={"placeholder": "例如：第一次养宠物，或已有养宠经验"}),
        }

class FeedbackForm(forms.ModelForm):
    class Meta:
        model = Feedback
        fields = ("score", "content")
        widgets = {
            "score": forms.NumberInput(attrs={"min": 1, "max": 10}),
            "content": forms.Textarea(attrs={"rows": 5, "placeholder": "哪些地方有帮助，哪些地方还需要改进？"}),
        }


class MatchForm(forms.Form):
    """匹配问卷。经验与照护时间仅用于自查，不参与 p3.1.0 计分。"""
    pet_type = forms.ChoiceField(label="你想了解猫咪还是狗狗？",
        choices=[("", "请选择"), ("cat", "猫咪"), ("dog", "狗狗")])
    personality = forms.ChoiceField(label="性格偏好", required=False,
        choices=[("", "暂不填写"), ("安静", "安静"), ("活泼", "活泼")])
    experience = forms.ChoiceField(label="你的养宠经验", required=False,
        choices=[("", "暂不填写"), ("first_time", "第一次养宠"), ("experienced", "有养宠经验")])
    daily_care_time = forms.ChoiceField(label="每天可投入的照护时间", required=False,
        choices=[("", "暂不填写"), ("lt_1h", "不足 1 小时"), ("1_to_lt_2h", "1 小时至不足 2 小时"),
                 ("gte_2h", "2 小时及以上")])

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("label_suffix", "")  # 问句标签不再追加冒号
        super().__init__(*args, **kwargs)


class UserManageForm(forms.ModelForm):
    """后台编辑用户资料；角色与启用状态由单独的操作按钮修改。"""
    class Meta:
        model = Userinfo
        fields = ("username", "first_name", "email", "phone")
        labels = {"first_name": "姓名", "email": "邮箱"}


class PetManageForm(forms.ModelForm):
    """后台新增/编辑宠物资料；上下架与领养状态不在表单中修改。"""
    class Meta:
        model = Pet
        fields = ("name", "pet_type", "breed", "gender", "age", "age_months", "listing_type",
                  "price", "grade", "region", "personality", "description", "health_status",
                  "vaccinated", "sterilized", "image", "video", "is_demo")
        labels = {"pet_type": "类型", "gender": "性别", "image": "照片"}
        widgets = {
            "description": forms.Textarea(attrs={"rows": 4}),
            "personality": forms.TextInput(attrs={"placeholder": "用顿号分隔，例如：亲人、温顺"}),
        }

    def clean(self):
        data = super().clean()
        if data.get("listing_type") == "adoption" and data.get("price"):
            self.add_error("price", "领养资料不填写价格")
        return data
