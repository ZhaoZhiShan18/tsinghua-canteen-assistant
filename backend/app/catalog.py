from __future__ import annotations

import csv
import uuid
from pathlib import Path

from .config import MENU_CSV
from .db import session

# 地图核对过的营业时间。没有写入的食堂视为时段未知，不因此从浏览里拿掉。
HOURS = [
    ("紫荆园", "1F", "breakfast", "06:30", "09:00"),
    ("紫荆园", "1F", "lunch", "11:00", "13:00"),
    ("紫荆园", "2F", "lunch", "11:00", "13:00"),
    ("紫荆园", "3F", "lunch", "11:00", "13:00"),
    ("紫荆园", "4F", "lunch", "11:00", "13:00"),
    ("紫荆园", "1F", "dinner", "17:00", "19:00"),
    ("紫荆园", "2F", "dinner", "17:00", "19:00"),
    ("紫荆园", "3F", "dinner", "17:00", "19:00"),
    ("紫荆园", "4F", "dinner", "17:00", "19:00"),
    ("紫荆园", "B1F", "lunch", "11:00", "14:00"),
    ("紫荆园", "B1F", "dinner", "17:00", "21:00"),
    ("桃李园", "1F", "breakfast", "06:30", "09:00"),
    ("桃李园", "1F", "lunch", "11:00", "13:00"),
    ("桃李园", "2F", "lunch", "11:00", "13:00"),
    ("桃李园", "3F", "lunch", "11:00", "14:00"),
    ("桃李园", "B1F", "lunch", "11:00", "14:00"),
    ("桃李园", "1F", "dinner", "17:00", "23:00"),
    ("桃李园", "2F", "dinner", "17:00", "19:00"),
    ("桃李园", "3F", "dinner", "17:00", "21:00"),
    ("桃李园", "B1F", "dinner", "17:00", "21:00"),
]

AREAS = {
    "紫荆园": "紫荆公寓",
    "桃李园": "紫荆公寓",
    "芝兰园": "紫荆公寓",
    "玉树园": "紫荆公寓",
    "寓园": "紫荆公寓",
}

BLURBS = {
    "紫荆园": "位于紫荆学生公寓区内。二层、三层是学生基本大伙，四层是川湘和点心。",
    "桃李园": "位于紫荆公寓区内。二层是自选餐厅，三层是简约餐厅。",
    "芝兰园": "位于紫荆公寓东北侧，一层精品菜，二层点餐和清青小火锅。",
}

RICE_FLOORS = {
    ("紫荆园", "2F"),
    ("紫荆园", "3F"),
    ("紫荆园", "4F"),
    ("桃李园", "2F"),
    ("桃李园", "3F"),
    ("清芬园", "1F"),
    ("清芬园", "2F"),
    ("观畴园", "2F"),
    ("听涛园", "1F"),
    ("丁香园", "1F"),
    ("玉树园", "1F"),
    ("玉树园", "2F"),
    ("寓园", "2F"),
    ("家园餐厅", "1F"),
    ("澜园", "2F"),
    ("澜园", "3F"),
    ("荷园", "1F"),
    ("荷园", "2F"),
    ("甲所餐厅", "1F"),
    ("熙春园餐厅", "1F"),
}

SPECIALTY_CANTEENS = {"甲所餐厅", "熙春园餐厅", "家园餐厅", "芝兰园"}

DEMO_FORCE = {
    ("紫荆园", "2F", "米饭"): ("主食", ""),
    ("紫荆园", "2F", "宫保鸡丁"): ("蛋白质", "鸡"),
    ("紫荆园", "2F", "蒜蓉西兰花"): ("蔬菜", ""),
    ("紫荆园", "2F", "洋葱鸡蛋"): ("蛋白质", "蛋"),
    ("紫荆园", "2F", "三鲜白玉豆腐"): ("蛋白质", "豆制品"),
}

CONFIRMED_DEMO = {("紫荆园", "2F", "米饭"), ("紫荆园", "2F", "宫保鸡丁"), ("紫荆园", "2F", "蒜蓉西兰花")}


def rice_id(canteen: str, floor: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"assumed-rice:{canteen}:{floor}"))


def ensure_breakfast_soymilk() -> None:
    """Supplement common breakfast items without claiming verified supply."""
    with session() as conn:
        for place in conn.execute("SELECT name FROM canteen_info").fetchall():
            canteen = place["name"]
            floors = conn.execute("SELECT floor FROM hours WHERE canteen=? AND meal='breakfast'", (canteen,)).fetchall()
            if not floors:
                floors = conn.execute("SELECT DISTINCT floor FROM dishes WHERE canteen=? ORDER BY floor LIMIT 1", (canteen,)).fetchall()
            for row in floors:
                floor = row["floor"]
                if conn.execute("SELECT 1 FROM dishes WHERE canteen=? AND floor=? AND name='豆浆'", (canteen, floor)).fetchone():
                    continue
                ident = str(uuid.uuid5(uuid.NAMESPACE_URL, f"assumed-soymilk:{canteen}:{floor}"))
                conn.execute("""INSERT OR IGNORE INTO dishes
                    (id,canteen,floor,name,category,supply_status,source,plate_role,protein_kind,
                     price_min,price_max,price_source)
                    VALUES (?,?,?,'豆浆','早餐饮品','assumed_breakfast','assumed_breakfast','饮品','豆制品',3,3,'reference_price')""",
                    (ident,canteen,floor))


