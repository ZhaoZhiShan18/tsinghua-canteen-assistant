from __future__ import annotations

import json
import math
from datetime import date, timedelta

import hashlib
import os
import secrets
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, Request, Response, UploadFile
from .vision import recognize, estimate_description, model_json, model_key
from .diet import FIELDS, LABEL, MODEL, describe, week_review, text_fiber
from .order import enhance_order, parse_order, supported_order
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .catalog import force_demo_roles, import_catalog, reprice_all, ensure_breakfast_soymilk
from .config import DEMO_DISPLAY_NAME, DEMO_PASSWORD, ROOT, UPLOADS
from .db import init_db, session
from .nutrition import apply_nutrition
from .recommend import (
    alternate_canteen,
    can_plate,
    fill_reason,
    floors_for_meal,
    generate_plan,
    logged_items,
    meal_canteen,
    now_iso,
    serialize_dish,
    split_keywords,
    supply_label,
    today_str,
)

app = FastAPI(title="清华食堂饮食计划助手")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://127.0.0.1:5173", "http://localhost:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def hash_password(password: str, salt: str) -> str:
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 120_000)
    return digest.hex()


def user_from_request(conn, request: Request):
    token = request.cookies.get("session")
    if not token:
        raise HTTPException(status_code=401, detail="请先登录")
    row = conn.execute("SELECT user_id FROM sessions WHERE token=?", (token,)).fetchone()
    if not row:
        raise HTTPException(status_code=401, detail="请先登录")
    user = conn.execute("SELECT id, display_name FROM users WHERE id=?", (row["user_id"],)).fetchone()
    if not user:
        raise HTTPException(status_code=401, detail="请先登录")
    return user


DRIS_ROWS = [
    # 表9 18-29 男，能量单位 MJ/d，蛋白质 g/d。数值来自官网表图。
    (9, "18-29岁男性", "能量", "EER PAL(I)", "9.00", "MJ/d", "table_09.jpg", ""),
    (9, "18-29岁男性", "能量", "EER PAL(II)", "10.67", "MJ/d", "table_09.jpg", "中等活动"),
    (9, "18-29岁男性", "能量", "EER PAL(III)", "12.55", "MJ/d", "table_09.jpg", ""),
    (9, "18-29岁男性", "蛋白质", "EAR", "60", "g/d", "table_09.jpg", ""),
    (9, "18-29岁男性", "蛋白质", "RNI", "65", "g/d", "table_09.jpg", ""),
    (10, "18-29岁女性", "能量", "EER PAL(I)", "7.11", "MJ/d", "table_10.jpg", ""),
    (10, "18-29岁女性", "能量", "EER PAL(II)", "8.79", "MJ/d", "table_10.jpg", "中等活动"),
    (10, "18-29岁女性", "能量", "EER PAL(III)", "10.25", "MJ/d", "table_10.jpg", ""),
    (10, "18-29岁女性", "蛋白质", "EAR", "50", "g/d", "table_10.jpg", ""),
    (10, "18-29岁女性", "蛋白质", "RNI", "55", "g/d", "table_10.jpg", ""),
    (11, "30-49岁男性", "能量", "EER PAL(I)", "8.58", "MJ/d", "table_11.jpg", ""),
    (11, "30-49岁男性", "能量", "EER PAL(II)", "10.46", "MJ/d", "table_11.jpg", "中等活动"),
    (11, "30-49岁男性", "能量", "EER PAL(III)", "12.34", "MJ/d", "table_11.jpg", ""),
    (11, "30-49岁男性", "蛋白质", "EAR", "60", "g/d", "table_11.jpg", ""),
    (11, "30-49岁男性", "蛋白质", "RNI", "65", "g/d", "table_11.jpg", ""),
    (12, "30-49岁女性", "能量", "EER PAL(I)", "7.11", "MJ/d", "table_12.jpg", ""),
    (12, "30-49岁女性", "能量", "EER PAL(II)", "8.58", "MJ/d", "table_12.jpg", "中等活动"),
    (12, "30-49岁女性", "能量", "EER PAL(III)", "10.04", "MJ/d", "table_12.jpg", ""),
    (12, "30-49岁女性", "蛋白质", "EAR", "50", "g/d", "table_12.jpg", ""),
    (12, "30-49岁女性", "蛋白质", "RNI", "55", "g/d", "table_12.jpg", ""),
]


def ensure_dris(conn) -> None:
    if conn.execute("SELECT COUNT(*) AS n FROM dris").fetchone()["n"]:
        return
    conn.executemany(
        "INSERT INTO dris(table_no, population, nutrient, metric, value, unit, image, note) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        DRIS_ROWS,
    )


