"""Local food estimates, dietary history, and meal-request parsing."""
import re
import math
from datetime import date, timedelta

from .nutrition import RECIPES, ROUGH, recipe_range, fiber_range

METRICS = ("kcal", "protein_g", "fat_g", "cho_g")
FIELDS = [metric + "_" + end for metric in METRICS for end in ("min", "max")]
ROLES = {
    "套餐": ("汉堡", "盖饭", "炒饭", "鸡肉卷", "披萨", "炒面", "三明治", "便当", "牛肉面"),
    "饮品": ("奶茶", "可乐", "果汁", "酸奶", "牛奶", "咖啡"),
    "主食": ("米饭", "面包", "馒头", "玉米", "红薯"),
    "蔬菜": ("青菜", "白菜", "西兰花", "菠菜", "油菜"),
    "蛋白质": ("鸡蛋", "豆腐", "鸡胸", "鱼肉"),
}
QUANTITY = re.compile(r"(\d+(?:\.\d+)?|半|一|两|二|三)\s*(毫升|ml|克|g|杯|份|个|碗|瓶)", re.I)
LABEL = re.compile(r"^(.+?)\s*\[标签\s+([\d.]+)\s+([\d.]+)\s+([\d.]+)\s+([\d.]+)\]$")
MODEL = re.compile(r"^(.+?)\s*\[估算 ((?:[\d.]+ ){7}[\d.]+)\]$")


def valid_ranges(values):
    return (isinstance(values, list) and len(values) == 8
            and all(type(v) in (int, float) and math.isfinite(v) and 0 <= v <= 10000 for v in values)
            and all(values[i] <= values[i+1] for i in (0, 2, 4, 6)))


def text_estimate(text):
    """Return per-entry values before the meal item's consumed fraction."""
    match = MODEL.fullmatch(text.strip())
    if match:
        try:
            values = list(map(float, match[2].split()))
            if valid_ranges(values):
                return values, "AI 模型按食物描述及份量估算，实际配方和油糖量未知", food_role(match[1])
        except ValueError:
            pass
    label = LABEL.fullmatch(text.strip())
    if label:
        try:
            values = [float(n) for n in label.groups()[1:]]
            if all(0 <= n <= 10000 for n in values):
                return [n for v in values for n in (v, v)], "包装标签（按填写的一份）", food_role(label[1])
        except ValueError:
            pass
    matches = list(QUANTITY.finditer(text))
    if len(matches) > 1:
        return None, "请拆成单项或填标签", ""
    name = QUANTITY.sub("", text).strip().replace("白米饭", "米饭")
    role = food_role(name)
    count, unit = 1., "份"
    if matches:
        amount, unit = matches[0].groups()
        number = {"半": .5, "一": 1, "二": 2, "两": 2, "三": 3}.get(amount)
        count = number if number is not None else float(amount)
    if "+" in name or "、" in name or "和" in name:
        return None, "请拆成单项记录", ""
    if "可乐" in name:
        if unit.lower() in ("毫升", "ml"):
            ml = count
        elif unit in ("杯", "份", "瓶", "碗"):
            ml = count * (500 if unit == "瓶" else 250)
        else:
            return None, "可乐请填写毫升数、杯数或包装标签", "饮品"
        zero = any(word in name.lower() for word in ("无糖", "零度", "zero", "健怡"))
        kcal, carb = (0, 0) if zero else (43, 10.6)
        values = [kcal*ml/100]*2 + [0, 0, 0, 0] + [carb*ml/100]*2
        basis = f"按{'无糖' if zero else '普通含糖'}可乐约{ml:g}毫升参考值折算（默认一杯250毫升、一瓶500毫升），以实际容量及标签为准"
        return values, basis, "饮品"
    if name in ("无糖豆浆", "豆浆"):
        name = "豆浆"
        role = "蛋白质"
    if name in RECIPES:
        values = recipe_range(name)[:8]
        if unit.lower() in ("克", "g", "毫升", "ml"):
            if unit.lower() in ("毫升", "ml") and name != "豆浆":
                return None, "缺少体积换算", role
            count /= sum(grams for _, grams, _ in RECIPES[name])
        elif unit in ("杯", "碗", "瓶") and name == "豆浆":
            if unit == "瓶":
                return None, "请填写瓶装容量或标签", role
        return [v * count for v in values], "参考配方折算（豆浆每参考份约250毫升）" if name == "豆浆" else "按参考配方和记录份量折算", role
    if role and unit in ("杯", "个", "份", "碗"):
        return [v * count for v in ROUGH[role]], "按常见一份的类别区间粗估；品牌、糖油和大小会改变结果", role
    return None, "缺少可靠依据，可补充包装标签", role


