"""P3 第二版匹配规则（p3.1.0）专项测试：R01–R24 规则用例与 I01–I06 页面用例。

规则用例使用不落库的 Pet 对象和 SimpleTestCase；任何数据库访问都会直接报错，
因此同时证明规则函数不读写数据库。
"""
from itertools import product
from urllib.parse import parse_qs

from django.contrib.auth import get_user_model
from django.core.paginator import Page
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from .matching import RULE_VERSION, MatchPreferences, calculate_match_v2, sort_key
from .models import AdoptionApplication, Pet


def make_pet(**fields):
    """默认上架中的猫，性格为“安静”。"""
    values = {"pk": 1, "name": "规则测试", "pet_type": "cat", "status": "available",
              "personality": "安静", "listing_type": "adoption", "is_demo": False}
    values.update(fields)
    return Pet(**values)


def run(pet=None, **prefs):
    prefs.setdefault("pet_type", "cat")
    prefs.setdefault("personality", "安静")
    return calculate_match_v2(pet or make_pet(), MatchPreferences(**prefs))


def without_pet(result):
    return {key: value for key, value in result.items() if key != "pet"}


def field_values(pet):
    return {field.attname: getattr(pet, field.attname) for field in Pet._meta.concrete_fields}


RESULT_KEYS = {"pet", "eligible", "score", "reasons", "missing_fields", "rule_version",
               "coverage", "input_snapshot", "excluded_reason"}


