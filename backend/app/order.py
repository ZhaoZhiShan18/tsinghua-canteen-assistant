"""Interpret meal requests and match them against the local catalog."""
import math
import re
import unicodedata
from .prompts import ORDER_TASK


CUISINES = {
    "西餐": {
        "terms": ("西餐", "西式", "西方餐"),
        "categories": ("清青快餐-汉堡类", "清青披萨"),
        "names": ("披萨", "汉堡", "三明治", "牛排", "鸡腿堡", "鸡柳堡", "烤腿堡", "鳕鱼堡", "鲜虾堡"),
    },
    "川菜": {
        "terms": ("川菜", "川味", "四川菜", "四川风味"),
        "categories": ("四川风味", "川南荤豆花"),
        "names": ("川味", "川南", "宫保鸡丁", "麻婆豆腐", "鱼香肉丝", "鱼香茄子",
                  "回锅肉", "水煮肉片", "水煮牛肉", "辣子鸡", "自贡小煎鸡"),
    },
    "湘菜": {
        "terms": ("湘菜", "湘味", "湖南菜", "湖南风味"),
        "categories": ("湖南风味", "湘潭风味"),
        "names": ("湘味", "剁椒鱼头", "小炒黄牛肉", "辣椒炒肉"),
    },
    "粤菜": {
        "terms": ("粤菜", "粤味", "广东菜", "广东风味"),
        "categories": ("广东风味", "港式烧腊"),
        "names": ("粤式", "白切鸡", "广式烧鸭", "豉汁蒸排骨"),
    },
    "东北菜": {"terms": ("东北菜", "东北风味"), "categories": ("东北大砂锅",),
              "names": ("锅包肉", "地三鲜", "小鸡炖蘑菇", "东北")},
    "淮扬菜": {"terms": ("淮扬菜", "淮扬风味"), "categories": ("淮扬风味",),
              "names": ("淮扬", "大煮干丝", "清炖狮子头")},
    "韩式": {"terms": ("韩餐", "韩国料理", "韩国菜", "韩式"),
             "categories": ("韩式风味",), "names": ("韩式", "春川", "石锅拌饭", "泡菜汤")},
    "清真": {"terms": ("清真",), "categories": (), "names": ()},
}


def cuisine_basis(dish, cuisine):
    rules = CUISINES[cuisine]
    category = dish["category"]
    if any(term in dish["name"] for term in rules["names"]):
        return f"菜名「{dish['name']}」"
    other_markers = {"川菜": ("湘味", "湖南", "粤式"), "湘菜": ("川味", "粤式"), "粤菜": ("川味", "湘味")}
    if any(marker in dish["name"] for marker in other_markers.get(cuisine, ())):
        return ""
    if category in rules["categories"]:
        return f"菜单分类「{category}」"
    return ""


NUMBER = r"(?:\d+(?:\.\d+)?|[零〇一二两三四五六七八九十百千]+)"
NUMERALS = dict(zip("零一二三四五六七八九", range(10))) | {"〇": 0, "两": 2}
FLOOR = re.compile(r"(?P<basement>B[1-9]F?|负[一二两三1-9][楼层])|(?P<level>[一二两三四五六七八九1-9])\s*(?:楼|层|F)", re.I)
MEALS = {"早上": "breakfast", "早饭": "breakfast", "早餐": "breakfast", "午餐": "lunch",
         "中午": "lunch", "午饭": "lunch", "中饭": "lunch", "今晚": "dinner",
         "晚上": "dinner", "晚饭": "dinner", "晚餐": "dinner"}
SPICY = ("辣", "剁椒", "泡椒", "红油", "干锅", "麻婆", "水煮肉", "水煮鱼", "香锅",
         "宫保", "青椒", "线椒", "藤椒", "椒麻", "口味茄子", "回锅肉")