def food_role(name):
    return next((role for role, words in ROLES.items() if any(w in name for w in words)), "")


def text_fiber(text):
    if LABEL.fullmatch(text.strip()) or MODEL.fullmatch(text.strip()):
        return None  # Those formats contain no fiber field.
    matches = list(QUANTITY.finditer(text))
    if len(matches) > 1:
        return None
    name = QUANTITY.sub("", text).strip().replace("白米饭", "米饭")
    values = fiber_range(name)
    if values is None:
        return (0, 0) if "可乐" in name else None
    count = 1
    if matches:
        amount, unit = matches[0].groups()
        count = {"半": .5, "一": 1, "二": 2, "两": 2, "三": 3}.get(amount)
        count = float(amount) if count is None else count
        if unit.lower() in ("克", "g"):
            count /= sum(grams for _, grams, _ in RECIPES[name])
        elif unit.lower() in ("毫升", "ml"):
            return None
    return tuple(value * count for value in values)


def describe(row):
    raw = row["free_text"] or ""
    if MODEL.fullmatch(raw) or LABEL.fullmatch(raw):
        values, basis, role = text_estimate(raw)
        if values:
            return values, basis, row["plate_role"] or role
    if row["dish_id"] and row["kcal_min"] is not None:
        vals = [row[key] for key in FIELDS]
        return vals, row["nutrition_note"] or "菜单估算", row["plate_role"] or ""
    return text_estimate(raw)


def recorded_food(row):
    text = row["name"] or row["free_text"] or ""
    marker = LABEL.fullmatch(text) or MODEL.fullmatch(text)
    text = marker[1] if marker else text
    qty = QUANTITY.search(text)
    units = 1.0
    if qty:
        amount, unit = qty.groups()
        count = {"一":1,"二":2,"两":2,"三":3,"半":0.5}.get(amount)
        count = float(amount) if count is None else count
        text = QUANTITY.sub("", text).strip()
        if unit.lower() in ("g","克","ml","毫升"):
            recipe = RECIPES.get(text.replace("无糖豆浆","豆浆").replace("白米饭","米饭"))
            units = count / sum(g for _,g,_ in recipe) if recipe else 0
        else:
            units = count
    return text, units * row["portion"]


def rows_between(conn, uid, start, end):
    return conn.execute("""
        SELECT l.day,l.meal,i.dish_id,i.free_text,i.portion,i.is_extra,d.name,d.plate_role,d.protein_kind,
               d.nutrition_note,d.kcal_min,d.kcal_max,d.protein_g_min,d.protein_g_max,
               d.fat_g_min,d.fat_g_max,d.cho_g_min,d.cho_g_max
        FROM meal_logs l JOIN meal_items i ON i.log_id=l.id LEFT JOIN dishes d ON d.id=i.dish_id
        WHERE l.user_id=? AND l.day BETWEEN ? AND ? ORDER BY l.day,i.id
    """, (uid, start, end)).fetchall()


def week_review(conn, uid, day):
    end = date.fromisoformat(day)
    result = []
    for offset in (0, 7):
        last = end - timedelta(days=offset)
        first = last - timedelta(days=6)
        rows = rows_between(conn, uid, first.isoformat(), last.isoformat())
        veg = {r["day"] for r in rows if describe(r)[2] == "蔬菜"}
        result.append({"start": str(first), "end": str(last), "days": len({r["day"] for r in rows}),
                       "veg": len(veg), "foods": len({recorded_food(r)[0] for r in rows}),
                       "proteins": sorted({r["protein_kind"] for r in rows if r["protein_kind"]})})
    return result