def ensure_demo_user(conn) -> None:
    found = conn.execute("SELECT id FROM users WHERE display_name=?", (DEMO_DISPLAY_NAME,)).fetchone()
    if found:
        return
    salt = secrets.token_hex(16)
    cursor = conn.execute(
        "INSERT INTO users(display_name, password_hash, salt) VALUES (?, ?, ?)",
        (DEMO_DISPLAY_NAME, hash_password(DEMO_PASSWORD, salt), salt),
    )
    user_id = cursor.lastrowid
    conn.execute(
        """
        INSERT INTO profiles(
          user_id, goal, sex, age, height_cm, weight_kg, activity, want_numbers,
          budget_lunch, preferred_canteen, avoid_text, allergens_text
        ) VALUES (?, '增肌', '男', 22, 175, 70, '中等', 1, 30, '紫荆园', '', '')
        """,
        (user_id,),
    )


    seed_starter_meals(conn, user_id)


def breakfast_canteens(conn):
    rows = conn.execute("SELECT DISTINCT canteen FROM hours WHERE meal='breakfast' ORDER BY canteen")
    return [row["canteen"] for row in rows if can_plate(conn, row["canteen"], "breakfast")]


@app.on_event("startup")
def startup() -> None:
    init_db()
    import_catalog()
    ensure_breakfast_soymilk()
    reprice_all()
    apply_nutrition()
    with session() as conn:
        ensure_demo_user(conn)
        ensure_dris(conn)
        available = breakfast_canteens(conn)
        if available:
            default = "紫荆园" if "紫荆园" in available else available[0]
            for profile in conn.execute("SELECT * FROM profiles").fetchall():
                if meal_canteen(profile, "breakfast") not in available:
                    uid = profile["user_id"]
                    args = (uid, today_str())
                    conn.execute("UPDATE profiles SET canteen_breakfast=? WHERE user_id=?", (default, uid))
                    conn.execute("DELETE FROM current_plans WHERE user_id=? AND day=? AND meal='breakfast'", args)
                    conn.execute("DELETE FROM plans WHERE user_id=? AND day=? AND meal='breakfast'", args)
                    generate_plan(conn, *args, "breakfast", False, with_reason=False)
        # Earlier breakfast plans always filled the vegetable slot with a lunch-style dish.
        day = today_str()
        legacy = conn.execute("SELECT DISTINCT user_id FROM plans WHERE day=? AND meal='breakfast' AND vegetable_id IS NOT NULL", (day,)).fetchall()
        for user in legacy:
            args = (user["user_id"], day)
            conn.execute("DELETE FROM current_plans WHERE user_id=? AND day=? AND meal='breakfast' AND plan_id IN (SELECT id FROM plans WHERE vegetable_id IS NOT NULL)", args)
            conn.execute("DELETE FROM plans WHERE user_id=? AND day=? AND meal='breakfast' AND vegetable_id IS NOT NULL", args)
            if not conn.execute("SELECT 1 FROM current_plans WHERE user_id=? AND day=? AND meal='breakfast'", args).fetchone():
                generate_plan(conn, *args, "breakfast", False, with_reason=False)



def profile_dict(row) -> dict:
    if not row:
        return {}
    return {key: row[key] for key in row.keys()}


def seed_starter_meals(conn, user_id):
    days = json.loads(Path(__file__).with_name("starter_meals.json").read_text(encoding="utf8"))
    start = date.fromisoformat(today_str()) - timedelta(days=len(days))
    for offset, meals in enumerate(days):
        day = (start + timedelta(days=offset)).isoformat()
        for meal in meals:
            log_id = conn.execute(
                "INSERT INTO meal_logs(user_id,day,meal,memo,outside) VALUES (?,?,?,?,?)",
                (user_id, day, meal["meal"], meal["memo"], meal["outside"]),
            ).lastrowid
            conn.executemany(
                "INSERT INTO meal_items(log_id,dish_id,free_text,portion) VALUES (?,?,?,?)",
                [(log_id, item["dish_id"], item["free_text"], item["portion"]) for item in meal["items"]],
            )