FRIED = ("炸", "油条", "酥")
FOODS = {
    "鸡肉": ("鸡肉", "鸡胸肉", "鸡胸", "鸡腿", "鸡丁", "鸡柳", "烧鸡", "小煎鸡", "辣子鸡"),
    "鱼": ("鱼", "鲈鱼", "鲫鱼", "鱼片", "鱼肉", "鳕鱼"),
    "牛肉": ("牛肉", "肥牛", "牛腩", "牛排", "牛柳"),
    "猪肉": ("猪肉", "排骨", "五花肉", "回锅肉", "肉片", "猪排", "里脊"),
    "羊肉": ("羊肉", "羊排", "羊腿"),
    "鸡蛋": ("鸡蛋", "炒蛋", "蒸蛋", "煎蛋", "茶叶蛋"),
    "豆制品": ("豆腐", "豆干", "豆花", "豆皮", "豆浆", "豆制品"),
    "米饭": ("米饭", "杂粮饭", "白饭", "糙米饭"),
    "面条": ("面条", "面", "拌面", "拉面", "拉条子", "河粉", "米线"),
    "蔬菜": ("蔬菜", "青菜", "绿叶菜", "绿叶蔬菜"),
    "番茄炒蛋": ("番茄炒蛋", "番茄炒鸡蛋", "西红柿炒鸡蛋", "西红柿鸡蛋"),
    "汤": ("汤", "羹"),
}
PREFERENCES = {
    "清淡": ("清淡", "少油", "口味淡", "不油腻", "来点轻的", "温和"),
    "香辣": ("微辣", "有点辣", "带点辣", "香辣", "麻辣", "辣一点", "重口"),
    "高蛋白": ("高蛋白", "蛋白质多", "蛋白质高", "补充蛋白质", "补蛋白", "多点蛋白质", "多些蛋白质", "蛋白质丰富", "想吃蛋白质", "练完", "健身餐", "增肌", "做完力量训练", "健身后", "训练后"),
    "低脂": ("低脂", "减脂", "少油腻"),
    "多蔬菜": ("多点菜", "多点蔬菜", "多些蔬菜", "多蔬菜", "蔬菜多", "多些绿叶"),
    "实惠": ("便宜一点", "省钱", "实惠", "性价比", "划算", "便宜点"),
    "低热量": ("低热量", "热量低", "低卡"),
    "管饱": ("顶饱", "管饱", "饱腹"),
}
FORMS = {"盖饭": ("盖饭", "盖浇饭", "滑蛋饭"), "便当": ("便当", "盒饭"), "米粉": ("米粉", "河粉", "米线"),
         "汉堡": ("汉堡", "鸡腿堡", "鸡柳堡", "烤腿堡", "鳕鱼堡", "鲜虾堡"),
         "披萨": ("披萨", "匹萨"), "三明治": ("三明治",), "牛排": ("牛排",)}
ANIMAL_WORDS = ("肉", "鸡", "牛", "羊", "鸭", "鱼", "虾", "蟹", "蚝", "骨", "贝", "肠", "腊")
PLANT_MAINS = {"红烧豆腐", "家常豆腐", "香煎豆腐", "北豆腐", "拌豆腐", "凉拌豆腐"}
UNCHECKABLE = {
    "排队时间": ("排队", "人少", "出餐快", "不用等", "最快"),
    "实时距离": ("最近", "离我近", "离我最"),
    "实时库存": ("今天有货", "还没卖完", "现做", "刚出锅"),
    "实际辣度": ("微辣", "有一点辣", "不要太辣", "别太辣"),
    "清真资质": ("清真",),
}
NEGATIVE = re.compile(
    r"(?:过敏|不吃|不要|别放|忌口|避开|不含|不能吃|不想吃)\s*(.+?)(?=想吃|要吃|预算|最好|但|[。;]|$)"
)


def read_number(text):
    try:
        return float(text)
    except ValueError:
        if not any(unit in text for unit in "十百千"):
            return float("".join(str(NUMERALS[ch]) for ch in text))
        total, digit = 0, None
        for ch in text:
            if ch in NUMERALS:
                digit = NUMERALS[ch]
            else:
                total += (digit if digit is not None else 1) * {"十": 10, "百": 100, "千": 1000}[ch]
                digit = None
        return total + (digit or 0)


def distinct(values):
    return list(dict.fromkeys(values))


