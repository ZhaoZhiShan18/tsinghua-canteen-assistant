"""Create a separate, fictional classroom demo account; never overwrite users."""
import json
import secrets
import shutil
import sqlite3
import sys
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app import main, db
from app.config import DB_PATH, UPLOADS
from app.recommend import today_str, generate_plan

NAME = "清华体验官（演示）"
PASSWORD = "demo2026"


def create():
    photos = {meal: UPLOADS / f"showcase-{meal}.png" for meal in ("breakfast", "lunch", "dinner")}
    for meal, target in photos.items():
        if not target.is_file():
            source = ROOT / "frontend" / "public" / f"showcase-{meal}.png"
            if not source.is_file():
                raise RuntimeError("Missing bundled showcase meal image")
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
    main.startup()
    with db.session() as conn:
        if conn.execute("SELECT 1 FROM users WHERE display_name=?", (NAME,)).fetchone():
            raise RuntimeError("Showcase account already exists; no changes made")
    backup_dir = ROOT / "data" / "backups"
    backup_dir.mkdir(exist_ok=True)
    backup_path = backup_dir / f"before-showcase-{secrets.token_hex(4)}.db"
    with sqlite3.connect(DB_PATH) as source, sqlite3.connect(backup_path) as backup:
        source.backup(backup)
    with db.session() as conn:
        salt = secrets.token_hex(16)
        uid = conn.execute("INSERT INTO users(display_name,password_hash,salt) VALUES (?,?,?)",
                           (NAME,main.hash_password(PASSWORD,salt),salt)).lastrowid
        conn.execute("""INSERT INTO profiles
            (user_id,goal,sex,age,height_cm,weight_kg,activity,want_numbers,training_days,
             budget_breakfast,budget_lunch,budget_dinner,preferred_canteen,
             canteen_breakfast,canteen_lunch,canteen_dinner,avoid_text,allergens_text)
            VALUES (?,'增肌','男',23,178,70,'中等',1,'0,2,4',12,28,25,'紫荆园',
                    '紫荆园','紫荆园','紫荆园','不太辣','')""", (uid,))

        def item(name, portion=1, floor=None):
            rows = conn.execute("SELECT id,floor FROM dishes WHERE canteen='紫荆园' AND name=? ORDER BY floor", (name,)).fetchall()
            row = next((r for r in rows if r["floor"] == floor), rows[0] if rows else None)
            if row is None:
                raise RuntimeError(f"Missing catalog item: {name}")
            return {"dish_id":row["id"],"free_text":"","portion":portion}

        def extra(text):
            return {"dish_id":None,"free_text":text,"portion":1,"is_extra":1}

        today = date.fromisoformat(today_str())
        photo_count = 0
        for offset in range(14):
            day = today - timedelta(days=13-offset)
            # A few missing dinners and vegetable-free lunches keep the diary realistic.
            recent = offset >= 7
            breakfast = [item("酱香鲜肉包",2),item("茶叶蛋"),item("豆浆")]
            if offset % 3 == 1 and offset != 13:
                breakfast = [item("紫米粥"),item("茶叶蛋"),item("豆浆")]
            elif offset % 3 == 2:
                breakfast = [item("韭菜鸡蛋饼"),item("豆浆")]
            lunch = [item("米饭",1.25 if day.weekday() in (0,2,4) else 1,"2F"),item("宫保鸡丁",1,"2F")]
            if recent or offset % 3:
                lunch.append(item("蒜蓉西兰花"))
            if offset % 4 == 1 and offset != 13:
                lunch = [item("米饭",1,"2F"),item("洋葱鸡蛋",1,"2F"),item("蒜蓉西兰花")]
            dinner = ([item("油泼面")] if offset % 3 == 0 else
                      [item("米饭",0.75,"2F"),item("尖椒肉丝",1,"2F"),item("蒜蓉西兰花")])
            menus = [("breakfast",breakfast),("lunch",lunch)]
            if offset < 13 and offset not in (1,4):
                menus.append(("dinner",dinner))
            for meal, items in menus:
                photo = ""
                if ((meal == "breakfast" and (offset % 3 == 0 or offset == 13)) or
                    (meal == "lunch" and len(items)==3 and (offset%4!=1 or offset==13) and offset in (6,8,10,13)) or
                    (meal == "dinner" and offset%3==0)):
                    photo = "/uploads/" + photos[meal].name
                    photo_count += 1
                notes = {
                    "breakfast":"早课前先吃早餐，豆浆也一起记下来。",
                    "lunch":"训练日多吃一点主食，午餐记得搭配蔬菜。" if day.weekday() in (0,2,4) else "在食堂和同学吃午餐，按实际吃下的份量记录。",
                    "dinner":"今晚换成面食，吃完再回顾今天的搭配。" if offset%3==0 else "今天吃得比较规律，晚饭米饭留了一点。",
                }
                memo = "演示数据｜" + notes[meal]
                if photo:
                    memo += " 图片为AI生成的示意素材。"
                if meal=="lunch" and offset in (2,11):
                    items.append(extra("可乐250ml"))
                    memo += " 饭后补记一杯可乐。"
                if meal=="dinner" and offset==10:
                    items.append(extra("原味酸奶 [标签 120 6 4 15]"))
                    memo += " 酸奶按包装标签补记。"
                logid=conn.execute("INSERT INTO meal_logs(user_id,day,meal,photo_path,memo,outside) VALUES (?,?,?,?,?,0)",
                                   (uid,day.isoformat(),meal,photo,memo)).lastrowid
                conn.executemany("INSERT INTO meal_items(log_id,dish_id,free_text,portion,is_extra) VALUES (?,?,?,?,?)",
                                 [(logid,x["dish_id"],x["free_text"],x["portion"],x.get("is_extra",0)) for x in items])
        for name in ("宫保鸡丁","蒜蓉西兰花","韭菜鸡蛋饼","豆浆"):
            conn.execute("INSERT OR IGNORE INTO favorites(user_id,dish_id) VALUES (?,?)",(uid,item(name)["dish_id"]))
        for meal in ("breakfast","lunch","dinner"):
            generate_plan(conn,uid,today.isoformat(),meal,False,with_reason=False)
        count=conn.execute("SELECT count(*) FROM meal_logs WHERE user_id=?",(uid,)).fetchone()[0]
        print(json.dumps({"account":NAME,"days":14,"meals":count,"photo_records":photo_count,
                          "start":(today-timedelta(days=13)).isoformat(),"end":today.isoformat()},ensure_ascii=False))


if __name__ == "__main__":
    create()
