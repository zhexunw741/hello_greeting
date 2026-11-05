from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.views import redirect_to_login
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Case, Count, DecimalField, F, IntegerField, Q, Value, When
from django.db.models.functions import Coalesce
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.core.exceptions import ValidationError
from django.views.decorators.http import require_POST, require_http_methods
from django.utils.http import url_has_allowed_host_and_scheme
from decimal import Decimal
from itertools import zip_longest
from urllib.parse import urlencode
from .models import GRADE_CHOICES, Pet, AdoptionApplication
from .forms import RegisterForm, AdoptionForm, FeedbackForm, MatchForm
from .matching import RULE_VERSION, MatchPreferences, calculate_match_v2, sort_key
from .services import cancel_application, log_submission
from . import health

def _paginate_pets(request, pets):
    paginator = Paginator(pets, 20)
    page_obj = paginator.get_page(request.GET.get("page"))
    query = request.GET.copy()
    query.pop("page", None)
    return {
        "pets": page_obj,
        "page_obj": page_obj,
        "paginator": paginator,
        "page_range": list(paginator.get_elided_page_range(
            page_obj.number, on_each_side=1, on_ends=1)),
        "pagination_query": query.urlencode(),
    }

PET_TYPES = [("cat", "猫咪"), ("dog", "狗狗")]
LISTING_TYPES = [("adoption", "领养"), ("purchase", "购买")]
GENDERS = [("male", "公"), ("female", "母"), ("unknown", "未知")]
# 价值区间：领养按免费计；购买按展示价格，价格待定的购买资料不进入任何区间。
PRICE_RANGES = [
    ("free", "免费领养", Q(listing_type="adoption")),
    ("lt2000", "2000 元以下", Q(listing_type="purchase", price__lt=2000)),
    ("2000_3000", "2000–3000 元", Q(listing_type="purchase", price__gte=2000, price__lt=3000)),
    ("gte3000", "3000 元及以上", Q(listing_type="purchase", price__gte=3000)),
]
GRADES = GRADE_CHOICES + [("none", "待评估")]
SORTS = [("newest", "最新上架"), ("price_asc", "价格从低到高"), ("price_desc", "价格从高到低"),
         ("grade", "成色从高到低"), ("age_asc", "月龄从小到大")]


def _available_pets():
    return Pet.objects.filter(status="available")


def _hero_pets(limit=4):
    """首页首屏照片：猫狗交替、只取照片文件确实存在的上架宠物；某类不足时由另一类补齐。"""
    picks = {}
    for key, _ in PET_TYPES:
        found = []
        for pet in _available_pets().filter(pet_type=key).exclude(image="").order_by("-create_time", "-pk")[:12]:
            if pet.display_image_url:
                found.append(pet)
                if len(found) == limit:
                    break
        picks[key] = found
    cats, dogs = picks["cat"], picks["dog"]
    mixed = [pet for pair in zip_longest(cats[:2], dogs[:2]) for pet in pair if pet]
    return (mixed + cats[2:] + dogs[2:])[:limit]


def _sorted(pets, sort):
    price = Case(When(listing_type="adoption", then=Value(Decimal("0"))), default=F("price"),
                 output_field=DecimalField(max_digits=10, decimal_places=2))
    if sort == "price_asc":
        return pets.order_by(price.asc(nulls_last=True), "-create_time", "-pk")
    if sort == "price_desc":
        return pets.order_by(price.desc(nulls_last=True), "-create_time", "-pk")
    if sort == "grade":
        rank = Case(When(grade="show", then=0), When(grade="pedigree", then=1),
                    When(grade="pet", then=2), default=3, output_field=IntegerField())
        return pets.order_by(rank, "-create_time", "-pk")
    if sort == "age_asc":
        months = Coalesce("age_months", F("age") * 12, output_field=IntegerField())
        return pets.order_by(months, "-create_time", "-pk")
    return pets.order_by("-create_time", "-pk")


def _filter_pets(request):
    """返回筛选后的查询集及页面需要的选项；非法参数按未选择处理。"""
    params = request.GET
    chosen = {
        "q": params.get("q", "").strip()[:50],
        "pet_type": params.get("pet_type", "") if params.get("pet_type") in dict(PET_TYPES) else "",
        "breed": params.get("breed", "").strip()[:32],
        "listing_type": params.get("listing_type", "") if params.get("listing_type") in dict(LISTING_TYPES) else "",
        "price": params.get("price", "") if params.get("price") in {key for key, _, _ in PRICE_RANGES} else "",
        "grade": params.get("grade", "") if params.get("grade") in dict(GRADES) else "",
        "gender": params.get("gender", "") if params.get("gender") in dict(GENDERS) else "",
        "sort": params.get("sort", "") if params.get("sort") in dict(SORTS) else "",
    }
    pets = _available_pets()
    if chosen["q"]:
        q = chosen["q"]
        pets = pets.filter(Q(name__icontains=q) | Q(breed__icontains=q) |
                           Q(personality__icontains=q) | Q(region__icontains=q))
    if chosen["pet_type"]:
        pets = pets.filter(pet_type=chosen["pet_type"])
    if chosen["breed"]:
        pets = pets.filter(breed=chosen["breed"])
    if chosen["listing_type"]:
        pets = pets.filter(listing_type=chosen["listing_type"])
    if chosen["price"]:
        pets = pets.filter(next(cond for key, _, cond in PRICE_RANGES if key == chosen["price"]))
    if chosen["grade"]:
        pets = pets.filter(grade="" if chosen["grade"] == "none" else chosen["grade"])
    if chosen["gender"]:
        pets = pets.filter(gender=chosen["gender"])
    return _sorted(pets, chosen["sort"]), chosen