def food_matches(dish, food):
    name = dish["name"]
    if food == "面条":
        return name.endswith("面") or any(word in name for word in FOODS["面条"] if word != "面")
    if food == "蔬菜":
        return dish["plate_role"] == "蔬菜"
    if food == "鱼" and ("鱼香" in name or "鱿鱼" in name):
        return any(word in name for word in ("鱼片", "鱼肉", "鲈鱼", "鳕鱼"))
    return any(word in name for word in FOODS.get(food, (food,)))


def vegetarian_dish(dish, vegan):
    name = dish["name"]
    if any(word in name for word in ANIMAL_WORDS if word != "鸡") or ("鸡" in name and "鸡蛋" not in name):
        return False
    if vegan and any(word in name for word in ("蛋", "奶", "黄油", "蜂蜜")):
        return False
    return (dish["plate_role"] == "蔬菜" or name in PLANT_MAINS
            or any(food_matches(dish, food) for food in ("米饭", "蔬菜"))
            or (name in ("玉米", "红薯", "馒头", "小米粥", "白粥", "原味豆浆"))
            or (not vegan and name in ("蒸蛋", "水煮蛋", "茶叶蛋", "白煮蛋")))


def parse_order(text, default_meal, canteens, previous=None, dish_names=()):
    text = unicodedata.normalize("NFKC", text).strip()
    previous = previous or {}
    followup = re.match(r"^(?:那就|再来|再换|换个|换一份|换成|改成|改吃|还是|上一份|刚才|预算|便宜一点|清淡一点|少辣一点)", text)
    order = dict(previous) if followup else {}
    order.pop("parser_note", None)
    if any(phrase in text for phrase in ("换成", "改成", "改吃")):
        for key in ("prefer_foods", "require_foods", "cuisines", "cuisine", "single", "forms"):
            order.pop(key, None)
    meal = next((MEALS[term] for term in MEALS if term in text), default_meal)
    money = re.search(rf"(?:预算|最多|不超过|控制在)\s*(?:改为|改成|改到|降到|调到|是|为)?\s*({NUMBER})\s*(?:(?:元|块)钱?)?|({NUMBER})\s*(?:元|块钱?|以内|以下)", text)
    if money:
        value = read_number(money[1] or money[2])
        if not math.isfinite(value) or not 0 < value <= 10000:
            raise ValueError("预算应在 0 到 10000 元之间，且大于 0 元")
        order["budget"] = value
    locations = [name for name in canteens if name in text or (name in ("紫荆园", "桃李园") and name[:-1] in text)]
    if locations:
        order["canteens"] = locations
        names = "|".join(re.escape(n.rstrip("园")) for n in locations)
        if re.search(rf"(?:最好|优先|尽量)(?:在|去|选)?\s*(?:{names})", text):
            order["preferred_canteen"] = locations[0]
            order["canteens"] = []
        else:
            order.pop("preferred_canteen", None)
        order.pop("canteen", None)
    if re.search(r"不限食堂|食堂都行|哪(?:家|个)食堂都行|全校食堂", text):
        order["any_canteen"] = True
        if not locations:
            order["canteens"] = []
            order.pop("canteen", None)
    floors = FLOOR.finditer(text)
    found_floors = []
    for hit in floors:
        level = hit["level"]
        code = f"{int(read_number(level))}F" if level else (
            "B" + hit["basement"][1] + "F" if hit["basement"][0].upper() == "B" else
            f"B{int(read_number(hit['basement'][1]))}F")
        found_floors.append(code)
    if found_floors:
        floor_key = "preferred_floors" if re.search(r"(?:最好|尽量|优先).{0,12}(?:楼|层|[0-9]F)", text, re.I) else "floors"
        order[floor_key] = distinct(found_floors)
        order.pop("floors" if floor_key == "preferred_floors" else "preferred_floors", None)

    avoids = list(order.get("avoid", []))
    for found in NEGATIVE.finditer(text):
        for word in re.split(r"[、,，\s]+|以及|还有|和|及", found[1]):
            if any(place in word for place in locations) or FLOOR.search(word):
                continue
            if word and not any(term in word for term in ("元", "块", "清淡", "午餐", "晚餐", "早餐", "过敏")):
                avoids.append(word.removeprefix("任何").removeprefix("一点").removesuffix("的"))
    allergy_clauses = []
    for clause in re.split(r"[,，;。；]", text):
        if clause.strip().endswith("过敏") and not re.search(r"没有|不过敏|无.*过敏", clause):
            subject = clause.split("对")[-1].strip().removesuffix("过敏")
            subject = re.sub(r"^(?:我|本人)", "", subject)
            avoids.extend(re.split(r"[、\s]+|和|及", subject))
            allergy_clauses.append(clause)
    positive = NEGATIVE.sub(" ", text)
    for clause in allergy_clauses:
        positive = positive.replace(clause.removesuffix("过敏"), " ")
    if re.search(r"不辣|免辣|不加辣|无辣|不放辣", text) or any(term in avoids for term in ("辣", "辣椒", "辣的")):
        order["no_spicy"] = True
    if any(w in text for w in ("少辣", "别太辣", "不要太辣")) or any(word in positive for word in PREFERENCES["清淡"]):
        order["light"] = True
    if re.search(r"(?:不吃|不要|不)(?:油)?炸", text):
        order["no_fried"] = True
    if any(word in positive for word in ("全素", "纯素", "素食", "吃素", "素餐")) or "肉" in avoids:
        order["vegetarian"] = "vegan" if any(word in positive for word in ("全素", "纯素")) else "vegetarian"
    forms = [kind for kind, aliases in FORMS.items() if any(alias in positive for alias in aliases)]
    if forms:
        order["forms"] = forms
    if forms or any(word in positive for word in ("一人餐", "单点", "套餐", "只要一份", "一份就够", "单品")):
        order["single"] = True
    if avoids:
        order["avoid"] = distinct(word for word in avoids if word)

    cuisines = [c for c, rules in CUISINES.items() if any(term in positive for term in rules["terms"])]
    if "清真" in cuisines:
        raise ValueError("菜单缺少清真资质信息，无法按这项要求核实")
    if cuisines:
        order["cuisines"] = cuisines
        order.pop("cuisine", None)
        if "西餐" in cuisines:
            order["single"] = True
    if not cuisines and re.search(r"(?:想吃|来点|来个)(?:江浙|西北|云南|鲁|闽|徽|浙|苏|赣|日|泰|印度)菜", positive):
        raise ValueError("这类菜系缺少可核实的菜单标签。可以改用具体菜名或食材")

    preferences = [label for label, words in PREFERENCES.items() if any(word in positive for word in words)]
    order["prefer_styles"] = distinct(order.get("prefer_styles", []) + preferences)
    clauses = re.split(r"[、,，;。；]|最好|但", positive)
    liked = list(order.get("prefer_foods", []))
    required = list(order.get("require_foods", []))
    for clause in clauses:
        exact = sorted({name for name in dish_names if len(name) >= 2 and name in clause}, key=lambda name: (-len(name), name))
        exact = [name for name in exact if not any(name != other and name in other for other in exact)]
        if exact:
            liked.extend(exact)
            if re.search(r"必须|一定要|只吃|只想吃|得有", clause):
                required.extend(exact)
            continue
        choices = [food for food, names in FOODS.items() if any(
            token in clause for token in (food, *names) if token not in ("面", "鱼")
        ) or (food == "鱼" and re.search(r"吃鱼|要鱼|来条鱼|有鱼", clause))
          or (food == "面条" and (
              clause.strip() == "面" or re.search(
                  r"(?:吃|要|来)(?:点|些|一碗|碗|一份)?面(?=$|[\s，,。！!？?；;]|条|食|汤)", clause
              )
          ))]
        if re.search(r"(?:必须|一定要|只想吃|只吃|得有|要有)", clause):
            required.extend(choices)
        else:
            liked.extend(choices)
    order["prefer_foods"] = distinct(liked)
    order["require_foods"] = distinct(required)
    unresolved = [label for label, words in UNCHECKABLE.items() if any(word in text for word in words)]
    if unresolved:
        order["unverified"] = unresolved
    return meal, normalize_order(order)


