from __future__ import annotations

# 每 100 克。来源标记为 compiled：整理自《中国食物成分表》第 6 版常见食材的能量和一般营养成分。
INGREDIENTS = {
    "米饭": (116, 2.6, 0.3, 25.9),
    "鸡": (145, 20.3, 6.7, 0.9),
    "花生": (574, 21.9, 48.0, 21.7),
    "植物油": (899, 0.0, 99.9, 0.0),
    "西兰花": (33, 4.1, 0.6, 4.3),
    "蛋": (144, 13.3, 8.8, 2.8),
    "洋葱": (40, 1.1, 0.2, 9.0),
    "北豆腐": (98, 12.2, 4.8, 1.5),
    "豆浆": (31, 3.0, 1.6, 1.2),
    "虾仁": (85, 18.0, 1.0, 1.0),
    "韭菜": (25, 2.4, 0.4, 4.5),
}

# 菜名 -> [(食材, 克数, 是否油)]
RECIPES = {
    "米饭": [("米饭", 200, False)],
    "宫保鸡丁": [("鸡", 100, False), ("花生", 10, False), ("植物油", 10, True)],
    "蒜蓉西兰花": [("西兰花", 150, False), ("植物油", 5, True)],
    "洋葱鸡蛋": [("蛋", 50, False), ("洋葱", 80, False), ("植物油", 8, True)],
    "三鲜白玉豆腐": [("北豆腐", 150, False)],
    "豆浆": [("豆浆", 250, False)],
    "茶叶蛋": [("蛋", 50, False)],
    "水煮蛋": [("蛋", 50, False)],
    "白煮蛋": [("蛋", 50, False)],
    "煮鸡蛋": [("蛋", 50, False)],
    "卤鸡蛋": [("蛋", 50, False)],
    "热卤鸡蛋": [("蛋", 50, False)],
    "韭香鲜虾滑蛋": [("蛋", 100, False), ("虾仁", 80, False), ("韭菜", 30, False), ("植物油", 8, True)],
}

ROUGH = {
    "主食": (200, 260, 4, 6, 1, 3, 42, 52),
    "蛋白质": (220, 280, 16, 22, 12, 18, 6, 10),
    "蔬菜": (60, 100, 2, 4, 4, 7, 5, 9),
    "套餐": (550, 650, 20, 28, 18, 24, 70, 82),
    "饮品": (20, 180, 0, 6, 0, 6, 2, 30),
    "其他": (180, 260, 5, 10, 6, 12, 25, 35),
}

# Dietary fiber (g/100 g), separate from energy/macronutrient estimates.
# USDA FoodData Central SR Legacy: cooked white rice 168878, cooked broccoli 169967,
# raw virginia peanuts 172434 (reference cultivar; actual canteen ingredients may differ).
# Reference ingredients are approximations of the canteen recipe, not lab measurements.
FIBER_PER_100G = {"米饭": 0.4, "西兰花": 3.3, "花生": 8.5, "植物油": 0, "鸡": 0, "蛋": 0, "虾仁": 0}


def fiber_range(name):
    recipe = RECIPES.get(name)
    if not recipe or any(ingredient not in FIBER_PER_100G for ingredient, _, _ in recipe):
        return None
    value = sum(FIBER_PER_100G[ingredient] * grams / 100 for ingredient, grams, _ in recipe)
    return (round(value, 2), round(value, 2))


def _add(base: list[float], ingredient: str, grams: float) -> None:
    kcal, protein, fat, cho = INGREDIENTS[ingredient]
    scale = grams / 100
    base[0] += kcal * scale
    base[1] += protein * scale
    base[2] += fat * scale
    base[3] += cho * scale


def recipe_range(name: str) -> tuple[float, float, float, float, float, float, float, float, str] | None:
    recipe = RECIPES.get(name)
    if not recipe:
        return None
    low = [0.0, 0.0, 0.0, 0.0]
    high = [0.0, 0.0, 0.0, 0.0]
    for ingredient, grams, is_oil in recipe:
        _add(high, ingredient, grams)
        if not is_oil:
            _add(low, ingredient, grams)
        else:
            _add(low, ingredient, grams * 0.7)
    weight = sum(grams for _, grams, _ in recipe)
    note = f"按参考配方约{weight:g}克估算，用油按参考量的70%至100%；非食堂实测，实际份量不同请调整。"
    if name == "豆浆":
        note = "按无糖豆浆约250毫升参考份估算；含糖款请填写标签或使用模型估算。"
    return (low[0], high[0], low[1], high[1], low[2], high[2], low[3], high[3], note)


def rough_range(plate_role: str | None) -> tuple[float, float, float, float, float, float, float, float, str]:
    values = ROUGH.get(plate_role or "", ROUGH["其他"])
    return (*values, "按常见一份的参考份量估算；区间反映默认配方假设，非实测误差范围，实际份量不同请调整。")


def dish_reference(name, role):
    if any(word in name for word in ("油泼面", "拉面", "拌面", "汤面", "炒面", "素面", "刀削面", "担担面", "炸酱面", "米线", "河粉", "米粉", "拉条子")):
        return (450, 550, 12, 18, 12, 18, 65, 80,
                "按一碗面食约350克的默认参考份量估算，非实测；加肉、用油和碗量变化时请调整份量或使用模型估算。")
    return rough_range(role)


def apply_nutrition() -> None:
    from .db import session

    with session() as conn:
        rows = conn.execute("SELECT id, name, plate_role FROM dishes").fetchall()
        for row in rows:
            recipe = recipe_range(row["name"])
            if recipe:
                kcal_min, kcal_max, pmin, pmax, fmin, fmax, cmin, cmax, note = recipe
                source = "compiled"
            else:
                kcal_min, kcal_max, pmin, pmax, fmin, fmax, cmin, cmax, note = dish_reference(row["name"], row["plate_role"])
                source = "rough"
            conn.execute(
                """
                UPDATE dishes SET
                  kcal_min=?, kcal_max=?, protein_g_min=?, protein_g_max=?,
                  fat_g_min=?, fat_g_max=?, cho_g_min=?, cho_g_max=?,
                  nutrition_source=?, nutrition_note=?
                WHERE id=?
                """,
                (kcal_min, kcal_max, pmin, pmax, fmin, fmax, cmin, cmax, source, note, row["id"]),
            )
