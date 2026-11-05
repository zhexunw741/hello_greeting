"""萌宠匹配规则。分数只表示规则适配程度，不代表领养成功率或健康承诺。

- calculate_match：历史基线（V0.1），基础 40、类型 30、性格 20、疫苗与绝育各 5；
  仅保留作对照，页面不再调用。
- calculate_match_v2：P3 第二版规则 p3.1.0，先按状态和类型硬过滤，再按类型 60、
  性格 40 计分；疫苗、绝育、养宠经验和照护时间都不计分。
"""
import re
from dataclasses import dataclass
from typing import TypedDict

RULE_VERSION = "p3.1.0"

PET_TYPES = ("cat", "dog")
PERSONALITIES = ("安静", "活泼")
EXPERIENCES = ("first_time", "experienced")
DAILY_CARE_TIMES = ("lt_1h", "1_to_lt_2h", "gte_2h")

TYPE_WEIGHT, PERSONALITY_WEIGHT = 60, 40
TAG_SEPARATORS = re.compile(r"[、,，|/\s]+")


def calculate_match(pet, prefer_type, prefer_personality):
    """历史基线：规则分为 40～100，返回宠物、分数及原因。"""
    prefer_type = (prefer_type or "").strip()
    prefer_personality = (prefer_personality or "").strip()
    score, reasons = 40, ["基础分40"]
    if prefer_type and pet.pet_type == prefer_type:
        score += 30
        reasons.append("类型符合偏好 +30")
    if prefer_personality and prefer_personality in (pet.personality or ""):
        score += 20
        reasons.append("性格符合偏好 +20")
    if pet.vaccinated:
        score += 5
        reasons.append("已接种疫苗 +5")
    if pet.sterilized:
        score += 5
        reasons.append("已绝育 +5")
    return {"pet": pet, "score": min(score, 100), "reasons": reasons}


def _normalize(value, field, choices, required=False):
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise ValueError(f"{field} 必须是字符串")
    value = value.strip()
    if (value or required) and value not in choices:
        raise ValueError(f"{field} 不是可接受的取值：{value!r}")
    return value


@dataclass(frozen=True)
class MatchPreferences:
    pet_type: str
    personality: str = ""
    experience: str = ""
    daily_care_time: str = ""

    def __post_init__(self):
        for field, choices, required in (("pet_type", PET_TYPES, True),
                                         ("personality", PERSONALITIES, False),
                                         ("experience", EXPERIENCES, False),
                                         ("daily_care_time", DAILY_CARE_TIMES, False)):
            object.__setattr__(self, field, _normalize(getattr(self, field), field, choices, required))

    def snapshot(self):
        return {"pet_type": self.pet_type, "personality": self.personality,
                "experience": self.experience, "daily_care_time": self.daily_care_time}


class Coverage(TypedDict):
    known: int
    total: int
    percent: int


class MatchResult(TypedDict):
    pet: object
    eligible: bool
    score: int | None
    reasons: list[str]
    missing_fields: list[str]
    rule_version: str
    coverage: Coverage
    input_snapshot: dict[str, str]
    excluded_reason: str | None


def known_personality(text):
    """返回唯一可识别的规范性格标签；无可识别标签或同时出现两种时返回空字符串。"""
    tags = {tag for tag in TAG_SEPARATORS.split(text or "") if tag}
    found = [tag for tag in PERSONALITIES if tag in tags]
    return found[0] if len(found) == 1 else ""


def _has_conflicting_personality(text):
    tags = {tag for tag in TAG_SEPARATORS.split(text or "") if tag}
    return all(tag in tags for tag in PERSONALITIES)


def calculate_match_v2(pet, preferences: MatchPreferences) -> MatchResult:
    total = 2 if preferences.personality else 1
    result = MatchResult(pet=pet, eligible=False, score=None, reasons=[], missing_fields=[],
                         rule_version=RULE_VERSION,
                         coverage={"known": 0, "total": total, "percent": 0},
                         input_snapshot=preferences.snapshot(), excluded_reason=None)
    if pet.status != "available":
        result["excluded_reason"] = "unavailable"
        return result
    if pet.pet_type not in PET_TYPES or pet.pet_type != preferences.pet_type:
        result["excluded_reason"] = "type_conflict"
        return result

    known, earned = 1, TYPE_WEIGHT
    reasons = ["类型符合选择"]
    if not preferences.personality:
        reasons.append("仅评估类型，未评估性格偏好")
        score = 100  # 只启用类型维度：60/60 换算为 100
    else:
        tag = known_personality(pet.personality)
        if tag == preferences.personality:
            known, earned = 2, earned + PERSONALITY_WEIGHT
            reasons.append(f"性格标签为{tag}，符合偏好")
        elif tag:
            known = 2
            reasons.append(f"性格标签为{tag}，与{preferences.personality}偏好未吻合")
        else:
            result["missing_fields"] = ["personality"]
            reasons.append("性格标签同时含安静和活泼，待确认，暂不能判断此项"
                           if _has_conflicting_personality(pet.personality)
                           else "性格信息待补充，暂不能判断此项")
        score = earned
    result.update(eligible=True, score=score, reasons=reasons,
                  coverage={"known": known, "total": total, "percent": known * 100 // total})
    return result


def sort_key(result):
    """稳定排序：分数降序 → 覆盖度降序 → 宠物主键升序。"""
    return (-result["score"], -result["coverage"]["percent"], result["pet"].pk)