def normalize_order(order):
    """Keep nutrition preferences out of literal dish-name matching, including saved orders."""
    result = dict(order or {})
    styles = list(result.get("prefer_styles", []))
    for key in ("prefer_foods", "require_foods"):
        foods = []
        for food in result.get(key, []):
            if food in PREFERENCES or food in ("蛋白质", "蛋白质丰富", "补充蛋白质", "多点蛋白质"):
                styles.append("高蛋白" if food not in PREFERENCES else food)
            else:
                foods.append(food)
        result[key] = distinct(foods)
    result["prefer_styles"] = distinct(styles)
    return result


def supported_order(text, order):
    return any(order.values()) or any(term in text for term in MEALS)


def enhance_order(text, order, ask_model):
    text = unicodedata.normalize("NFKC", text).strip()
    prompt = ORDER_TASK + " style仅限：" + "、".join(PREFERENCES) + "。点餐原句数据：" + repr(text)
    data = ask_model(prompt)
    hints = data.get("hints") if isinstance(data, dict) else None
    if not isinstance(hints, list):
        raise ValueError("模型未返回点餐条件")
    result = normalize_order(order)
    keys = {"style": "prefer_styles", "like": "prefer_foods", "require": "require_foods",
            "avoid": "avoid", "unknown": "unverified"}
    for hint in hints[:12]:
        if not isinstance(hint, dict):
            continue
        kind, value, quote = (hint.get(key) for key in ("type", "value", "quote"))
        if not all(isinstance(field, str) for field in (kind, value, quote)):
            continue
        if kind not in keys or not quote or quote not in text or not 1 <= len(value) <= 40:
            continue
        if kind == "style" and (value not in PREFERENCES or not any(word in quote for word in PREFERENCES[value])):
            continue
        if kind == "unknown" and not (
            any(word in quote for words in UNCHECKABLE.values() for word in words)
            or any(word in quote for word in ("温度", "热的", "凉的", "烫", "现炒", "交叉污染"))
            or re.search(r"(?:蛋白质|脂肪|碳水|热量).*\d+\s*(?:克|g|千卡|卡)", quote, re.I)
        ):
            continue
        if kind in ("avoid", "require", "like") and not any(
            word in quote for word in (value, *FOODS.get(value, ())) if word != "面"
        ):
            continue
        # Inspect the containing clause, not only the model's possibly shortened quote.
        clauses = re.split(r"[,，;；。！!?？]", text)
        contexts = [clause for clause in clauses if quote in clause]
        negative = ("不吃", "不要", "别放", "不想吃", "过敏", "不含", "不能吃", "避开", "忌口")
        if kind in ("like", "require", "style") and contexts and all(
            any(word in clause for word in negative) and value not in parse_order(clause, "lunch", [])[1].get("prefer_foods", [])
            for clause in contexts
        ):
            continue
        if kind == "require" and not any(w in quote for w in ("必须", "一定", "得有", "只吃", "只想吃", "要有")):
            continue
        if kind == "avoid" and not any(w in quote for w in ("不", "别", "避开", "过敏", "忌", "碰不得")):
            continue
        key = keys[kind]
        result[key] = distinct(result.get(key, []) + [value])
    return normalize_order(result)


def dish_preferences(dish, order):
    if order.get("no_spicy") and any(word in dish["name"] for word in SPICY):
        return False
    if order.get("no_fried") and any(word in dish["name"] for word in FRIED):
        return False
    return not order.get("vegetarian") or vegetarian_dish(dish, order["vegetarian"] == "vegan")


def matches_form(dish, form):
    return any(word in dish["name"] or word in (dish["category"] or "") for word in FORMS[form])


def matched_cuisine(dish, order):
    cuisines = order.get("cuisines") or ([order["cuisine"]] if order.get("cuisine") else [])
    return next(((cuisine, basis) for cuisine in cuisines if (basis := cuisine_basis(dish, cuisine))), ("", ""))
