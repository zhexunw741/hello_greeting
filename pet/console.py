"""后台管理系统：仅管理员（is_staff 且账号启用）可进入。

普通管理员可管理普通用户、宠物和申请；任免管理员、修改其他管理员只限超级管理员。
所有修改均为 POST + CSRF。
"""
from functools import wraps

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Avg, Count, Prefetch, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST, require_http_methods

from .forms import PetManageForm, UserManageForm
from .models import AdoptionApplication, Feedback, Pet
from .models import ApplicationLog
from .services import (approve_application, cancel_application, complete_application,
                       reject_application, set_pet_listed)

User = get_user_model()
PER_PAGE = 20


def staff_required(view):
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path())
        if not (request.user.is_active and request.user.is_staff):
            return render(request, "console/forbidden.html", status=403)
        return view(request, *args, **kwargs)
    return wrapped


def _page(request, queryset):
    page_obj = Paginator(queryset, PER_PAGE).get_page(request.GET.get("page"))
    query = request.GET.copy()
    query.pop("page", None)
    return {"page_obj": page_obj, "paginator": page_obj.paginator,
            "page_range": list(page_obj.paginator.get_elided_page_range(
                page_obj.number, on_each_side=1, on_ends=1)),
            "pagination_query": query.urlencode()}


def _back(request, fallback):
    """操作后回到原列表（保留筛选和页码）；只接受站内相对路径。"""
    target = request.POST.get("next", "")
    return redirect(target if target.startswith("/manage/") else fallback)


def _can_manage_user(actor, target):
    """超级管理员可管理所有人；普通管理员只能管理普通用户。"""
    return actor.is_superuser or not (target.is_staff or target.is_superuser)


# ---------- 概览 ----------

@staff_required
def dashboard(request):
    users = User.objects.aggregate(
        total=Count("pk"), admins=Count("pk", filter=Q(is_staff=True)),
        disabled=Count("pk", filter=Q(is_active=False)))
    pets = Pet.objects.aggregate(
        total=Count("pk"), available=Count("pk", filter=Q(status="available")),
        offline=Count("pk", filter=Q(status="offline")),
        reserved=Count("pk", filter=Q(status="reserved")),
        adopted=Count("pk", filter=Q(status="adopted")))
    feedback = Feedback.objects.aggregate(total=Count("pk"), average=Avg("score"))
    return render(request, "console/dashboard.html", {
        "users": users, "pets": pets, "feedback": feedback,
        "pending": AdoptionApplication.objects.filter(status="pending").count(),
        "awaiting_handover": AdoptionApplication.objects.filter(status="approved").count(),
        "recent_applications": AdoptionApplication.objects.select_related("user", "pet")[:5],
        "recent_users": User.objects.order_by("-date_joined")[:5],
        "section": "dashboard"})


# ---------- 用户管理 ----------

USER_ROLES = [("user", "普通用户"), ("admin", "管理员"), ("superuser", "超级管理员")]
USER_STATES = [("active", "已启用"), ("disabled", "已禁用")]


@staff_required
def user_list(request):
    q = request.GET.get("q", "").strip()[:50]
    role = request.GET.get("role", "")
    state = request.GET.get("state", "")
    users = User.objects.annotate(application_total=Count("applications")).order_by("-date_joined", "-pk")
    if q:
        users = users.filter(Q(username__icontains=q) | Q(phone__icontains=q) |
                             Q(email__icontains=q) | Q(first_name__icontains=q))
    if role == "user":
        users = users.filter(is_staff=False, is_superuser=False)
    elif role == "admin":
        users = users.filter(is_staff=True, is_superuser=False)
    elif role == "superuser":
        users = users.filter(is_superuser=True)
    if state == "active":
        users = users.filter(is_active=True)
    elif state == "disabled":
        users = users.filter(is_active=False)
    return render(request, "console/users.html", {
        **_page(request, users), "q": q, "role": role, "state": state,
        "role_options": USER_ROLES, "state_options": USER_STATES, "section": "users"})


@staff_required
@require_http_methods(["GET", "POST"])
def user_edit(request, pk):
    target = get_object_or_404(User, pk=pk)
    can_manage = _can_manage_user(request.user, target)
    form = UserManageForm(request.POST if request.method == "POST" else None, instance=target)
    if request.method == "POST":
        if not can_manage:
            messages.error(request, "只有超级管理员可以修改管理员账号。")
            return redirect("pet:console_user_edit", pk=target.pk)
        if form.is_valid():
            form.save()
            messages.success(request, f"已保存 {target.username} 的资料。")
            return redirect("pet:console_user_edit", pk=target.pk)
    applications = target.applications.select_related("pet")[:20]
    return render(request, "console/user_edit.html", {
        "form": form, "target": target, "can_manage": can_manage,
        "applications": applications, "section": "users"})


@staff_required
@require_POST
def user_action(request, pk):
    target = get_object_or_404(User, pk=pk)
    action = request.POST.get("action")
    fallback = reverse("pet:console_user_edit", args=[target.pk])
    if action not in {"activate", "deactivate", "grant_admin", "revoke_admin"}:
        messages.error(request, "未知操作。")
        return _back(request, fallback)
    if target.pk == request.user.pk and action in {"deactivate", "revoke_admin"}:
        messages.error(request, "不能禁用自己或取消自己的管理员资格。")
        return _back(request, fallback)
    if action in {"grant_admin", "revoke_admin"} and not request.user.is_superuser:
        messages.error(request, "只有超级管理员可以任免管理员。")
        return _back(request, fallback)
    if not _can_manage_user(request.user, target):
        messages.error(request, "只有超级管理员可以修改管理员账号。")
        return _back(request, fallback)
    with transaction.atomic():
        target = User.objects.select_for_update().get(pk=target.pk)
        if action == "revoke_admin" and target.is_superuser:
            messages.error(request, "超级管理员请使用命令行 set_admin --revoke 取消。")
            return _back(request, fallback)
        if action == "activate":
            target.is_active, text = True, "已启用"
        elif action == "deactivate":
            target.is_active, text = False, "已禁用"
        elif action == "grant_admin":
            target.is_staff, text = True, "已设为管理员"
        else:
            target.is_staff, text = False, "已取消管理员资格"
        target.save(update_fields=["is_active", "is_staff"])
    messages.success(request, f"{target.username}：{text}。")
    return _back(request, fallback)


