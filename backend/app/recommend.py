from __future__ import annotations

import itertools
import json
import random
import re
from collections import Counter
from datetime import datetime, timedelta, timezone

from .nutrition import RECIPES, fiber_range
from .diet import describe, recorded_food, rows_between
from .order import FOODS, FRIED, SPICY, dish_preferences, food_matches, matched_cuisine, matches_form, normalize_order
from .catalog import AREAS
from .llm import explain_plate, template_reason

TZ = timezone(timedelta(hours=8))


def today_str() -> str:
    return datetime.now(TZ).date().isoformat()


def now_iso() -> str:
    return datetime.now(TZ).isoformat(timespec="seconds")


def split_keywords(text: str | None) -> list[str]:
    if not text:
        return []
    chunks = text.replace("，", ",").replace("、", ",").replace("；", ",").replace(" ", ",").split(",")
    return [item.strip() for item in chunks if item.strip()]


def supply_label(status: str) -> str:
    if status == "assumed_breakfast":
        return "常见早餐补充，供应待确认"
    if status == "assumed_rice":
        return "菜单未单列，按窗口常备补充"
    return "食堂菜谱"


def price_ceiling(row) -> float:
    return row["price_max"] if row["price_max"] is not None else float("inf")


def floors_for_meal(conn, canteen: str, meal: str) -> list[str] | None:
    known = conn.execute("SELECT COUNT(*) AS n FROM hours WHERE canteen=?", (canteen,)).fetchone()["n"]
    floors = [row["floor"] for row in conn.execute("SELECT DISTINCT floor FROM dishes WHERE canteen=? ORDER BY floor", (canteen,))]
    if not known:
        return floors
    open_floors = [
        row["floor"]
        for row in conn.execute("SELECT floor FROM hours WHERE canteen=? AND meal=? ORDER BY floor", (canteen, meal))
    ]
    return open_floors


def dish_blocked(dish, allergens: list[str], avoids: list[str], disliked: set[str], excluded: set[str]) -> bool:
    if dish["id"] in disliked or dish["id"] in excluded:
        return True
    return matches_ingredient(dish, (*allergens, *avoids)) or any(
        term in FOODS and food_matches(dish, term) for term in (*allergens, *avoids)
    )


def matches_ingredient(dish, words) -> bool:
    name = dish["name"]
    ingredients = [row[0] for row in RECIPES.get(name, ())]
    return any(word and (word in name or any(word in ingredient for ingredient in ingredients))
               for word in words)


def allergen_warning(dish, allergens: list[str]) -> str:
    if not allergens:
        return ""
    if matches_ingredient(dish, allergens):
        return "菜名或参考配方含有已填写的过敏原，请避开"
    return "成分不明，请向窗口确认"


def combo_key(staple, protein, vegetable):
    return tuple(item["id"] if item is not None else None for item in (staple, protein, vegetable))


def breakfast_choices(conn, canteen, budget=None, allergens=(), avoids=(), disliked=(), excluded=(), order=None):
    staples = ("包子", "肉包", "菜包", "大包", "烧麦", "煎饼", "烧饼", "鸡蛋饼", "花卷", "馒头", "发糕", "油条", "豆沙包", "玉米贴饼")
    sides = ("茶叶蛋", "卤鸡蛋", "热卤鸡蛋", "煮鸡蛋", "水煮蛋", "白煮蛋", "荷包蛋")
    choices = []
    singles = []
    for floor in floors_for_meal(conn, canteen, "breakfast"):
        if order and order.get("floors") and floor not in order["floors"]:
            continue
        rows = conn.execute("SELECT * FROM dishes WHERE canteen=? AND floor=?", (canteen, floor))
        mains, porridges, extras = [], [], []
        for dish in rows:
            if dish_blocked(dish, allergens, avoids, disliked, excluded) or (order and not dish_preferences(dish, order)):
                continue
            name = dish["name"].strip()
            if name.endswith(staples):
                mains.append(dish)
            elif name.endswith("粥"):
                porridges.append(dish)
            elif name in sides or name.endswith(("豆浆", "纯牛奶", "豆腐脑")):
                extras.append(dish)
        for main in mains + porridges:
            price = price_ceiling(main)
            if budget is not None and price > budget:
                continue
            singles.append((main, None, None, price))
            companions = extras + porridges if main in mains else extras
            for side in companions:
                total = price + price_ceiling(side)
                if budget is None or total <= budget:
                    choices.append((main, side, None, total))
            if order and "高蛋白" in order.get("prefer_styles", []):
                for side, extra in itertools.combinations(extras, 2):
                    if side["name"] == extra["name"]:
                        continue
                    total = price + price_ceiling(side) + price_ceiling(extra)
                    if budget is None or total <= budget:
                        choices.append((main, side, extra, total))
    return choices or singles