@app.post("/api/register")
def register(payload: dict, response: Response):
    name = (payload.get("display_name") or "").strip()
    password = payload.get("password") or ""
    if len(name) < 1 or len(password) < 4:
        raise HTTPException(status_code=400, detail="请填写显示名，密码至少 4 位")
    with session() as conn:
        if conn.execute("SELECT id FROM users WHERE display_name=?", (name,)).fetchone():
            raise HTTPException(status_code=400, detail="这个显示名已经注册")
        salt = secrets.token_hex(16)
        cursor = conn.execute(
            "INSERT INTO users(display_name, password_hash, salt) VALUES (?, ?, ?)",
            (name, hash_password(password, salt), salt),
        )
        token = secrets.token_urlsafe(24)
        conn.execute(
            "INSERT INTO sessions(token, user_id, created_at) VALUES (?, ?, ?)",
            (token, cursor.lastrowid, now_iso()),
        )
        conn.execute("INSERT INTO profiles(user_id) VALUES (?)", (cursor.lastrowid,))

    response.set_cookie("session", token, httponly=True, samesite="lax")
    return {"ok": True}


@app.post("/api/login")
def login(payload: dict, response: Response):
    name = (payload.get("display_name") or "").strip()
    password = payload.get("password") or ""
    with session() as conn:
        user = conn.execute("SELECT * FROM users WHERE display_name=?", (name,)).fetchone()
        if not user or hash_password(password, user["salt"]) != user["password_hash"]:
            raise HTTPException(status_code=400, detail="显示名或密码不正确")
        token = secrets.token_urlsafe(24)
        conn.execute(
            "INSERT INTO sessions(token, user_id, created_at) VALUES (?, ?, ?)",
            (token, user["id"], now_iso()),
        )
    response.set_cookie("session", token, httponly=True, samesite="lax")
    return {"ok": True}


@app.post("/api/logout")
def logout(request: Request, response: Response):
    token = request.cookies.get("session")
    if token:
        with session() as conn:
            conn.execute("DELETE FROM sessions WHERE token=?", (token,))
    response.delete_cookie("session")
    return {"ok": True}


@app.get("/api/me")
def me(request: Request):
    with session() as conn:
        user = user_from_request(conn, request)
        profile = conn.execute("SELECT * FROM profiles WHERE user_id=?", (user["id"],)).fetchone()
        return {"user": {"id": user["id"], "display_name": user["display_name"]}, "profile": profile_dict(profile)}


@app.put("/api/profile")
def update_profile(payload: dict, request: Request):
    for field, label, low, high in (("age", "年龄", 1, 120), ("height_cm", "身高", 50, 250), ("weight_kg", "体重", 10, 400)):
        value = payload.get(field)
        if value is not None and (type(value) not in (int, float) or not math.isfinite(value) or not low <= value <= high or (field == "age" and value != int(value))):
            raise HTTPException(400, f"{label}请填写{low}至{high}之间的{'整数' if field == 'age' else '数值'}")
    if payload.get("sex") not in (None, "", "男", "女"):
        raise HTTPException(400, "请选择列表中的生理性别，或暂不填写")
    if payload.get("activity") not in (None, "", "轻", "中等", "重"):
        raise HTTPException(400, "请选择列表中的活动量")
    with session() as conn:
        user = user_from_request(conn, request)
        fields = [
            "goal",
            "sex",
            "age",
            "height_cm",
            "weight_kg",
            "activity",
            "want_numbers",
            "training_days",
            "budget_breakfast",
            "budget_lunch",
            "budget_dinner",
            "preferred_canteen",
            "canteen_breakfast",
            "canteen_lunch",
            "canteen_dinner",
            "avoid_text",
            "allergens_text",
        ]
        current = conn.execute("SELECT * FROM profiles WHERE user_id=?", (user["id"],)).fetchone()
        values = []
        for field in fields:
            if field in payload:
                values.append(payload[field])
            else:
                values.append(current[field] if current else None)
        conn.execute(
            f"UPDATE profiles SET {', '.join(f'{field}=?' for field in fields)} WHERE user_id=?",
            (*values, user["id"]),
        )
        row = conn.execute("SELECT * FROM profiles WHERE user_id=?", (user["id"],)).fetchone()
        day = today_str()
        for meal in ("breakfast", "lunch", "dinner"):
            canteen = meal_canteen(row, meal)
            if meal == "breakfast" and canteen not in breakfast_canteens(conn):
                raise HTTPException(status_code=400, detail="请选择供应早餐的餐厅")
            if not conn.execute("SELECT 1 FROM canteen_info WHERE name=?", (canteen,)).fetchone():
                raise HTTPException(status_code=400, detail="请选择列表中的餐厅")
            args = (user["id"], day, meal)
            previous = conn.execute(
                "SELECT DISTINCT canteen FROM plans WHERE user_id=? AND day=? AND meal=?", args
            ).fetchall()
            budget = row[f"budget_{meal}"]
            if budget is not None and (not isinstance(budget, (int, float)) or budget < 0):
                raise HTTPException(status_code=400, detail="每餐预算须为非负数")
            if (previous and all(plan["canteen"] == canteen for plan in previous)
                    and meal_canteen(current, meal) == canteen and current[f"budget_{meal}"] == budget
                    and all(current[key] == row[key] for key in ("avoid_text", "allergens_text", "goal", "training_days"))):
                continue
            conn.execute("DELETE FROM current_plans WHERE user_id=? AND day=? AND meal=?", args)
            conn.execute("DELETE FROM plans WHERE user_id=? AND day=? AND meal=?", args)
            generate_plan(conn, user["id"], day, meal, False, with_reason=False)
        return {"profile": profile_dict(row)}