def apply_price(canteen: str, category: str, source: str, plate_role: str | None, name: str = "") -> tuple[float, float, str]:
    """Demo reference prices per serving, not verified canteen selling prices."""
    if source == "assumed_rice" or name in ("米饭", "白米饭", "杂粮饭", "白饭"):
        price = 2
    elif name in ("茶叶蛋", "卤鸡蛋", "热卤鸡蛋", "煮鸡蛋", "水煮蛋", "白煮蛋", "荷包蛋"):
        price = 2
    elif "三明治" in name:
        price = 10
    elif "牛排" in name:
        price = 25
    elif "披萨" in name:
        price = 18
    elif any(word in name for word in ("油泼面", "拉面", "拌面", "汤面", "炒面", "刀削面", "担担面", "炸酱面", "米线", "河粉", "米粉", "拉条子")):
        price = 16 if any(word in name for word in ("牛肉", "牛腩", "羊肉", "排骨", "海鲜")) else 10
    elif any(word in name for word in ("盖饭", "盖浇饭", "拌饭", "炒饭", "煲仔饭")):
        price = 15 if any(word in name for word in ("牛肉", "牛腩", "排骨", "海鲜")) else 12
    elif plate_role == "饮品":
        price = 3
    elif plate_role == "主食":
        price = 3
    elif canteen in SPECIALTY_CANTEENS or "清青休闲" in (category or ""):
        price = 28
    elif plate_role == "蔬菜":
        price = 4
    elif plate_role == "套餐":
        price = 15
    elif any(word in name for word in ("牛肉", "羊肉", "牛腩", "虾", "排骨")):
        price = 12
    else:
        price = 8
    return price, price, "reference_price"


def import_catalog() -> int:
    if not MENU_CSV.exists():
        raise FileNotFoundError(MENU_CSV)
    with MENU_CSV.open(newline="", encoding="utf-8-sig") as handle:
        rows = list(csv.DictReader(handle))
    with session() as conn:
        existing = conn.execute("SELECT COUNT(*) AS n FROM dishes").fetchone()["n"]
        if existing:
            return existing
        for canteen, area in AREAS.items():
            conn.execute(
                "INSERT OR REPLACE INTO canteen_info(name, area, blurb) VALUES (?, ?, ?)",
                (canteen, area, BLURBS.get(canteen, "")),
            )
        for name in {row["食堂"] for row in rows}:
            conn.execute(
                "INSERT OR IGNORE INTO canteen_info(name, area, blurb) VALUES (?, '', '')",
                (name,),
            )
        for item in HOURS:
            conn.execute(
                "INSERT OR REPLACE INTO hours(canteen, floor, meal, start_hm, end_hm) VALUES (?, ?, ?, ?, ?)",
                item,
            )
        for row in rows:
            supply = "confirmed_demo" if (row["食堂"], row["楼层"], row["菜名"]) in CONFIRMED_DEMO else "unconfirmed"
            role, kind = DEMO_FORCE.get((row["食堂"], row["楼层"], row["菜名"]), (None, None))
            price_min, price_max, price_source = apply_price(row["食堂"], row["分类"], "menu", role, row["菜名"])
            conn.execute(
                """
                INSERT INTO dishes(
                  id, canteen, floor, name, category, collected_on, supply_status, source,
                  plate_role, protein_kind, price_min, price_max, price_source
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'menu', ?, ?, ?, ?, ?)
                """,
                (
                    row["菜品UUID"],
                    row["食堂"],
                    row["楼层"],
                    row["菜名"],
                    row["分类"],
                    row["采集日期"],
                    supply,
                    role,
                    kind,
                    price_min,
                    price_max,
                    price_source,
                ),
            )
        for canteen, floor in sorted(RICE_FLOORS):
            supply = "confirmed_demo" if (canteen, floor, "米饭") in CONFIRMED_DEMO else "assumed_rice"
            price_min, price_max, price_source = apply_price(canteen, "", "assumed_rice", "主食")
            conn.execute(
                """
                INSERT INTO dishes(
                  id, canteen, floor, name, category, collected_on, supply_status, source,
                  plate_role, protein_kind, price_min, price_max, price_source, nutrition_note
                ) VALUES (?, ?, ?, '米饭', '窗口常备', '2026-12-05', ?, 'assumed_rice',
                  '主食', '', ?, ?, ?, '菜单未单列，按窗口常备补充')
                """,
                (rice_id(canteen, floor), canteen, floor, supply, price_min, price_max, price_source),
            )
        return conn.execute("SELECT COUNT(*) AS n FROM dishes").fetchone()["n"]


def reprice_all() -> None:
    with session() as conn:
        rows = conn.execute("SELECT id, name, canteen, category, source, plate_role FROM dishes WHERE price_source IN ('estimated_band', 'reference_price') OR price_source IS NULL").fetchall()
        for row in rows:
            price_min, price_max, price_source = apply_price(row["canteen"], row["category"], row["source"], row["plate_role"], row["name"])
            conn.execute(
                "UPDATE dishes SET price_min=?, price_max=?, price_source=? WHERE id=?",
                (price_min, price_max, price_source, row["id"]),
            )


def force_demo_roles() -> None:
    with session() as conn:
        for (canteen, floor, name), (role, kind) in DEMO_FORCE.items():
            conn.execute(
                "UPDATE dishes SET plate_role=?, protein_kind=? WHERE canteen=? AND floor=? AND name=?",
                (role, kind, canteen, floor, name),
            )
        reprice_all_in(conn)


def reprice_all_in(conn) -> None:
    rows = conn.execute("SELECT id, name, canteen, category, source, plate_role FROM dishes WHERE price_source IN ('estimated_band', 'reference_price') OR price_source IS NULL").fetchall()
    for row in rows:
        price_min, price_max, price_source = apply_price(row["canteen"], row["category"], row["source"], row["plate_role"], row["name"])
        conn.execute(
            "UPDATE dishes SET price_min=?, price_max=?, price_source=? WHERE id=?",
            (price_min, price_max, price_source, row["id"]),
        )