def iter_combos(dishes: list, budget: float | None, allergens, avoids, disliked, excluded):
    groups = {"主食": [], "蛋白质": [], "蔬菜": []}
    for dish in dishes:
        if dish["plate_role"] in groups and not dish_blocked(dish, allergens, avoids, disliked, excluded):
            groups[dish["plate_role"]].append(dish)
    if not all(groups.values()):
        return []
    found = []
    for staple, protein, vegetable in itertools.product(groups["主食"], groups["蛋白质"], groups["蔬菜"]):
        total = price_ceiling(staple) + price_ceiling(protein) + price_ceiling(vegetable)
        if budget is not None and total > budget:
            continue
        found.append((staple, protein, vegetable, total))
    return found


def can_plate(conn, canteen: str, meal: str) -> bool:
    if meal == "breakfast":
        return bool(breakfast_choices(conn, canteen))
    floors = floors_for_meal(conn, canteen, meal) or []
    for floor in floors:
        dishes = conn.execute("SELECT * FROM dishes WHERE canteen=? AND floor=?", (canteen, floor)).fetchall()
        if iter_combos(dishes, None, [], [], set(), set()):
            return True
    return False


def choose_floor(conn, canteen: str, meal: str, budget, allergens, avoids, disliked, excluded) -> str | None:
    floors = floors_for_meal(conn, canteen, meal) or []
    scored = []
    for floor in floors:
        dishes = conn.execute("SELECT * FROM dishes WHERE canteen=? AND floor=?", (canteen, floor)).fetchall()
        combos = iter_combos(dishes, budget, allergens, avoids, disliked, excluded)
        if not combos:
            continue
        confirmed = sum(1 for dish in dishes if dish["supply_status"] == "confirmed_demo")
        scored.append((confirmed >= 3, floor))
    if not scored:
        return None
    scored.sort(key=lambda item: (not item[0], item[1]))
    return scored[0][1]


def alternate_canteen(conn, current: str, meal: str) -> str | None:
    area = conn.execute("SELECT area FROM canteen_info WHERE name=?", (current,)).fetchone()
    area_name = area["area"] if area else ""
    names = [row["name"] for row in conn.execute("SELECT name FROM canteen_info WHERE name<>? ORDER BY name", (current,))]
    if area_name:
        same = []
        for name in names:
            info = conn.execute("SELECT area FROM canteen_info WHERE name=?", (name,)).fetchone()
            if info and info["area"] == area_name:
                same.append(name)
        plateable = [name for name in same if can_plate(conn, name, meal)]
        if current == "紫荆园" and "桃李园" in plateable:
            return "桃李园"
        if plateable:
            return plateable[0]
    for name in names:
        if can_plate(conn, name, meal):
            return name
    return None


def budget_for(profile, meal: str) -> float | None:
    if not profile:
        return None
    value = profile[f"budget_{meal}"] if meal in {"breakfast", "lunch", "dinner"} else None
    if value is None or value == "":
        return None
    return float(value)