def _breed_groups(pet_type=""):
    """按类型分组列出可展示宠物的品种及数量。"""
    rows = (_available_pets().exclude(breed="").filter(**({"pet_type": pet_type} if pet_type else {}))
            .values("pet_type", "breed").annotate(total=Count("pk")).order_by("pet_type", "-total", "breed"))
    groups = {key: {"label": label, "breeds": []} for key, label in PET_TYPES}
    for row in rows:
        groups[row["pet_type"]]["breeds"].append({"name": row["breed"], "total": row["total"]})
    return [group for group in groups.values() if group["breeds"]]


def _active_filters(request, chosen):
    labels = {
        "q": lambda v: f"搜索：{v}",
        "pet_type": lambda v: dict(PET_TYPES)[v],
        "breed": lambda v: v,
        "listing_type": lambda v: dict(LISTING_TYPES)[v],
        "price": lambda v: next(label for key, label, _ in PRICE_RANGES if key == v),
        "grade": lambda v: "成色：" + dict(GRADES)[v],
        "gender": lambda v: dict(GENDERS)[v],
    }
    chips = []
    for name, make_label in labels.items():
        if chosen[name]:
            query = request.GET.copy()
            query.pop(name, None)
            query.pop("page", None)
            if name == "pet_type":
                query.pop("breed", None)  # 品种从属于类型，一起移除
            chips.append({"label": make_label(chosen[name]), "url": "?" + query.urlencode()})
    return chips


def home(request):
    pets = Pet.objects.filter(status="available").order_by("-create_time", "-pk")
    counts = _available_pets().aggregate(
        cat=Count("pk", filter=Q(pet_type="cat")), dog=Count("pk", filter=Q(pet_type="dog")),
        adoption=Count("pk", filter=Q(listing_type="adoption")),
        show=Count("pk", filter=Q(grade="show")))
    categories = [
        {"label": "猫咪", "glyph": "猫", "hint": "温柔安静的毛孩子", "total": counts["cat"], "query": "pet_type=cat", "tone": "cat"},
        {"label": "狗狗", "glyph": "狗", "hint": "热情忠诚的好伙伴", "total": counts["dog"], "query": "pet_type=dog", "tone": "dog"},
        {"label": "免费领养", "glyph": "领", "hint": "给它一个家", "total": counts["adoption"], "query": "price=free", "tone": "adopt"},
        {"label": "赛级成色", "glyph": "赛", "hint": "品相出众的精选", "total": counts["show"], "query": "grade=show", "tone": "show"},
    ]
    breeds = (_available_pets().exclude(breed="").values("breed")
              .annotate(total=Count("pk")).order_by("-total", "breed")[:12])
    return render(request, "home.html", {**_paginate_pets(request, pets),
        "categories": categories, "popular_breeds": breeds, "hero_pets": _hero_pets()})

@require_http_methods(["GET", "POST"])
def register(request):
    next_url = request.POST.get("next", request.GET.get("next", ""))
    if not url_has_allowed_host_and_scheme(next_url, allowed_hosts={request.get_host()},
                                          require_https=request.is_secure()):
        next_url = ""
    form = RegisterForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        user = form.save()  # UserCreationForm 对密码执行哈希
        login(request, user)
        return redirect(next_url or "pet:home")
    return render(request, "register.html", {"form": form, "next": next_url})

def pet_list(request):
    pets, chosen = _filter_pets(request)
    type_counts = dict(_available_pets().values_list("pet_type").annotate(total=Count("pk")))
    base_query = request.GET.copy()
    for name in ("pet_type", "breed", "page"):
        base_query.pop(name, None)  # 切换类型时品种不再适用
    type_tabs = []
    for key, label, total in [("", "全部", sum(type_counts.values()))] + \
            [(key, label, type_counts.get(key, 0)) for key, label in PET_TYPES]:
        query = base_query.copy()
        if key:
            query["pet_type"] = key
        type_tabs.append({"key": key, "label": label, "total": total,
                          "url": "?" + query.urlencode(), "active": chosen["pet_type"] == key})
    return render(request, "pet_list.html", {**_paginate_pets(request, pets), **chosen,
        "type_tabs": type_tabs,
        "listing_options": LISTING_TYPES, "gender_options": GENDERS,
        "price_options": [(key, label) for key, label, _ in PRICE_RANGES],
        "grade_options": GRADES, "sort_options": SORTS,
        "breed_groups": _breed_groups(chosen["pet_type"]),
        "active_filters": _active_filters(request, chosen)})