class MatchRuleV2Tests(SimpleTestCase):
    def assertScored(self, result, score, known, total):
        self.assertEqual(set(result), RESULT_KEYS)
        self.assertTrue(result["eligible"])
        self.assertIsNone(result["excluded_reason"])
        self.assertEqual(result["score"], score)
        self.assertEqual(result["coverage"], {"known": known, "total": total,
                                              "percent": known * 100 // total})
        self.assertEqual(result["rule_version"], RULE_VERSION)

    def assertExcluded(self, result, reason, total=2):
        self.assertEqual(set(result), RESULT_KEYS)
        self.assertFalse(result["eligible"])
        self.assertIsNone(result["score"])
        self.assertEqual(result["reasons"], [])
        self.assertEqual(result["missing_fields"], [])
        self.assertEqual(result["coverage"], {"known": 0, "total": total, "percent": 0})
        self.assertEqual(result["excluded_reason"], reason)
        self.assertEqual(result["rule_version"], RULE_VERSION)

    def test_rule_version_constant(self):
        self.assertEqual(RULE_VERSION, "p3.1.0")

    def test_r01_cat_quiet_matches_cat_quiet(self):
        result = run()
        self.assertScored(result, 100, 2, 2)
        self.assertEqual(result["missing_fields"], [])
        self.assertEqual(result["reasons"], ["类型符合选择", "性格标签为安静，符合偏好"])

    def test_r02_dog_lively_matches_dog_lively(self):
        result = run(make_pet(pet_type="dog", personality="活泼"), pet_type="dog", personality="活泼")
        self.assertScored(result, 100, 2, 2)
        self.assertEqual(result["reasons"], ["类型符合选择", "性格标签为活泼，符合偏好"])

    def test_r03_lively_pet_against_quiet_preference(self):
        result = run(make_pet(personality="活泼"))
        self.assertScored(result, 60, 2, 2)
        self.assertEqual(result["missing_fields"], [])
        self.assertEqual(result["reasons"], ["类型符合选择", "性格标签为活泼，与安静偏好未吻合"])

    def test_r04_quiet_pet_against_lively_preference(self):
        result = run(personality="活泼")
        self.assertScored(result, 60, 2, 2)
        self.assertEqual(result["missing_fields"], [])
        self.assertEqual(result["reasons"], ["类型符合选择", "性格标签为安静，与活泼偏好未吻合"])

    def test_r05_empty_personality_is_missing(self):
        result = run(make_pet(personality=""))
        self.assertScored(result, 60, 1, 2)
        self.assertEqual(result["missing_fields"], ["personality"])
        self.assertEqual(result["reasons"], ["类型符合选择", "性格信息待补充，暂不能判断此项"])

    def test_r06_none_personality_same_as_empty(self):
        self.assertEqual(without_pet(run(make_pet(personality=None))),
                         without_pet(run(make_pet(personality=""))))

    def test_r07_other_tags_do_not_imply_quiet(self):
        result = run(make_pet(personality="亲人、温顺"))
        self.assertScored(result, 60, 1, 2)
        self.assertEqual(result["missing_fields"], ["personality"])
        self.assertNotIn("性格标签为安静，符合偏好", result["reasons"])

    def test_r08_not_quiet_is_not_substring_match(self):
        result = run(make_pet(personality="不安静"))
        self.assertScored(result, 60, 1, 2)
        self.assertEqual(result["missing_fields"], ["personality"])
        self.assertEqual(result["reasons"][1], "性格信息待补充，暂不能判断此项")

    def test_r09_both_quiet_and_lively_needs_confirmation(self):
        for preference in ("安静", "活泼"):
            with self.subTest(preference=preference):
                result = run(make_pet(personality="安静、活泼"), personality=preference)
                self.assertScored(result, 60, 1, 2)
                self.assertEqual(result["missing_fields"], ["personality"])
                self.assertEqual(result["reasons"][1], "性格标签同时含安静和活泼，待确认，暂不能判断此项")

    def test_r10_very_quiet_is_not_standard_tag(self):
        result = run(make_pet(personality="非常安静"))
        self.assertScored(result, 60, 1, 2)
        self.assertEqual(result["missing_fields"], ["personality"])

    def test_r11_separators_and_duplicate_tags(self):
        samples = ["安静 亲人", "安静\t亲人", "安静,亲人", "安静，亲人", "亲人、安静",
                   "亲人|安静", "亲人/安静", "安静、安静", " 安静 ,, 安静 "]
        for text in samples:
            with self.subTest(personality=text):
                result = run(make_pet(personality=text))
                self.assertScored(result, 100, 2, 2)
                self.assertEqual(result["reasons"], ["类型符合选择", "性格标签为安静，符合偏好"])

    def test_r12_no_personality_preference_known_pet(self):
        result = run(personality="")
        self.assertScored(result, 100, 1, 1)
        self.assertEqual(result["missing_fields"], [])
        self.assertEqual(result["reasons"], ["类型符合选择", "仅评估类型，未评估性格偏好"])

    def test_r13_no_personality_preference_unknown_pet(self):
        result = run(make_pet(personality=""), personality="")
        self.assertScored(result, 100, 1, 1)
        self.assertEqual(result["missing_fields"], [])
        self.assertEqual(result["reasons"], ["类型符合选择", "仅评估类型，未评估性格偏好"])

    def test_r14_vaccination_does_not_change_result(self):
        for personality in ("安静", "", "活泼"):
            with self.subTest(personality=personality):
                outcomes = [without_pet(run(make_pet(personality=personality, vaccinated=value)))
                            for value in (True, False, None)]
                self.assertEqual(outcomes[0], outcomes[1])
                self.assertEqual(outcomes[0], outcomes[2])

    def test_r15_sterilization_does_not_change_result(self):
        for personality in ("安静", "", "活泼"):
            with self.subTest(personality=personality):
                outcomes = [without_pet(run(make_pet(personality=personality, sterilized=value)))
                            for value in (True, False, None)]
                self.assertEqual(outcomes[0], outcomes[1])
                self.assertEqual(outcomes[0], outcomes[2])

    def test_r16_type_conflict_is_excluded(self):
        self.assertExcluded(run(make_pet(pet_type="dog")), "type_conflict")
        for unknown in ("", None, "bird"):
            with self.subTest(pet_type=unknown):
                self.assertExcluded(run(make_pet(pet_type=unknown)), "type_conflict")

    def test_r17_offline_is_excluded(self):
        self.assertExcluded(run(make_pet(status="offline")), "unavailable")

    def test_r18_reserved_is_excluded(self):
        self.assertExcluded(run(make_pet(status="reserved")), "unavailable")
        self.assertExcluded(run(make_pet(status="reserved"), personality=""), "unavailable", total=1)

    def test_r19_adopted_is_excluded(self):
        self.assertExcluded(run(make_pet(status="adopted")), "unavailable")

    def test_r20_repeated_calls_are_identical_and_pure(self):
        for personality in ("安静、亲人", "", "安静、活泼", "活泼"):
            with self.subTest(personality=personality):
                pet = make_pet(personality=personality, vaccinated=None)
                before = field_values(pet)
                first, second = run(pet), run(pet)
                self.assertEqual(first, second)
                self.assertIs(first["pet"], pet)
                self.assertEqual(field_values(pet), before)

    def test_r21_experience_and_care_time_do_not_score(self):
        experiences = ["", "first_time", "experienced"]
        care_times = ["", "lt_1h", "1_to_lt_2h", "gte_2h"]
        for personality, pet_personality in product(("安静", ""), ("安静", "")):
            baseline = run(make_pet(personality=pet_personality), personality=personality)
            for experience, care in product(experiences, care_times):
                with self.subTest(pref=personality, pet=pet_personality, exp=experience, care=care):
                    result = run(make_pet(personality=pet_personality), personality=personality,
                                 experience=experience, daily_care_time=care)
                    for key in ("eligible", "score", "coverage", "reasons", "missing_fields", "excluded_reason"):
                        self.assertEqual(result[key], baseline[key])
                    self.assertEqual(result["input_snapshot"], {
                        "pet_type": "cat", "personality": personality,
                        "experience": experience, "daily_care_time": care})

    def test_r22_pet_type_is_required_and_restricted(self):
        for value in ("", "   ", None, "bird", "Cat", "all"):
            with self.subTest(pet_type=value), self.assertRaises(ValueError):
                MatchPreferences(pet_type=value)

    def test_r23_optional_fields_are_enumerated_and_normalized(self):
        for field, value in (("personality", "温顺"), ("personality", "不安静"),
                             ("experience", "expert"), ("experience", "新手"),
                             ("daily_care_time", "3h"), ("daily_care_time", "gte_3h")):
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                MatchPreferences(pet_type="cat", **{field: value})
        prefs = MatchPreferences(pet_type=" dog ", personality=None, experience=None, daily_care_time=None)
        self.assertEqual((prefs.pet_type, prefs.personality, prefs.experience, prefs.daily_care_time),
                         ("dog", "", "", ""))
        prefs = MatchPreferences(pet_type="cat", personality=" 安静 ", experience=" experienced ",
                                 daily_care_time=" gte_2h ")
        self.assertEqual((prefs.personality, prefs.experience, prefs.daily_care_time),
                         ("安静", "experienced", "gte_2h"))

    def test_r24_demo_and_purchase_are_browsable_but_not_applicable(self):
        for fields in ({"is_demo": True}, {"listing_type": "purchase", "price": 1999}):
            with self.subTest(**fields):
                pet = make_pet(**fields)
                result = run(pet)
                self.assertScored(result, 100, 2, 2)
                self.assertFalse(pet.can_apply)
        # SimpleTestCase 禁止数据库访问，上面的调用若读写数据库会直接报错。

    def test_sort_order_is_score_then_coverage_then_pk(self):
        pets = [make_pet(pk=5, personality=""),          # 60, 50%
                make_pet(pk=4, personality="活泼"),       # 60, 100%
                make_pet(pk=3, personality="安静"),       # 100, 100%
                make_pet(pk=2, personality=""),          # 60, 50%
                make_pet(pk=1, personality="活泼")]       # 60, 100%
        results = sorted((run(pet) for pet in pets), key=sort_key)
        self.assertEqual([item["pet"].pk for item in results], [3, 1, 4, 2, 5])


MATCH_URL = reverse("pet:match")
FULL_QUERY = {"pet_type": "cat", "personality": "安静", "experience": "first_time", "daily_care_time": "gte_2h"}


def create_pet(name, **fields):
    values = {"pet_type": "cat", "status": "available", "listing_type": "adoption", "gender": "female"}
    values.update(fields)
    return Pet.objects.create(name=name, **values)


class MatchViewV2Tests(TestCase):
    """I01–I05：问卷、候选过滤、排序与分页（隔离测试库）。"""

    def test_i01_direct_open_does_not_list_pets(self):
        create_pet("直接访问猫", personality="安静")
        response = self.client.get(MATCH_URL)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context["submitted"])
        self.assertEqual(response.context["results"], [])
        self.assertNotIn("page_obj", response.context)
        self.assertNotContains(response, "直接访问猫")

    def test_i01_valid_submit_keeps_four_selections(self):
        create_pet("保留选择猫", personality="安静")
        response = self.client.get(MATCH_URL, FULL_QUERY)
        form = response.context["form"]
        self.assertTrue(form.is_valid())
        for name, value in FULL_QUERY.items():
            self.assertEqual(form.cleaned_data[name], value)
            self.assertContains(response, f'<option value="{value}" selected>')
        self.assertEqual(response.context["results"][0]["input_snapshot"], FULL_QUERY)

    def test_i01_invalid_values_report_field_errors_without_results(self):
        create_pet("非法输入猫", personality="安静")
        for field, value in (("pet_type", "bird"), ("pet_type", ""), ("personality", "温顺"),
                             ("experience", "expert"), ("daily_care_time", "3h")):
            with self.subTest(field=field, value=value):
                query = {**FULL_QUERY, field: value}
                response = self.client.get(MATCH_URL, query)
                self.assertEqual(response.status_code, 200)
                self.assertIn(field, response.context["form"].errors)
                self.assertEqual(response.context["results"], [])
                self.assertNotContains(response, "非法输入猫")

    def test_i01_forged_rule_version_is_ignored(self):
        create_pet("版本猫", personality="安静")
        response = self.client.get(MATCH_URL, {**FULL_QUERY, "rule_version": "hacked-9"})
        self.assertEqual([item["rule_version"] for item in response.context["results"]], [RULE_VERSION])
        self.assertNotIn("rule_version", response.context["pagination_query"])
        self.assertNotContains(response, "hacked-9")

    def test_i02_only_available_pets_of_chosen_type_are_scored(self):
        quiet = create_pet("安静猫", personality="安静、亲人")
        lively = create_pet("活泼猫", personality="活泼")
        unknown = create_pet("未知猫", personality="亲人")
        for status in ("offline", "reserved", "adopted"):
            create_pet(f"{status}猫", status=status, personality="安静")
        create_pet("安静狗", pet_type="dog", personality="安静")
        response = self.client.get(MATCH_URL, {"pet_type": "cat", "personality": "安静"})
        rows = [(item["pet"].pk, item["score"], item["coverage"]["percent"], item["missing_fields"])
                for item in response.context["results"]]
        self.assertEqual(rows, [(quiet.pk, 100, 100, []), (lively.pk, 60, 100, []),
                                (unknown.pk, 60, 50, ["personality"])])
        for name in ("offline猫", "reserved猫", "adopted猫", "安静狗"):
            self.assertNotContains(response, name)

    def test_i02_experience_and_care_time_do_not_change_results(self):
        create_pet("甲", personality="安静")
        create_pet("乙", personality="")
        create_pet("丙", personality="活泼")

        def rows(query):
            return [(item["pet"].pk, item["score"], item["coverage"])
                    for item in self.client.get(MATCH_URL, query).context["results"]]
        baseline = rows({"pet_type": "cat", "personality": "安静"})
        for experience in ("", "first_time", "experienced"):
            for care in ("", "lt_1h", "1_to_lt_2h", "gte_2h"):
                with self.subTest(experience=experience, care=care):
                    self.assertEqual(rows({"pet_type": "cat", "personality": "安静",
                                           "experience": experience, "daily_care_time": care}), baseline)

    def test_i03_41_pets_paginate_20_20_1_with_stable_order(self):
        groups = {"安静": [], "活泼": [], "": []}
        for index in range(41):
            personality = ("安静", "活泼", "")[index % 3]
            groups[personality].append(create_pet(f"分页猫{index:02d}", personality=personality).pk)
        create_pet("分页狗", pet_type="dog", personality="安静")
        expected = groups["安静"] + groups["活泼"] + groups[""]
        seen = []
        for number, size in ((1, 20), (2, 20), (3, 1)):
            response = self.client.get(MATCH_URL, {**FULL_QUERY, "page": number})
            page = response.context["results"]
            self.assertIsInstance(page, Page)
            self.assertIs(response.context["page_obj"], page)
            self.assertEqual((page.number, len(page), page.paginator.count), (number, size, 41))
            self.assertEqual(response.context["page_range"], [1, 2, 3])
            query = parse_qs(response.context["pagination_query"])
            self.assertEqual(query, {key: [value] for key, value in FULL_QUERY.items()})
            for name, value in FULL_QUERY.items():
                self.assertEqual(response.context["form"].cleaned_data[name], value)
            seen.extend(item["pet"].pk for item in page)
        self.assertEqual(seen, expected)
        self.assertEqual(len(set(seen)), 41)
        back = self.client.get(MATCH_URL, {**FULL_QUERY, "page": 1})
        self.assertEqual([item["pet"].pk for item in back.context["results"]], expected[:20])

    def test_i03_new_submission_and_bad_page_start_reasonably(self):
        for index in range(25):
            create_pet(f"页码猫{index}", personality="安静")
        self.assertEqual(self.client.get(MATCH_URL, FULL_QUERY).context["results"].number, 1)
        self.assertEqual(self.client.get(MATCH_URL, {**FULL_QUERY, "page": "abc"}).context["results"].number, 1)
        self.assertEqual(self.client.get(MATCH_URL, {**FULL_QUERY, "page": 99}).context["results"].number, 2)

    def test_i04_recommendation_does_not_bypass_application_rules(self):
        demo = create_pet("演示猫", personality="安静", is_demo=True)
        purchase = create_pet("购买猫", personality="安静", listing_type="purchase", price=2500)
        real = create_pet("可申请猫", personality="安静")
        response = self.client.get(MATCH_URL, {"pet_type": "cat", "personality": "安静"})
        by_pk = {item["pet"].pk: item for item in response.context["results"]}
        self.assertEqual(set(by_pk), {demo.pk, purchase.pk, real.pk})
        self.assertEqual([by_pk[pk]["pet"].can_apply for pk in (demo.pk, purchase.pk, real.pk)],
                         [False, False, True])
        for pk in (demo.pk, purchase.pk, real.pk):
            self.assertNotContains(response, reverse("pet:adoption_apply", args=[pk]))
        member = get_user_model().objects.create_user("match-member", password="x-Match-2026!")
        self.client.force_login(member)
        for pet in (demo, purchase):
            self.client.post(reverse("pet:adoption_apply", args=[pet.pk]), {"reason": "从推荐进入"})
        self.assertFalse(AdoptionApplication.objects.exists())
        self.client.post(reverse("pet:adoption_apply", args=[real.pk]), {"reason": "从推荐进入"})
        self.assertEqual(list(AdoptionApplication.objects.values_list("pet_id", flat=True)), [real.pk])

    def test_i05_no_candidates_gives_empty_page_without_other_type(self):
        create_pet("只有狗", pet_type="dog", personality="安静")
        create_pet("预留猫", status="reserved", personality="安静")
        create_pet("下架猫", status="offline", personality="安静")
        response = self.client.get(MATCH_URL, {"pet_type": "cat", "personality": "安静"})
        page = response.context["results"]
        self.assertIsInstance(page, Page)
        self.assertEqual((page.number, len(page), page.paginator.count), (1, 0, 0))
        for name in ("只有狗", "预留猫", "下架猫"):
            self.assertNotContains(response, name)


SELF_CHECK_NOTE = "经验与照护时间仅用于自查；现有宠物资料缺少对应需求信息，暂不计入适配分。"


class MatchPageTemplateTests(TestCase):
    """I01/I05/I06 的页面呈现：说明文字、覆盖度、缺失提示与重新填写入口。"""

    def test_i01_prompt_and_self_check_note_once(self):
        response = self.client.get(MATCH_URL)
        self.assertContains(response, "选择类型后查看推荐")
        self.assertContains(response, '<option value="" selected>请选择</option>', html=False)
        self.assertNotContains(response, "？：")
        self.assertNotContains(response, "？:")
        self.assertContains(response, SELF_CHECK_NOTE, count=1)
        self.assertNotContains(response, "data-rule-version")
        submitted = self.client.get(MATCH_URL, FULL_QUERY)
        self.assertContains(submitted, SELF_CHECK_NOTE, count=1)

    def test_i01_results_carry_server_rule_version_and_restart_link(self):
        create_pet("版本页面猫", personality="安静")
        response = self.client.get(MATCH_URL, {**FULL_QUERY, "rule_version": "hacked-9"})
        self.assertContains(response, 'id="pets"')
        self.assertContains(response, f'data-rule-version="{RULE_VERSION}"', count=1)
        self.assertContains(response, f'<a class="match-restart" href="{MATCH_URL}">重新填写</a>', html=False)
        self.assertNotContains(response, "p3.1.0</")  # 版本号不作为可见文字出现

    def test_i03_pagination_links_keep_answers(self):
        for index in range(21):
            create_pet(f"翻页猫{index}", personality="安静")
        response = self.client.get(MATCH_URL, FULL_QUERY)
        self.assertContains(response, "每页最多 20 只")
        self.assertContains(response, "pet_type=cat&amp;personality=%E5%AE%89%E9%9D%99&amp;"
                                      "experience=first_time&amp;daily_care_time=gte_2h&amp;page=2#pets")

    def test_i05_empty_state_has_explanation_restart_and_zero_pagination(self):
        create_pet("只有狗", pet_type="dog", personality="安静")
        response = self.client.get(MATCH_URL, {"pet_type": "cat"})
        self.assertContains(response, "暂时没有符合所选类型的上架资料")
        self.assertContains(response, f'href="{MATCH_URL}">重新填写</a>')
        self.assertContains(response, "共 0 只")
        self.assertContains(response, '<span aria-disabled="true">下一页</span>', html=False)
        self.assertNotContains(response, "只有狗")

    def test_i06_type_only_shows_limitation(self):
        create_pet("只看类型猫", personality="安静")
        response = self.client.get(MATCH_URL, {"pet_type": "cat"})
        self.assertContains(response, "规则适配分 100/100")
        self.assertContains(response, "已知条件 1/1")
        self.assertContains(response, "仅评估类型，未评估性格偏好")
        self.assertContains(response, "本次只选择了类型")
        self.assertNotContains(response, "保证")

    def test_i06_missing_personality_is_labelled_in_chinese(self):
        create_pet("资料不足猫", personality="亲人")
        create_pet("偏好不同猫", personality="活泼")
        response = self.client.get(MATCH_URL, {"pet_type": "cat", "personality": "安静"})
        self.assertContains(response, "规则适配分 60/100", count=2)
        self.assertContains(response, "已知条件 1/2")
        self.assertContains(response, "已知条件 2/2")
        self.assertContains(response, "资料不足：性格", count=1)
        self.assertContains(response, "性格信息待补充，暂不能判断此项")
        self.assertContains(response, "性格标签为活泼，与安静偏好未吻合")
        self.assertNotContains(response, "missing_fields")
        self.assertNotContains(response, ">personality<")
        self.assertContains(response, "不代表领养成功概率")
        self.assertNotContains(response, "保证")

    def test_ordinary_cards_have_no_match_block(self):
        create_pet("普通卡片猫", personality="安静")
        for name in ("pet:home", "pet:pet_list"):
            with self.subTest(view=name):
                response = self.client.get(reverse(name))
                self.assertContains(response, "普通卡片猫")
                for text in ("规则适配分", "已知条件", "match-panel"):
                    self.assertNotContains(response, text)

    def test_card_tags_split_on_whitespace_like_the_rule(self):
        create_pet("空格标签猫", personality="温顺 安静")
        response = self.client.get(MATCH_URL, {"pet_type": "cat", "personality": "安静"})
        self.assertContains(response, "<li>温顺</li>", html=False)
        self.assertContains(response, "<li>安静</li>", html=False)
        self.assertNotContains(response, "<li>温顺 安静</li>", html=False)
        self.assertContains(response, "性格标签为安静，符合偏好")


class CardDisplayTests(SimpleTestCase):
    """卡片展示与规则口径一致；照片高度上限沿用验收清单的 180px。"""

    def test_personality_tags_use_same_separators_as_rule(self):
        pet = make_pet(personality="温顺 安静、亲人|贪吃\u3000爱玩")
        self.assertEqual(pet.personality_tags, ["温顺", "安静", "亲人", "贪吃", "爱玩"])

    def test_card_photo_height_capped_at_180px(self):
        from django.contrib.staticfiles import finders
        css = open(finders.find("css/site.css"), encoding="utf-8").read().replace(" ", "")
        self.assertTrue(".pet-card.pet-photo-frame{aspect-ratio:4/3;max-height:180px;" in css,
                        "卡片照片缺少 max-height:180px")