def logged_items(conn, user_id: int, day: str, meal: str):
    log = conn.execute(
        "SELECT id FROM meal_logs WHERE user_id=? AND day=? AND meal=?",
        (user_id, day, meal),
    ).fetchone()
    if not log:
        return []
    return conn.execute(
        """
        SELECT meal_items.*, dishes.name, dishes.plate_role, dishes.protein_kind, dishes.canteen, dishes.kcal_min, dishes.kcal_max,
               dishes.protein_g_min,dishes.protein_g_max,dishes.fat_g_min,dishes.fat_g_max,
               dishes.cho_g_min,dishes.cho_g_max,dishes.nutrition_note
        FROM meal_items LEFT JOIN dishes ON dishes.id = meal_items.dish_id
        WHERE meal_items.log_id=? ORDER BY meal_items.id
        """,
        (log["id"],),
    ).fetchall()


def plan_history(conn, user_id: int, day: str, meal: str):
    return conn.execute(
        """SELECT p.staple_id, p.protein_id, p.vegetable_id, s.name AS staple_name, m.name AS main_name
           FROM plans p LEFT JOIN dishes s ON s.id=p.staple_id
           LEFT JOIN dishes m ON m.id=COALESCE(p.protein_id,p.vegetable_id,p.staple_id)
           LEFT JOIN current_plans cp ON cp.plan_id=p.id AND cp.user_id=p.user_id
             AND cp.day=p.day AND cp.meal=p.meal
           WHERE p.user_id=? AND p.day=? AND p.meal=?
           ORDER BY cp.plan_id IS NOT NULL DESC, p.id DESC""",
        (user_id, day, meal),
    ).fetchall()


def main_name(name):
    return re.sub(r"\s*[（(][大小](?:份)?[）)]\s*$", "", name).strip()


def pick_combo(combos, shown: set, regenerate: bool, first_lunch: tuple | None, score):
    by_key = {combo_key(s, p, v): (s, p, v, total) for s, p, v, total in combos}
    if not regenerate and first_lunch and first_lunch in by_key and first_lunch not in shown:
        return by_key[first_lunch]
    if not by_key:
        return None
    scored = [(score(c, key not in shown), c) for key, c in by_key.items()]
    best = max(s for s, _ in scored)
    return random.choice([c for s, c in scored if s == best])


def serialize_dish(dish, allergens: list[str]) -> dict:
    fiber = fiber_range(dish["name"])
    return {
        "id": dish["id"],
        "name": dish["name"],
        "canteen": dish["canteen"],
        "floor": dish["floor"],
        "role": dish["plate_role"],
        "protein_kind": dish["protein_kind"],
        "supply_status": dish["supply_status"],
        "supply_label": supply_label(dish["supply_status"]),
        "price_min": dish["price_min"],
        "price_max": dish["price_max"],
        "kcal_min": dish["kcal_min"],
        "kcal_max": dish["kcal_max"],
        "protein_g_min": dish["protein_g_min"],
        "protein_g_max": dish["protein_g_max"],
        "fat_g_min": dish["fat_g_min"],
        "fat_g_max": dish["fat_g_max"],
        "cho_g_min": dish["cho_g_min"],
        "cho_g_max": dish["cho_g_max"],
        "fiber_g_min": fiber[0] if fiber is not None else None,
        "fiber_g_max": fiber[1] if fiber is not None else None,
        "nutrition_source": dish["nutrition_source"],
        "nutrition_note": dish["nutrition_note"],
        "warning": allergen_warning(dish, allergens),
    }


def meal_canteen(profile, meal: str) -> str:
    if profile:
        if meal in ("breakfast", "lunch", "dinner") and profile[f"canteen_{meal}"]:
            return profile[f"canteen_{meal}"]
        if profile["preferred_canteen"]:
            return profile["preferred_canteen"]
    return "紫荆园"