@app.get("/api/canteens")
def canteens(request: Request):
    with session() as conn:
        user_from_request(conn, request)
        rows = conn.execute(
            """
            SELECT canteen_info.name, canteen_info.area, canteen_info.blurb,
                   COUNT(dishes.id) AS dish_count
            FROM canteen_info
            LEFT JOIN dishes ON dishes.canteen = canteen_info.name
            GROUP BY canteen_info.name
            ORDER BY dish_count DESC
            """
        ).fetchall()
        available = set(breakfast_canteens(conn))
        return {"canteens": [dict(row, breakfast=row["name"] in available) for row in rows]}


@app.get("/api/canteens/{name}")
def canteen_detail(name: str, request: Request, meal: str = "lunch"):
    with session() as conn:
        user_from_request(conn, request)
        info = conn.execute("SELECT * FROM canteen_info WHERE name=?", (name,)).fetchone()
        if not info:
            raise HTTPException(status_code=404, detail="没有这个食堂")
        floors = [
            row["floor"]
            for row in conn.execute(
                "SELECT DISTINCT floor FROM dishes WHERE canteen=? ORDER BY floor",
                (name,),
            )
        ]
        known = conn.execute("SELECT COUNT(*) AS n FROM hours WHERE canteen=?", (name,)).fetchone()["n"]
        open_floors = set(floors_for_meal(conn, name, meal) or [])
        detail = []
        for floor in floors:
            slot = conn.execute(
                "SELECT start_hm, end_hm FROM hours WHERE canteen=? AND floor=? AND meal=?",
                (name, floor, meal),
            ).fetchone()
            count = conn.execute(
                "SELECT COUNT(*) AS n FROM dishes WHERE canteen=? AND floor=?",
                (name, floor),
            ).fetchone()["n"]
            if slot:
                hours_label = f"{slot['start_hm']}–{slot['end_hm']}"
            elif not known:
                hours_label = "时段未知"
            else:
                hours_label = "这一餐不营业"
            detail.append(
                {
                    "floor": floor,
                    "dish_count": count,
                    "hours": hours_label,
                    "open": floor in open_floors,
                }
            )
        return {"name": info["name"], "area": info["area"], "blurb": info["blurb"], "meal": meal, "floors": detail}


@app.get("/api/dishes")
def dishes(request: Request, canteen: str = "", floor: str = "", q: str = ""):
    with session() as conn:
        user_from_request(conn, request)
        sql = "SELECT * FROM dishes WHERE 1=1"
        args: list = []
        if canteen:
            sql += " AND canteen=?"
            args.append(canteen)
        if floor:
            sql += " AND floor=?"
            args.append(floor)
        if q:
            sql += " AND name LIKE ?"
            args.append(f"%{q}%")
        sql += " ORDER BY canteen, floor, name LIMIT 200"
        rows = conn.execute(sql, args).fetchall()
        return {
            "dishes": [
                {
                    "id": row["id"],
                    "name": row["name"],
                    "canteen": row["canteen"],
                    "floor": row["floor"],
                    "category": row["category"],
                    "role": row["plate_role"],
                    "supply_label": supply_label(row["supply_status"]),
                    "price_min": row["price_min"],
                    "price_max": row["price_max"],
                    "kcal_min": row["kcal_min"],
                    "kcal_max": row["kcal_max"],
                    "nutrition_source": row["nutrition_source"],
                    "nutrition_note": row["nutrition_note"],
                }
                for row in rows
            ]
        }


@app.get("/api/favorites")
def get_favorites(request: Request):
    with session() as conn:
        uid = user_from_request(conn, request)["id"]
        return [row["dish_id"] for row in conn.execute("SELECT dish_id FROM favorites WHERE user_id=?", (uid,))]


