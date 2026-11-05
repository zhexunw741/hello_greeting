"""领养申请状态机与上下架。

待审核 pending → 已通过·待交接 approved（宠物 reserved）→ 交接完成 completed（宠物 adopted）；
待审核可拒绝 rejected，交接前可取消 cancelled（已预留的宠物重新上架）。
每次状态变化都在同一事务中锁定宠物，并写入 ApplicationLog（原状态、新状态、操作人、原因、时间）。
"""
from django.core.exceptions import ValidationError
from django.db import transaction

from .models import AdoptionApplication, ApplicationLog, Pet

COMPETITOR_REJECT_NOTE = "该宠物已通过其他申请，自动结束本申请"


def _is_reviewer(operator, application):
    """审核人必须是启用的管理员，且不能处理自己的申请。"""
    return (operator is not None and operator.is_active and operator.is_staff
            and operator.pk != application.user_id)


def _locked(application_id):
    """锁定宠物后重新读取申请，保证并发审核时读到最新状态。"""
    pet_id = AdoptionApplication.objects.values_list("pet_id", flat=True).get(pk=application_id)
    pet = Pet.objects.select_for_update().get(pk=pet_id)
    return AdoptionApplication.objects.select_for_update().get(pk=application_id), pet


def _change(application, to_status, operator, note=""):
    ApplicationLog.objects.create(application=application, from_status=application.status,
                                  to_status=to_status, operator=operator, note=note)
    application.status = to_status
    application.save(update_fields=["status"])


def _note(note, required_message=None):
    note = (note or "").strip()
    if required_message and not note:
        raise ValidationError(required_message)
    if len(note) > 500:
        raise ValidationError("原因/说明不能超过 500 字")
    return note


def log_submission(application, operator):
    ApplicationLog.objects.create(application=application, from_status="",
                                  to_status="pending", operator=operator)


@transaction.atomic
def approve_application(application_id, operator, note=""):
    current, pet = _locked(application_id)
    note = _note(note)
    if not _is_reviewer(operator, current):
        raise ValidationError("只有管理员可以审核他人的申请")
    if current.status != "pending" or not pet.can_apply:
        raise ValidationError("该申请不能通过审核")
    _change(current, "approved", operator, note)
    pet.status = "reserved"
    pet.save(update_fields=["status"])
    for other in pet.applications.filter(status="pending").exclude(pk=current.pk):
        _change(other, "rejected", operator, COMPETITOR_REJECT_NOTE)


@transaction.atomic
def reject_application(application_id, operator, note=""):
    current, _ = _locked(application_id)
    note = _note(note, "请填写拒绝原因")
    if not _is_reviewer(operator, current):
        raise ValidationError("只有管理员可以审核他人的申请")
    if current.status != "pending":
        raise ValidationError("只有待审核的申请可以拒绝")
    _change(current, "rejected", operator, note)


@transaction.atomic
def cancel_application(application_id, operator, note=""):
    """申请人可取消自己的申请；管理员代为取消须填写原因。交接完成后不能取消。"""
    current, pet = _locked(application_id)
    by_applicant = operator is not None and operator.pk == current.user_id
    if not by_applicant and not _is_reviewer(operator, current):
        raise ValidationError("不能取消他人的申请")
    note = _note(note, None if by_applicant else "请填写取消原因")
    if current.status not in {"pending", "approved"}:
        raise ValidationError("该申请已结束，不能取消")
    if current.status == "approved" and pet.status == "reserved":
        pet.status = "available"
        pet.save(update_fields=["status"])
    _change(current, "cancelled", operator, note)


@transaction.atomic
def complete_application(application_id, operator, note=""):
    """线下交接确认后由管理员标记完成，宠物变为已领养。"""
    current, pet = _locked(application_id)
    note = _note(note)
    if not _is_reviewer(operator, current):
        raise ValidationError("只有管理员可以确认他人的交接")
    if current.status != "approved" or pet.status != "reserved":
        raise ValidationError("只有已通过、待交接的申请可以确认交接完成")
    _change(current, "completed", operator, note)
    pet.status = "adopted"
    pet.save(update_fields=["status"])


@transaction.atomic
def set_pet_listed(pet_id, listed):
    """上架：已下架→上架中；下架：上架中→已下架。已预留、已领养的宠物不参与上下架。返回是否发生变化。"""
    pet = Pet.objects.select_for_update().get(pk=pet_id)
    if pet.status in {"reserved", "adopted"}:
        raise ValidationError(f"{pet.name} {pet.get_status_display()}，不能上架或下架")
    target = "available" if listed else "offline"
    if pet.status == target:
        return False
    pet.status = target
    pet.save(update_fields=["status"])
    return True