def requested_combos(conn, canteen, meal, budget, allergens, avoids, disliked, excluded, order):
    filters = (allergens, avoids, disliked, excluded)
    places = order.get("canteens") or []
    if not places:
        if order.get("any_canteen") or order.get("preferred_canteen"):
            places = [row["name"] for row in conn.execute("SELECT name FROM canteen_info ORDER BY name")]
        else:
            places = [order.get("canteen") or canteen]
    combos, partials = [], []
    for place in places:
        if meal == "breakfast" and not order.get("single"):
            combos.extend(breakfast_choices(conn, place, budget, *filters, order=order))
            continue
        for floor in floors_for_meal(conn, place, meal):
            if order.get("floors") and floor not in order["floors"]:
                continue
            rows = conn.execute("SELECT * FROM dishes WHERE canteen=? AND floor=?", (place, floor))
            eligible = [dish for dish in rows if dish_preferences(dish, order) and not dish_blocked(dish, *filters)]
            if order.get("single"):
                forms = order.get("forms", [])
                if forms:
                    eligible = [dish for dish in eligible if any(matches_form(dish, form) for form in forms)]
                combos.extend((dish, None, None, price_ceiling(dish)) for dish in eligible
                              if (forms or dish["plate_role"] == "套餐"
                                  or ("西餐" in order.get("cuisines", []) and any(matches_form(dish, form) for form in ("汉堡", "披萨", "三明治", "牛排")))
                                  or any(food_matches(dish, food) for food in order.get("prefer_foods", []) + order.get("require_foods", [])))
                              and (budget is None or price_ceiling(dish) <= budget))
                continue
            complete = iter_combos(eligible, budget, [], [], set(), set())
            combos.extend(complete)
            if not complete and order.get("budget") is not None:
                staples = [dish for dish in eligible if dish["plate_role"] == "主食"]
                vegetables = [dish for dish in eligible if dish["plate_role"] == "蔬菜"]
                for staple, vegetable in itertools.product(staples, vegetables):
                    price = price_ceiling(staple) + price_ceiling(vegetable)
                    if price <= budget:
                        partials.append((staple, None, vegetable, price))
    return combos or partials