@app.put("/api/favorites/{dish_id}")
def update_favorite(dish_id: str, payload: dict, request: Request):
    with session() as conn:
        uid = user_from_request(conn, request)["id"]
        if not conn.execute("SELECT 1 FROM dishes WHERE id=?", (dish_id,)).fetchone():
            raise HTTPException(status_code=404, detail="找不到这道菜")
        if payload.get("favorite") is True:
            conn.execute("INSERT OR IGNORE INTO favorites VALUES (?,?)", (uid, dish_id))
        else:
            conn.execute("DELETE FROM favorites WHERE user_id=? AND dish_id=?", (uid, dish_id))
        return {"ok": True}


@app.post("/api/plans/generate")
def create_plan(payload: dict, request: Request):
    meal = payload.get("meal") or "lunch"
    regenerate = bool(payload.get("regenerate"))
    day = payload.get("day") or today_str()
    with session() as conn:
        user = user_from_request(conn, request)
        if payload.get("query"):
            canteens = [r[0] for r in conn.execute("SELECT name FROM canteen_info")]
            query = str(payload["query"]).strip()[:300]
            previous = saved_order(conn, user["id"], day, meal)
            names = [r[0] for r in conn.execute("SELECT DISTINCT name FROM dishes")]
            try:
                meal, order = parse_order(query, meal, canteens, previous, names)
            except ValueError as exc:
                raise HTTPException(400, str(exc))
            key = model_key()
            if payload.get("interpret_with_model") is True and key:
                try:
                    order = enhance_order(query, order, lambda prompt: model_json(prompt, key, timeout=20))
                    order["parser_note"] = "已使用 AI 理解这句话，搭配来自本地食堂菜谱。"
                except ValueError as exc:
                    order["parser_note"] = str(exc) + "。已按本地识别出的条件筛选。"
                except (KeyError, TypeError, AttributeError, OSError):
                    order["parser_note"] = "模型调用失败或返回格式不符，已按本地识别出的条件筛选。"
            elif payload.get("interpret_with_model") is True:
                order["parser_note"] = "模型密钥未配置，已按本地识别出的条件筛选。"
            if not supported_order(query, {k: v for k, v in order.items() if k != "parser_note"}):
                raise HTTPException(400, "没识别到可筛选的条件。可以写菜名、食材、食堂、口味或预算")
            return generate_plan(conn, user["id"], day, meal, True, with_reason=False, order=order)
        if payload.get("favorites_only"):
            return generate_plan(conn, user["id"], day, meal, True, with_reason=False, favorites_only=True)
        if not regenerate:
            current = conn.execute(
                "SELECT plan_id FROM current_plans WHERE user_id=? AND day=? AND meal=?",
                (user["id"], day, meal),
            ).fetchone()
            if current:
                return plan_payload(conn, current["plan_id"], user["id"])
        order = saved_order(conn, user["id"], day, meal) if regenerate and not payload.get("use_profile") else None
        return generate_plan(conn, user["id"], day, meal, regenerate, with_reason=False, order=order)


def saved_order(conn, uid, day, meal):
    row = conn.execute(
        """SELECT p.order_json FROM current_plans cp JOIN plans p ON p.id=cp.plan_id
           WHERE cp.user_id=? AND cp.day=? AND cp.meal=?""",
        (uid, day, meal),
    ).fetchone()
    return json.loads(row["order_json"]) if row and row["order_json"] else None


@app.post("/api/plans/{plan_id}/explain")
def explain_plan(plan_id: int, request: Request):
    with session() as conn:
        user = user_from_request(conn, request)
        fill_reason(conn, user["id"], plan_id)
        return plan_payload(conn, plan_id, user["id"])


def plan_payload(conn, plan_id: int, user_id: int) -> dict:
    plan = conn.execute("SELECT * FROM plans WHERE id=? AND user_id=?", (plan_id, user_id)).fetchone()
    if not plan:
        raise HTTPException(status_code=404, detail="没有这套方案")
    profile = conn.execute("SELECT * FROM profiles WHERE user_id=?", (user_id,)).fetchone()
    allergens = split_keywords(profile["allergens_text"] if profile else "")
    items = []
    for key in ("staple_id", "protein_id", "vegetable_id"):
        if not plan[key]:
            continue
        dish = conn.execute("SELECT * FROM dishes WHERE id=?", (plan[key],)).fetchone()
        if dish:
            items.append(serialize_dish(dish, allergens))
    return {
        "ok": True,
        "id": plan["id"],
        "meal": plan["meal"],
        "canteen": plan["canteen"],
        "floor": plan["floor"],
        "reason": plan["reason"],
        "note": plan["note"],
        "alternate_canteen": alternate_canteen(conn, plan["canteen"], plan["meal"]) if plan["canteen"] and not plan["order_json"] else None,
        "has_order": bool(plan["order_json"]),
        "items": items,
        "reason_pending": not plan["reason"],
    }