# ---------- 宠物管理 ----------

PET_STATUSES = Pet._meta.get_field("status").choices


@staff_required
def pet_list(request):
    q = request.GET.get("q", "").strip()[:50]
    status = request.GET.get("status", "")
    pet_type = request.GET.get("pet_type", "")
    listing_type = request.GET.get("listing_type", "")
    pets = Pet.objects.annotate(pending_total=Count("applications", filter=Q(applications__status="pending")))
    if q:
        pets = pets.filter(Q(name__icontains=q) | Q(breed__icontains=q) | Q(region__icontains=q))
    if status in dict(PET_STATUSES):
        pets = pets.filter(status=status)
    if pet_type in {"cat", "dog"}:
        pets = pets.filter(pet_type=pet_type)
    if listing_type in {"adoption", "purchase"}:
        pets = pets.filter(listing_type=listing_type)
    counts = dict(Pet.objects.values_list("status").annotate(total=Count("pk")))
    return render(request, "console/pets.html", {
        **_page(request, pets.order_by("-create_time", "-pk")),
        "q": q, "status": status, "pet_type": pet_type, "listing_type": listing_type,
        "status_tabs": [("", "全部", sum(counts.values()))] +
                       [(key, label, counts.get(key, 0)) for key, label in PET_STATUSES],
        "section": "pets"})


@staff_required
@require_POST
def pet_listing(request):
    """上架/下架一只或多只宠物。"""
    action = request.POST.get("action")
    ids = [value for value in request.POST.getlist("pet_ids") if value.isdigit()]
    fallback = reverse("pet:console_pets")
    if action not in {"list", "unlist"} or not ids:
        messages.error(request, "请先选择宠物和操作。")
        return _back(request, fallback)
    changed, errors = 0, []
    for pet_id in ids:
        try:
            changed += set_pet_listed(int(pet_id), action == "list")
        except Pet.DoesNotExist:
            errors.append(f"宠物 #{pet_id} 不存在")
        except ValidationError as exc:
            errors.append(exc.messages[0])
    verb = "上架" if action == "list" else "下架"
    messages.success(request, f"已{verb} {changed} 只宠物。" if changed else f"所选宠物无需{verb}。")
    for error in errors:
        messages.error(request, error)
    return _back(request, fallback)


@staff_required
@require_http_methods(["GET", "POST"])
def pet_edit(request, pk=None):
    pet = get_object_or_404(Pet, pk=pk) if pk else None
    form = PetManageForm(request.POST or None, request.FILES or None, instance=pet)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            item = form.save(commit=False)
            if item.pk:
                # 保留最新的上下架/领养状态，避免旧页面覆盖审核结果。
                item.status = Pet.objects.select_for_update().values_list("status", flat=True).get(pk=item.pk)
            else:
                item.status = "offline" if request.POST.get("start_offline") else "available"
            item.save()
        messages.success(request, f"已保存 {item.name}。" if pet else f"已新增 {item.name}。")
        return redirect("pet:console_pet_edit", pk=item.pk)
    applications = pet.applications.select_related("user") if pet else []
    return render(request, "console/pet_form.html", {
        "form": form, "pet": pet, "applications": applications, "section": "pets"})


# ---------- 申请审核 ----------

APPLICATION_STATUSES = AdoptionApplication._meta.get_field("status").choices


@staff_required
def application_list(request):
    status = request.GET.get("status", "pending")
    applications = AdoptionApplication.objects.select_related("user", "pet").prefetch_related(
        Prefetch("logs", queryset=ApplicationLog.objects.select_related("operator")))
    if status in dict(APPLICATION_STATUSES):
        applications = applications.filter(status=status)
    counts = dict(AdoptionApplication.objects.values_list("status").annotate(total=Count("pk")))
    return render(request, "console/applications.html", {
        **_page(request, applications), "status": status,
        "status_tabs": [(key, label, counts.get(key, 0)) for key, label in APPLICATION_STATUSES] +
                       [("all", "全部", sum(counts.values()))],
        "section": "applications"})


@staff_required
@require_POST
def application_action(request, pk):
    action = request.POST.get("action")
    note = request.POST.get("note", "")
    fallback = reverse("pet:console_applications")
    handlers = {
        "approve": (approve_application, "申请已通过，宠物已预留，其他待审申请已拒绝。"),
        "reject": (reject_application, "申请已拒绝。"),
        "complete": (complete_application, "已确认交接完成，宠物已标记为已领养。"),
        "cancel": (cancel_application, "申请已取消，预留的宠物已重新上架。"),
    }
    if action not in handlers:
        messages.error(request, "未知操作。")
        return _back(request, fallback)
    handler, success = handlers[action]
    try:
        handler(pk, request.user, note=note)
        messages.success(request, success)
    except AdoptionApplication.DoesNotExist:
        messages.error(request, "申请不存在。")
    except ValidationError as exc:
        hint = "（宠物可能已下架、已预留或不接受申请）" if action == "approve" else ""
        messages.error(request, exc.messages[0] + hint)
    return _back(request, fallback)