def generate_plan(conn, user_id: int, day: str, meal: str, regenerate: bool, with_reason: bool = True, favorites_only: bool = False, order=None) -> dict:
    profile = conn.execute("SELECT * FROM profiles WHERE user_id=?", (user_id,)).fetchone()
    allergens = split_keywords(profile["allergens_text"] if profile else "")
    avoids = split_keywords(profile["avoid_text"] if profile else "")
    disliked = {row["id"] for row in conn.execute(
        """SELECT d.id FROM dishes d WHERE d.name IN (
             SELECT original.name FROM dislikes x JOIN dishes original ON original.id=x.dish_id WHERE x.user_id=?
           )""", (user_id,)
    )}
    excluded = {
        row["dish_id"]
        for row in conn.execute(
            "SELECT dish_id FROM exclusions WHERE user_id=? AND day=? AND meal=?",
            (user_id, day, meal),
        )
    }
    canteen = meal_canteen(profile, meal)
    budget = budget_for(profile, meal)
    order = normalize_order(order) if order else {}
    canteen = order.get("canteen") or canteen
    if order.get("budget") is not None:
        budget = order["budget"] if budget is None else min(budget, order["budget"])
    avoids += order.get("avoid", [])
    dishes = []
    floor = None
    favorites = {row["dish_id"] for row in conn.execute("SELECT dish_id FROM favorites WHERE user_id=?", (user_id,))} if favorites_only else set()
    if order:
        combos = requested_combos(conn, canteen, meal, budget, allergens, avoids, disliked, excluded, order)
    elif meal == "breakfast":
        combos = breakfast_choices(conn, canteen, budget, allergens, avoids, disliked, excluded)
    else:
        floors = floors_for_meal(conn, canteen, meal) if favorites_only or order else [
            choose_floor(conn, canteen, meal, budget, allergens, avoids, disliked, excluded)
        ]
        combos = []
        for floor in floors:
            if floor:
                dishes = conn.execute("SELECT * FROM dishes WHERE canteen=? AND floor=?", (canteen, floor)).fetchall()
                combos.extend(iter_combos(dishes, budget, allergens, avoids, disliked, excluded))
    if favorites_only:
        combos = [combo for combo in combos if any(dish and dish["id"] in favorites for dish in combo[:3])]
        if not combos:
            return {"ok": False, "meal": meal, "canteen": canteen, "items": [],
                    "message": "这家食堂暂无符合本餐预算和偏好的收藏搭配。可以在记餐时或在「我的食堂记录」里给喜欢的菜点心。"}
    cuisines = order.get("cuisines") or ([order["cuisine"]] if order.get("cuisine") else [])
    required = order.get("require_foods", [])

    def matches_request(combo):
        if cuisines:
            main = combo[1] or (combo[0] if order.get("single") else None)
            if main is None or not matched_cuisine(main, order)[0]:
                return False
        return all(any(food_matches(dish, food) for dish in combo[:3] if dish) for food in required)

    combos = [combo for combo in combos if matches_request(combo)]
    searched_campus = False
    if not combos and (cuisines or required or order.get("forms")) and not any(
        order.get(key) for key in ("canteen", "canteens", "floors", "any_canteen", "preferred_canteen")
    ):
        searched_campus = True
        campus_order = {**order, "any_canteen": True}
        combos = [combo for combo in requested_combos(conn, canteen, meal, budget, allergens, avoids,
                                                     disliked, excluded, campus_order) if matches_request(combo)]
    prior_plans = plan_history(conn, user_id, day, meal)
    shown = {(row["staple_id"], row["protein_id"], row["vegetable_id"]) for row in prior_plans}
    name_col = "staple_name" if meal == "breakfast" else "main_name"
    past_mains = Counter(main_name(row[name_col]) for row in prior_plans if row[name_col])
    recent_main = next((main_name(row[name_col]) for row in prior_plans if row[name_col]), "")

    def combo_main(combo):
        staple, protein, veg, _ = combo
        dish = staple if meal == "breakfast" else (protein or veg or staple)
        return main_name(dish["name"])
    confirmed = [
        dish
        for dish in dishes
        if dish["supply_status"] == "confirmed_demo" and not dish_blocked(dish, allergens, avoids, disliked, excluded)
    ]
    first = None
    roles = {dish["plate_role"]: dish for dish in confirmed}
    if {"主食", "蛋白质", "蔬菜"} <= set(roles):
        first = (roles["主食"]["id"], roles["蛋白质"]["id"], roles["蔬菜"]["id"])
    dinner_mode = None
    earlier_meals = {"lunch": ("breakfast",), "dinner": ("breakfast", "lunch")}.get(meal, ())
    if earlier_meals:
        dinner_mode = {
            item["protein_kind"]
            for earlier in earlier_meals
            for item in logged_items(conn, user_id, day, earlier)
            if item["portion"] > 0 and item["protein_kind"]
        }
    chosen = None
    exhausted = False
    history = [r for r in rows_between(conn, user_id, day, day) if r["meal"] in earlier_meals]
    portions = {}
    snack_carbs = 0
    for row in history:
        values, _, role = describe(row)
        portions[role] = portions.get(role, 0) + recorded_food(row)[1]
        if values and row["is_extra"]:
            snack_carbs += values[6] * row["portion"]
    goal = profile["goal"] if profile else ""
    training = bool(profile and str(datetime.fromisoformat(day).weekday()) in (profile["training_days"] or "").split(","))
    previous_veg = {r["name"] for r in history if r["plate_role"] == "蔬菜"}
    snacks = sum(1 for r in history if r["is_extra"])
    def score(combo, unseen):
        staple, protein, veg, _ = combo
        names = "".join(d["name"] for d in combo[:3] if d)
        rank = 0
        total_protein = sum((d["protein_g_min"] or 0) for d in combo[:3] if d)
        if dinner_mode and protein and protein["protein_kind"] and protein["protein_kind"] not in dinner_mode:
            rank += 10
        if training or goal == "增肌":
            rank += total_protein
        if order.get("light") or goal == "减脂" or snacks:
            rank += 4 * any(w in names for w in ("清蒸", "白灼", "水煮", "清炒"))
            rank -= 4 * any(w in names for w in ("炸", "干锅", "红烧"))
        if history and veg and veg["name"] not in previous_veg:
            rank += 2
        if history and veg and portions.get("蔬菜", 0) < 1:
            rank += 3 * any(w in veg["name"] for w in ("青菜","西兰花","白菜","油菜","菠菜","生菜","菜心"))
        if history and (portions.get("主食", 0) >= 1 or snack_carbs >= 20):
            rank += 2 * (staple["name"] in ("米饭", "杂粮饭", "玉米", "馒头"))
        if cuisines and staple["name"] in ("米饭", "杂粮饭"):
            rank += 3
        if order or regenerate:
            name = combo_main(combo)
            preferred_foods = sum(any(food_matches(d, food) for d in combo[:3] if d)
                                  for food in order.get("prefer_foods", []))
            style = set(order.get("prefer_styles", []))
            taste = 0
            if order.get("light") or style & {"清淡", "低脂"}:
                taste -= sum(word in names for word in SPICY + FRIED)
                taste += any(word in names for word in ("清蒸", "白灼", "清炒", "蒸蛋"))
            if "香辣" in style and not order.get("no_spicy"):
                taste += any(word in names for word in SPICY)
            if "多蔬菜" in style:
                rank += 3 * sum(any(word in d["name"] for word in ("青菜", "菠菜", "油菜", "白菜", "西兰花", "菜心"))
                                for d in combo[:3] if d)
            if "高蛋白" in style:
                rank += sum((d["protein_g_min"] or 0) for d in combo[:3] if d)
            if "低脂" in style:
                rank -= sum((d["fat_g_min"] or 0) for d in combo[:3] if d)
            if "低热量" in style:
                rank -= sum((d["kcal_max"] or 0) for d in combo[:3] if d) / 25
            if "管饱" in style:
                rank += 3 * any(food_matches(staple, food) for food in ("米饭", "面条"))
            if "实惠" in style and combo[3] != float("inf"):
                rank -= combo[3]
            location = int(staple["canteen"] == order.get("preferred_canteen")) + int(staple["floor"] in order.get("preferred_floors", []))
            explicit_cuisine = matched_cuisine(protein or staple, order)[1].startswith("菜名")
            protein_priority = total_protein if "高蛋白" in style else 0
            return (preferred_foods, protein_priority, name != recent_main, -past_mains[name], taste, location, explicit_cuisine, unseen, rank)
        return (unseen, rank)
    if combos:
        use_first = first if meal == "lunch" and not (regenerate or history or training or goal or order) else None
        chosen = pick_combo(combos, shown, regenerate, use_first, score)
        exhausted = bool(chosen and combo_key(*chosen[:3]) in shown)
    if not chosen:
        alt = None if order else alternate_canteen(conn, canteen, meal)
        conditions = "、".join([*cuisines, *required, *order.get("floors", []), *order.get("forms", [])])
        return {
            "ok": False,
            "canteen": canteen,
            "floor": floor,
            "meal": meal,
            "message": (f"按当前预算和地点，没找到符合{conditions or '忌口与份数'}的菜单搭配。可以另选食堂、楼层或调整预算。"
                        if order else "当前食堂的菜单中没有符合预算和偏好的早餐，请查看窗口供应。"
                        if meal == "breakfast" else "按当前预算和饮食偏好，这家食堂本餐开放的楼层里暂未找到同层的主食、蛋白质和蔬菜搭配。"),
            "alternate_canteen": alt,
            "items": [],
        }
    staple, protein, vegetable, _total = chosen
    canteen = staple["canteen"]
    items = [dish for dish in (staple, protein, vegetable) if dish is not None]
    notes = ["这份搭配之前出现过。"] if exhausted else []
    if order:
        terms = [canteen, staple["floor"], f"预算上限 {budget:g} 元" if budget is not None else ""]
        terms.extend(cuisines)
        terms.extend(order.get("forms", []))
        terms.extend("必选" + word for word in required)
        terms.extend("避开" + word for word in order.get("avoid", []))
        terms.extend(label for key, label in (("no_spicy", "不辣"), ("no_fried", "避开油炸"), ("light", "清淡优先"),
                                               ("single", "单品")) if order.get(key))
        terms.extend(style for style in order.get("prefer_styles", []) if style != "清淡" or not order.get("light"))
        if order.get("vegetarian"):
            terms.append("全素候选" if order["vegetarian"] == "vegan" else "素食候选")
        notes.append("本次条件：" + "、".join(filter(None, terms)) + "。")
        if searched_campus:
            notes.append("档案食堂内没有合适搭配，本次匹配了其他校内食堂。")
        if cuisines:
            cuisine, basis = matched_cuisine(protein or staple, order)
            notes.append(f"主菜依据{basis}匹配{cuisine}。")
        liked = order.get("prefer_foods", [])
        matched = [food for food in liked if any(food_matches(dish, food) for dish in items)]
        missing = [food for food in liked if food not in matched]
        if matched:
            notes.append("搭配包含：" + "、".join(matched) + "。")
        if missing:
            notes.append("这份搭配未满足偏好：" + "、".join(missing) + "。")
        if order.get("preferred_canteen") and canteen != order["preferred_canteen"]:
            notes.append(f"这份搭配位于{canteen}，和偏好的{order['preferred_canteen']}不同。")
        if order.get("preferred_floors") and staple["floor"] not in order["preferred_floors"]:
            notes.append(f"这份搭配位于{staple['floor']}，楼层偏好未满足。")
        if order.get("unverified"):
            notes.append("菜谱无法核实：" + "、".join(order["unverified"]) + "。")
        if any(order.get(key) for key in ("vegetarian", "no_spicy", "no_fried", "avoid")):
            notes.append("请在窗口确认实际配料、底汤和做法。")
        if order.get("parser_note"):
            notes.append(order["parser_note"])
        if past_mains and len({combo_main(combo) for combo in combos}) == 1:
            notes.append("当前条件下只有一道符合条件的主菜，换一份会调整搭配。")
        if meal != "breakfast" and not protein and vegetable:
            notes.append("当前条件下无法配齐三类；这份预算内备选只有主食和蔬菜。")
    if protein and (training or goal == "增肌"):
        notes.append(("今天有训练，" if training else "按增肌目标，") + "同等条件下优先选蛋白质估算较高的搭配。")
    if history:
        notes.append(f"此前已记主食类 {portions.get('主食',0):g} 份、蔬菜类 {portions.get('蔬菜',0):g} 份。")
        if vegetable and portions.get("蔬菜",0) < 1:
            notes.append(f"本餐可先留一格给{vegetable['name']}。")
        if snacks:
            notes.append(f"已考虑 {snacks} 项文字补记，本餐优先清淡做法。")
    if dinner_mode and protein:
        previous = conn.execute(
            "SELECT d.name FROM current_plans cp JOIN plans p ON p.id=cp.plan_id "
            "JOIN dishes d ON d.id=p.protein_id WHERE cp.user_id=? AND cp.day=? AND cp.meal=?",
            (user_id, day, meal),
        ).fetchone()
        if previous and previous["name"] != protein["name"]:
            notes.append(f"原安排为{previous['name']}，现调整为{protein['name']}。")
        kinds = "、".join(sorted(dinner_mode))
        rationale = "优先换一种蛋白质来源" if protein["protein_kind"] and protein["protein_kind"] not in dinner_mode else "按预算和偏好保留可选搭配"
        notes.append(f"依据今天已记录的餐食，已有{kinds}类食物，本餐{rationale}。")
    note = "".join(notes)
    floor = staple["floor"]
    forbidden = [row["name"] for row in dishes if row["name"] not in {item["name"] for item in items}]
    facts = {
        "goal": profile["goal"] if profile else "",
        "meal": meal,
        "items": [
            {
                "name": item["name"],
                "role": item["plate_role"],
                "supply": supply_label(item["supply_status"]),
                "kcal": [item["kcal_min"], item["kcal_max"]],
                "reference_price": item["price_max"],
                "protein_g": [item["protein_g_min"], item["protein_g_max"]],
                "fat_g": [item["fat_g_min"], item["fat_g_max"]],
                "carbs_g": [item["cho_g_min"], item["cho_g_max"]],
            }
            for item in items
        ],
        "forbidden_names": forbidden[:80],
    }
    reason = ""
    if with_reason:
        reason = explain_plate(facts) or template_reason(facts["items"], facts["goal"])
    cursor = conn.execute(
        "INSERT INTO plans(user_id, day, meal, canteen, floor, staple_id, protein_id, vegetable_id, note, reason, created_at, order_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            user_id,
            day,
            meal,
            canteen,
            floor,
            staple["id"],
            protein["id"] if protein else None,
            vegetable["id"] if vegetable else None,
            note,
            reason,
            now_iso(),
            json.dumps(order, ensure_ascii=False) if order else None,
        ),
    )
    plan_id = cursor.lastrowid
    conn.execute(
        "INSERT INTO current_plans(user_id, day, meal, plan_id) VALUES (?, ?, ?, ?) ON CONFLICT(user_id, day, meal) DO UPDATE SET plan_id=excluded.plan_id",
        (user_id, day, meal, plan_id),
    )
    alt = None if order else alternate_canteen(conn, canteen, meal)
    return {
        "ok": True,
        "id": plan_id,
        "meal": meal,
        "canteen": canteen,
        "floor": floor,
        "reason": reason,
        "note": note,
        "alternate_canteen": alt,
        "has_order": bool(order),
        "items": [serialize_dish(item, allergens) for item in items],
        "exhausted": exhausted,
        "reason_pending": not reason,
    }