@app.get("/api/plans")
def list_plans(request: Request, meal: str, day: str = ""):
    day = day or today_str()
    with session() as conn:
        user = user_from_request(conn, request)
        return meal_plans(conn, user["id"], day, meal)


def meal_plans(conn, uid, day, meal):
    rows = conn.execute(
        "SELECT id FROM plans WHERE user_id=? AND day=? AND meal=? ORDER BY id DESC",
        (uid, day, meal),
    ).fetchall()
    current = conn.execute(
        "SELECT plan_id FROM current_plans WHERE user_id=? AND day=? AND meal=?",
        (uid, day, meal),
    ).fetchone()
    return {
        "cleared": not rows and bool(conn.execute("SELECT 1 FROM cleared_meals WHERE user_id=? AND day=? AND meal=?", (uid, day, meal)).fetchone()),
        "current_id": current["plan_id"] if current else None,
        "plans": [plan_payload(conn, row["id"], uid) for row in rows],
    }


@app.delete("/api/plans/{plan_id}")
def delete_plan(plan_id: int, request: Request):
    with session() as conn:
        uid = user_from_request(conn, request)["id"]
        conn.execute("BEGIN IMMEDIATE")
        plan = conn.execute("SELECT day, meal FROM plans WHERE id=? AND user_id=?", (plan_id, uid)).fetchone()
        if not plan:
            raise HTTPException(status_code=404, detail="这份安排已不存在")
        args = (uid, plan["day"], plan["meal"])
        selected = conn.execute("DELETE FROM current_plans WHERE user_id=? AND day=? AND meal=? AND plan_id=?", (*args, plan_id)).rowcount
        conn.execute("DELETE FROM plans WHERE id=? AND user_id=?", (plan_id, uid))
        neighbor = conn.execute(
            """SELECT id FROM plans WHERE user_id=? AND day=? AND meal=?
               ORDER BY (id < ?) DESC, abs(id - ?) LIMIT 1""", (*args, plan_id, plan_id)
        ).fetchone()
        if not neighbor:
            conn.execute("INSERT OR IGNORE INTO cleared_meals VALUES (?,?,?)", args)
        elif selected:
            conn.execute("INSERT INTO current_plans(user_id,day,meal,plan_id) VALUES (?,?,?,?)", (*args, neighbor["id"]))
        return meal_plans(conn, *args)


@app.post("/api/plans/select")
def select_plan(payload: dict, request: Request):
    with session() as conn:
        user = user_from_request(conn, request)
        plan = conn.execute(
            "SELECT * FROM plans WHERE id=? AND user_id=?",
            (payload["id"], user["id"]),
        ).fetchone()
        if not plan:
            raise HTTPException(status_code=404, detail="没有这套方案")
        conn.execute(
            "INSERT INTO current_plans(user_id, day, meal, plan_id) VALUES (?, ?, ?, ?) ON CONFLICT(user_id, day, meal) DO UPDATE SET plan_id=excluded.plan_id",
            (user["id"], plan["day"], plan["meal"], plan["id"]),
        )
        return plan_payload(conn, plan["id"], user["id"])


@app.post("/api/exclusions")
def exclude_dish(payload: dict, request: Request):
    reason = payload.get("reason") or "sold_out"
    day = payload.get("day") or today_str()
    meal = payload.get("meal") or "lunch"
    dish_id = payload["dish_id"]
    with session() as conn:
        user = user_from_request(conn, request)
        if reason == "dislike":
            conn.execute("INSERT OR IGNORE INTO dislikes(user_id, dish_id) VALUES (?, ?)", (user["id"], dish_id))
        else:
            conn.execute(
                "INSERT OR REPLACE INTO exclusions(user_id, day, meal, dish_id, reason) VALUES (?, ?, ?, ?, ?)",
                (user["id"], day, meal, dish_id, reason),
            )
        order = saved_order(conn, user["id"], day, meal)
        return generate_plan(conn, user["id"], day, meal, True, with_reason=False, order=order)