def pet_detail(request, pk):
    pet = get_object_or_404(Pet, pk=pk)
    application = None
    if request.user.is_authenticated:
        application = AdoptionApplication.objects.filter(user=request.user, pet=pet).first()
    # 已下架的宠物只对管理员和已提交申请的用户可见；健康摘要页使用同一判断。
    if not health.pet_visible_to(request.user, pet):
        raise Http404("宠物已下架")
    return render(request, "pet_detail.html", {
        "pet": pet, "application": application, "events": health.public_events(pet, request.user),
        "legacy": health.legacy_health(pet), "disclaimer": health.DISCLAIMER})

@login_required
@require_http_methods(["GET", "POST"])
def adoption_apply(request, pet_id):
    pet = get_object_or_404(Pet, pk=pet_id)
    existing = AdoptionApplication.objects.filter(user=request.user, pet=pet).first()
    if existing:
        messages.info(request, "你已提交过这只宠物的申请，可在“我的申请”查看审核结果。")
        return redirect("pet:my_applications")
    data = request.POST if request.method == "POST" else None
    form = AdoptionForm(data)
    if not pet.can_apply:
        if request.method == "POST":
            form.add_error(None, "该宠物已不可申请")
    elif request.method == "POST" and form.is_valid():
        with transaction.atomic():
            pet = get_object_or_404(Pet.objects.select_for_update(), pk=pet_id)
            if pet.can_apply:
                item, created = AdoptionApplication.objects.get_or_create(
                    user=request.user, pet=pet, defaults=form.cleaned_data)
                if created:
                    log_submission(item, request.user)
                messages.success(request, "申请已提交，请等待审核。" if created else "申请已存在，请查看审核结果。")
                return redirect("pet:my_applications")
            form.add_error(None, "该宠物已不可申请")
    return render(request, "adoption_apply.html",
                  {"form": form, "pet": pet})

@login_required
def my_applications(request):
    applications = (AdoptionApplication.objects
                    .filter(user=request.user).select_related("pet").prefetch_related("logs"))
    return render(request, "my_applications.html",
                  {"applications": applications})

@login_required
@require_POST
def application_cancel(request, pk):
    """申请人在交接前取消自己的申请；他人的申请返回 404，不暴露是否存在。"""
    item = get_object_or_404(AdoptionApplication, pk=pk, user=request.user)
    try:
        cancel_application(item.pk, request.user, note=request.POST.get("note", ""))
        messages.success(request, "申请已取消。")
    except ValidationError as exc:
        messages.error(request, exc.messages[0])
    return redirect("pet:my_applications")

@require_http_methods(["GET", "POST"])
def feedback(request):
    if not request.user.is_authenticated:
        if request.method == "GET":
            return redirect_to_login(request.get_full_path())
        return JsonResponse({"code": 1, "msg": "请先登录"}, status=401)
    form = FeedbackForm(request.POST if request.method == "POST" else None)
    if request.method == "GET":
        return render(request, "feedback.html", {"form": form})
    if not form.is_valid():
        return JsonResponse({"code": 1, "msg": "输入无效，请检查评分与反馈内容",
                             "errors": form.errors.get_json_data()}, status=400)
    item = form.save(commit=False)
    item.user = request.user  # 不接收客户端传来的 user_id
    item.save()
    return JsonResponse({"code": 0, "msg": "感谢反馈"}, status=201)

def match(request):
    """p3.1.0：先按上架状态和类型过滤，再计算规则适配分；每页 20 条。"""
    submitted = any(name in request.GET for name in MatchForm.base_fields)
    form = MatchForm(request.GET if submitted else None)
    context = {"results": [], "form": form, "submitted": submitted, "rule_version": RULE_VERSION}
    if submitted and form.is_valid():
        preferences = MatchPreferences(**form.cleaned_data)
        candidates = Pet.objects.filter(status="available", pet_type=preferences.pet_type).order_by("pk")
        results = [item for item in (calculate_match_v2(pet, preferences) for pet in candidates)
                   if item["eligible"]]
        results.sort(key=sort_key)
        pagination = _paginate_pets(request, results)
        # 翻页只保留四项问卷，忽略 rule_version 等其他参数。
        pagination["pagination_query"] = urlencode(
            {name: value for name, value in preferences.snapshot().items() if value})
        context.update(pagination, results=pagination.pop("pets"))
    return render(request, "match.html", context)