def fill_reason(conn, user_id: int, plan_id: int) -> str:
    plan = conn.execute("SELECT * FROM plans WHERE id=? AND user_id=?", (plan_id, user_id)).fetchone()
    if not plan:
        return ""
    profile = conn.execute("SELECT * FROM profiles WHERE user_id=?", (user_id,)).fetchone()
    items = []
    for key in ("staple_id", "protein_id", "vegetable_id"):
        if plan[key]:
            dish = conn.execute("SELECT * FROM dishes WHERE id=?", (plan[key],)).fetchone()
            if dish:
                items.append(dish)
    others = conn.execute(
        "SELECT name FROM dishes WHERE canteen=? AND floor=? LIMIT 80",
        (plan["canteen"], plan["floor"]),
    ).fetchall()
    allowed = {item["name"] for item in items}
    facts = {
        "goal": profile["goal"] if profile else "",
        "meal": plan["meal"],
        "items": [
            {
                "name": item["name"],
                "role": item["plate_role"],
                "supply": supply_label(item["supply_status"]),
                "kcal": [item["kcal_min"], item["kcal_max"]],
                "reference_price": item["price_max"],
                "protein_g": [item["protein_g_min"], item["protein_g_max"]],
                "fat_g": [item["fat_g_min"], item["fat_g_max"]],
                "carbs_g": [item["cho_g_min"], item["cho_g_max"]],
            }
            for item in items
        ],
        "forbidden_names": [row["name"] for row in others if row["name"] not in allowed],
    }
    reason = explain_plate(facts) or template_reason(facts["items"], facts["goal"])
    conn.execute("UPDATE plans SET reason=? WHERE id=?", (reason, plan_id))
    return reason