@app.post("/api/logs")
def save_log(payload: dict, request: Request):
    day = payload.get("day") or today_str()
    meal = payload.get("meal") or "lunch"
    items = payload.get("items") or []
    photo_path = payload.get("photo_path") or ""
    with session() as conn:
        user = user_from_request(conn, request)
        conn.execute("DELETE FROM meal_logs WHERE user_id=? AND day=? AND meal=?", (user["id"], day, meal))
        cursor = conn.execute(
            "INSERT INTO meal_logs(user_id, day, meal, photo_path, memo, outside) VALUES (?, ?, ?, ?, ?, ?)",
            (user["id"], day, meal, photo_path, str(payload.get("memo") or "").strip(), int(bool(payload.get("outside")))),
        )
        log_id = cursor.lastrowid
        for item in items:
            try:
                portion = float(item.get("portion", 1))
            except (TypeError, ValueError):
                raise HTTPException(400, "请填写有效份量")
            if not math.isfinite(portion) or not 0 < portion <= 100:
                raise HTTPException(400, "份量必须大于 0 且不超过 100")
            conn.execute(
                "INSERT INTO meal_items(log_id, dish_id, free_text, portion, is_extra) VALUES (?, ?, ?, ?, ?)",
                (log_id, item.get("dish_id"), item.get("free_text") or "", portion, int(item.get("is_extra") is True)),
            )
        dinner = None
        if meal == "breakfast":
            generate_plan(conn, user["id"], day, "lunch", False, with_reason=False)
        if meal == "lunch":
            dinner = generate_plan(conn, user["id"], day, "dinner", False, with_reason=False)
        return {"ok": True, "log_id": log_id, "dinner": dinner}


@app.get("/api/logs/dates")
def log_dates(request: Request):
    with session() as conn:
        user = user_from_request(conn, request)
        rows = conn.execute(
            "SELECT DISTINCT day FROM meal_logs WHERE user_id=? ORDER BY day DESC", (user["id"],)
        )
        return {"today": today_str(), "dates": [row["day"] for row in rows]}


@app.get("/api/logs")
def get_logs(request: Request, day: str = ""):
    day = day or today_str()
    with session() as conn:
        user = user_from_request(conn, request)
        result = {}
        for meal in ("breakfast", "lunch", "dinner"):
            log = conn.execute(
                "SELECT photo_path,memo,outside FROM meal_logs WHERE user_id=? AND day=? AND meal=?",
                (user["id"], day, meal),
            ).fetchone()
            items = []
            for row in logged_items(conn, user["id"], day, meal):
                values, basis, role = describe(row)
                name = row["name"] or row["free_text"] or ""
                label = LABEL.fullmatch(name) or MODEL.fullmatch(name)
                fiber = text_fiber(row["name"] if row["dish_id"] else row["free_text"] or "")
                items.append({"dish_id": row["dish_id"], "name": label[1] if label else name,
                              "free_text": row["free_text"], "portion": row["portion"], "canteen": row["canteen"],
                              "fiber_g_min": fiber[0] if fiber is not None else None,
                              "fiber_g_max": fiber[1] if fiber is not None else None,
                              "role": role, "basis": basis, **dict(zip(FIELDS, values or [None]*8))})
            result[meal] = {
                "photo_path": log["photo_path"] if log else "",
                "memo": log["memo"] if log else "",
                "outside": bool(log and log["outside"]),
                "items": items,
            }
        summaries = {}
        for row in conn.execute(
            """SELECT cp.meal, p.canteen, s.name AS staple, pr.name AS protein, v.name AS vegetable
               FROM current_plans cp JOIN plans p ON p.id=cp.plan_id
               LEFT JOIN dishes s ON s.id=p.staple_id
               LEFT JOIN dishes pr ON pr.id=p.protein_id
               LEFT JOIN dishes v ON v.id=p.vegetable_id
               WHERE cp.user_id=? AND cp.day=?""", (user["id"], day)
        ):
            summaries[row["meal"]] = {"canteen": row["canteen"], "names": [row[k] for k in ("staple", "protein", "vegetable") if row[k]]}
        return {"day": day, "meals": result, "plans": summaries}


@app.get("/api/review")
def review(request: Request, day: str = ""):
    with session() as conn:
        uid = user_from_request(conn, request)["id"]
        try:
            return week_review(conn, uid, day or today_str())
        except ValueError:
            raise HTTPException(400, "日期格式应为 YYYY-MM-DD")


@app.post("/api/reset-today")
def reset_today(request: Request):
    day = today_str()
    with session() as conn:
        user = user_from_request(conn, request)
        conn.execute("DELETE FROM plans WHERE user_id=? AND day=?", (user["id"], day))
        conn.execute("DELETE FROM current_plans WHERE user_id=? AND day=?", (user["id"], day))
        conn.execute("DELETE FROM cleared_meals WHERE user_id=? AND day=?", (user["id"], day))
        conn.execute("DELETE FROM exclusions WHERE user_id=? AND day=?", (user["id"], day))
        conn.execute("DELETE FROM meal_logs WHERE user_id=? AND day=?", (user["id"], day))
        return {"ok": True}


@app.get("/api/dris")
def dris(request: Request):
    with session() as conn:
        user = user_from_request(conn, request)
        profile = conn.execute("SELECT * FROM profiles WHERE user_id=?", (user["id"],)).fetchone()
        if not profile or not profile["want_numbers"] or not profile["sex"] or not profile["age"]:
            return {"show": False}
        sex = profile["sex"]
        age = int(profile["age"])
        if sex == "男" and 18 <= age <= 29:
            population = "18-29岁男性"
        elif sex == "女" and 18 <= age <= 29:
            population = "18-29岁女性"
        elif sex == "男" and 30 <= age <= 49:
            population = "30-49岁男性"
        elif sex == "女" and 30 <= age <= 49:
            population = "30-49岁女性"
        else:
            return {"show": False, "message": "当前只展示表9到表12覆盖的成人能量和蛋白质。"}
        activity = profile["activity"] or "中等"
        pal = {"轻": "PAL(I)", "中等": "PAL(II)", "重": "PAL(III)"}.get(activity)
        query = "SELECT nutrient, metric, value, unit, table_no FROM dris WHERE population=? AND nutrient IN ('能量', '蛋白质')"
        args = [population]
        if pal:
            query += " AND (nutrient<>'能量' OR metric LIKE ?)"
            args.append(f"%{pal}%")
        rows = conn.execute(query, args).fetchall()
        extra = None
        if profile["goal"] == "增肌" and profile["weight_kg"]:
            extra = {
                "label": "运动人群常用范围，不是 DRIs 表里的数",
                "protein_g_min": round(1.4 * profile["weight_kg"], 1),
                "protein_g_max": round(2.0 * profile["weight_kg"], 1),
            }
        return {"show": True, "population": population, "rows": [dict(row) for row in rows], "training": extra}


@app.post("/api/nutrition/estimate")
def estimate_extra(request: Request, payload: dict):
    with session() as conn:
        user_from_request(conn, request)
    name = str(payload.get("text") or "").strip()
    if not 1 <= len(name) <= 160:
        raise HTTPException(400, "请填写160字以内的食物名称和份量")
    key = model_key()
    if not key:
        raise HTTPException(503, "需要模型密钥；也可用本地估算或包装标签")
    try:
        values = estimate_description(name, key)
    except Exception:
        raise HTTPException(502, "模型服务暂时不可用，可继续手动记餐")
    if not values:
        raise HTTPException(422, "无法估算，请补充做法、重量或包装标签")
    return {"values": values, "record": name+" [估算 "+" ".join(map(str, values))+"]"}


@app.post("/api/recognize")
def recognize_photo(request: Request, canteen: str = "", file: UploadFile = File(...)):
    with session() as conn:
        user_from_request(conn, request)
        dishes = conn.execute("SELECT id,name,floor,plate_role FROM dishes WHERE canteen=? ORDER BY floor,id", (canteen,)).fetchall()
    image = file.file.read(6 * 1024 * 1024 + 1)
    if len(image) > 6 * 1024 * 1024:
        raise HTTPException(413, "请选择小于 6 MB 的图片")
    mime = "image/png" if image.startswith(b"\x89PNG\r\n\x1a\n") else "image/jpeg" if image.startswith(b"\xff\xd8\xff") else None
    if not mime:
        raise HTTPException(415, "识别支持 JPG 和 PNG 图片")
    if not model_key():
        raise HTTPException(503, "请在应用目录的 .env 中设置 DASHSCOPE_API_KEY 并重启")
    try:
        return {"items": recognize(image, mime, dishes)}
    except Exception:
        raise HTTPException(502, "识别暂时失败，请检查模型配置、额度及网络，或手动记餐")


@app.post("/api/upload")
async def upload(request: Request, file: UploadFile = File(...)):
    with session() as conn:
        user_from_request(conn, request)
    suffix = Path(file.filename or "photo.jpg").suffix or ".jpg"
    name = f"{secrets.token_hex(8)}{suffix}"
    target = UPLOADS / name
    target.write_bytes(await file.read())
    return {"path": f"/uploads/{name}"}


UPLOADS.mkdir(parents=True, exist_ok=True)
uploads_app = StaticFiles(directory=UPLOADS)
app.mount("/uploads", uploads_app, name="uploads")

DIST = ROOT / "frontend" / "dist"
if DIST.exists():
    app.mount("/", StaticFiles(directory=DIST, html=True), name="frontend")
