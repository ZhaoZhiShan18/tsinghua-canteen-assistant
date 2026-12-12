import shutil
import os
import json
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import Response, HTTPException
from app.nutrition import recipe_range, fiber_range
from app.diet import text_fiber
from app import db, main
from app.diet import text_estimate, valid_ranges
from app.order import SPICY, cuisine_basis, enhance_order, matches_form, parse_order, normalize_order
from app.vision import model_json, model_key, recognize, estimate_description
from app.catalog import apply_price, ensure_breakfast_soymilk
from app.llm import explain_plate, template_reason
from app.recommend import breakfast_choices, generate_plan


MENU_SEED = Path(__file__).resolve().parents[1] / "data/menu-seed.db"
if not MENU_SEED.exists():
    MENU_SEED = MENU_SEED.with_name("app.db")

class MealFlow(unittest.TestCase):
    def test_recommendation_reason_omits_missing_data_boilerplate(self):
        facts = {"goal":"增肌", "items":[{"name":"米饭", "role":"主食"},
                 {"name":"宫保鸡丁", "role":"蛋白质"}, {"name":"素炒圆白菜", "role":"蔬菜"}]}
        with patch("app.vision.model_key", return_value="test"), patch("app.vision.model_json", return_value={
            "reason":"这份餐适合增肌，但未提供具体价格和营养成分，无法精确估算热量摄入。"
        }):
            self.assertIsNone(explain_plate(facts))
        text = template_reason(facts["items"], "增肌")
        self.assertIn("蛋白质来源", text)
        self.assertNotIn("无法", text)
        self.assertNotIn("鱼", text)

    def test_hints_require_evidence_for_each_condition(self):
        text = "午餐想吃米饭，不想吃牛肉，预算20元"
        _, base = parse_order(text, "lunch", [])
        result = enhance_order(text, base, lambda _: {"hints": [
            {"type": "like", "value": "鸡肉", "quote": "想吃米饭"},
            {"type": "like", "value": "牛肉", "quote": "牛肉"},
            {"type": "require", "value": "米饭", "quote": "想吃米饭"},
            {"type": "style", "value": "高蛋白", "quote": "午餐"},
            {"type": "style", "value": "不存在的风格", "quote": "午餐"},
            {"type": "unknown", "value": "预算", "quote": "预算20元"},
        ]})
        self.assertEqual(result["prefer_foods"], ["米饭"])
        self.assertEqual(result["require_foods"], [])
        self.assertNotIn("高蛋白", result["prefer_styles"])
        self.assertNotIn("unverified", result)
        with self.assertRaises(ValueError):
            enhance_order(text, base, lambda _: [])

    def test_allergies_are_not_positive_preferences(self):
        for text in ("对鸡蛋过敏，想吃豆浆", "鸡蛋过敏，想吃豆浆"):
            order = parse_order(text, "breakfast", [])[1]
            self.assertIn("鸡蛋", order["avoid"])
            self.assertNotIn("鸡蛋", order["prefer_foods"])
            self.assertIn("豆制品", order["prefer_foods"])
        self.assertNotIn("没有", parse_order("没有过敏，想吃鸡蛋", "breakfast", [])[1].get("avoid", []))

    def test_budget_followup_preserves_constraints_and_replaces_food(self):
        _, base = parse_order("晚餐紫荆园二楼，想吃鸡肉，不吃花生，预算25元", "dinner", ["紫荆园"])
        _, updated = parse_order("预算改为18元", "dinner", ["紫荆园"], base)
        self.assertEqual(updated["budget"], 18)
        self.assertEqual(updated["floors"], ["2F"])
        self.assertIn("花生", updated["avoid"])
        self.assertIn("鸡肉", updated["prefer_foods"])
        _, changed = parse_order("改成牛肉", "dinner", ["紫荆园"], updated)
        self.assertNotIn("鸡肉", changed["prefer_foods"])
        self.assertIn("牛肉", changed["prefer_foods"])
        self.assertEqual(changed["budget"], 18)

    def test_photo_response_validation_and_aliases(self):
        entries = [{"name":"白米饭","portion":0.5}, {"name":"鸡肉","portion":True},
                   {"name":"看不清的配菜","portion":-1}, {"name":"  "}, None]
        with patch("app.vision.model_key", return_value="test"), patch("app.vision.model_json", return_value={"items":entries}):
            result = recognize(b"image", "image/jpeg", [{"id":"rice","name":"米饭","plate_role":"主食"}])
        self.assertEqual(result[0]["dish_id"], "rice")
        self.assertEqual(result[0]["portion"], .5)
        self.assertEqual(result[1]["portion"], 1)
        self.assertEqual(result[2]["free_text"], "看不清的配菜")
        self.assertEqual(len(result), 3)

    def test_model_nutrition_rejects_invalid_or_inconsistent_values(self):
        for values in ([10, 20, 100, 120, 50, 60, 100, 120], [300, 200, 10, 20, 1, 2, 30, 40],
                       [100, 200, float("nan"), 10, 1, 2, 20, 30], [], [True]*8):
            with patch("app.vision.model_json", return_value={"values":values}):
                self.assertIsNone(estimate_description("食物", "test"))
        with patch("app.vision.model_json", return_value={"values":[180,220,10,12,5,8,20,25]}):
            self.assertIsNotNone(estimate_description("食物", "test"))

    def test_protein_preference_is_not_a_dish_name(self):
        query = "早餐想补充蛋白质，预算8元"
        _, order = parse_order(query, "breakfast", [])
        order = enhance_order(query, order, lambda _: {"hints": [
            {"type": "like", "value": "蛋白质", "quote": "补充蛋白质"}
        ]})
        self.assertNotIn("蛋白质", order["prefer_foods"])
        self.assertIn("高蛋白", order["prefer_styles"])
        _, egg_order = parse_order("早餐必须有鸡蛋，预算10元", "breakfast", [])
        self.assertIn("鸡蛋", egg_order["require_foods"])

    def test_saved_protein_order_ranks_whole_breakfast(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "app.db"
            shutil.copy(MENU_SEED, target)
            with patch.object(db, "DB_PATH", target):
                main.startup()
                main.register({"display_name": "protein-test", "password": "test-pass"}, Response())
                with db.session() as conn:
                    uid = conn.execute("SELECT max(id) FROM users").fetchone()[0]
                    order = {"canteen": "紫荆园", "floors": ["1F"], "budget": 8,
                             "prefer_foods": ["豆浆", "蛋白质"]}
                    choices = breakfast_choices(conn, "紫荆园", 8, order=normalize_order(order))
                    expected = max(sum(d["protein_g_min"] or 0 for d in c[:3] if d)
                                   for c in choices if any(d and d["name"] == "豆浆" for d in c[:3]))
                    for _ in range(3):
                        plan = generate_plan(conn, uid, "2026-12-12", "breakfast", True,
                                             with_reason=False, order=order)
                        self.assertTrue(plan["ok"])
                        self.assertIn("豆浆", [d["name"] for d in plan["items"]])
                        self.assertNotIn("未满足偏好", plan["note"])
                        self.assertAlmostEqual(sum(d["protein_g_min"] or 0 for d in plan["items"]), expected)
                        self.assertLessEqual(sum(d["price_max"] for d in plan["items"]), 8)
                    conn.execute("UPDATE profiles SET budget_breakfast=12 WHERE user_id=?", (uid,))
                    plan = generate_plan(conn, uid, "2026-12-12", "breakfast", True,
                                         with_reason=False, order={**order, "budget": 12})
                    self.assertEqual(len(plan["items"]), 3)
                    self.assertIn("豆浆", [d["name"] for d in plan["items"]])
                    self.assertGreaterEqual(sum(d["protein_g_min"] or 0 for d in plan["items"]), expected)
                    self.assertLessEqual(sum(d["price_max"] for d in plan["items"]), 12)

    def test_western_food_is_not_replaced_with_chinese_plate(self):
        with tempfile.TemporaryDirectory() as tmp:
            target=Path(tmp)/"app.db"
            shutil.copy(MENU_SEED,target)
            with patch.object(db,"DB_PATH",target):
                main.startup()
                main.register({"display_name":"western-test","password":"test-pass"},Response())
                with db.session() as conn:
                    uid=conn.execute("SELECT max(id) FROM users").fetchone()[0]
                with patch.object(main,"user_from_request",return_value={"id":uid}):
                    for query in ("晚餐想吃西餐，预算25元","晚餐想吃汉堡，预算25元","晚餐想吃三明治，预算25元"):
                        plan=main.create_plan({"query":query,"meal":"dinner"},None)
                        self.assertTrue(plan["ok"],query)
                        self.assertEqual(len(plan["items"]),1)
                        self.assertTrue(any(w in plan["items"][0]["name"] for w in ("披萨","汉堡","三明治","堡","牛排")))
                    plan=main.create_plan({"query":"晚餐紫荆园二楼想吃西餐，预算25元","meal":"dinner"},None)
                    self.assertFalse(plan["ok"])
                    self.assertEqual(plan["items"],[])

    def test_fiber_keeps_unknown_separate_from_zero(self):
        self.assertEqual(fiber_range("米饭"),(.8,.8))
        self.assertEqual(fiber_range("蒜蓉西兰花"),(4.95,4.95))
        self.assertEqual(fiber_range("茶叶蛋"),(0,0))
        self.assertIsNone(fiber_range("辣子鸡"))
        self.assertEqual(text_fiber("米饭100g"),(.4,.4))
        self.assertEqual(text_fiber("半份米饭"),(.4,.4))
        self.assertEqual(text_fiber("两份米饭"),(1.6,1.6))
        self.assertIsNone(text_fiber("外卖 [标签 100 10 2 8]"))

    def test_order_keeps_all_named_side_dishes(self):
        names=("米饭","宫保鸡丁","蒜蓉西兰花","西兰花")
        _, order=parse_order("晚餐想吃宫保鸡丁，配米饭和蒜蓉西兰花", "dinner", [], dish_names=names)
        self.assertEqual(set(order["prefer_foods"]),{"宫保鸡丁","米饭","蒜蓉西兰花"})
        _, order=parse_order("必须有米饭和蒜蓉西兰花", "dinner", [], dish_names=names)
        self.assertEqual(set(order["require_foods"]),{"米饭","蒜蓉西兰花"})

    def test_profile_rejects_invalid_measurements(self):
        for payload in ({"age":-1},{"age":22.5},{"height_cm":0},{"weight_kg":float('nan')},{"sex":"invalid"},{"activity":"invalid"}):
            with self.subTest(payload=payload), self.assertRaises(HTTPException) as error:
                main.update_profile(payload,None)
            self.assertEqual(error.exception.status_code,400)

    def test_egg_uses_one_egg_reference_portion(self):
        self.assertEqual(recipe_range("茶叶蛋")[:2],(72,72))

    def test_cola_portions_and_zero_sugar(self):
        for text, expected in (("一杯可乐",107.5),("可乐330ml",141.9),("半杯可乐",53.75),("一瓶可乐",215),("一杯无糖可乐",0)):
            with self.subTest(text=text):
                values, basis, role = text_estimate(text)
                self.assertAlmostEqual(values[0],expected)
                self.assertEqual(values[0],values[1])
                self.assertEqual(role,"饮品")
        self.assertEqual(text_estimate("可乐 [标签 100 0 0 25]")[0][0],100)

    def test_soymilk_available_in_each_canteen_and_breakfast_plan(self):
        with tempfile.TemporaryDirectory() as tmp:
            target=Path(tmp)/"app.db"
            shutil.copy(MENU_SEED,target)
            with patch.object(db,"DB_PATH",target):
                main.startup()
                with db.session() as conn:
                    count=conn.execute("SELECT count(*) FROM dishes WHERE name='豆浆'").fetchone()[0]
                    self.assertEqual(conn.execute("SELECT count(*) FROM canteen_info WHERE name NOT IN (SELECT canteen FROM dishes WHERE name='豆浆')").fetchone()[0],0)
                ensure_breakfast_soymilk()
                with db.session() as conn:
                    self.assertEqual(conn.execute("SELECT count(*) FROM dishes WHERE name='豆浆'").fetchone()[0],count)
                main.register({"display_name":"soy-test","password":"test-pass"},Response())
                with db.session() as conn:
                    uid=conn.execute("SELECT max(id) FROM users").fetchone()[0]
                with patch.object(main,"user_from_request",return_value={"id":uid}):
                    plan=main.create_plan({"query":"早餐想喝豆浆，预算8元","meal":"breakfast"},None)
                    self.assertTrue(plan["ok"])
                    self.assertTrue(any("豆浆" in x["name"] for x in plan["items"]))
                    self.assertLessEqual(sum(x["price_max"] for x in plan["items"]),8)

    def test_reference_prices_distinguish_noodles_from_rice(self):
        self.assertEqual(apply_price("紫荆园", "", "menu", "蛋白质", "茶叶蛋"), (2, 2, "reference_price"))
        self.assertEqual(apply_price("紫荆园", "中式面食", "menu", "主食", "油泼面"), (10, 10, "reference_price"))
        self.assertEqual(apply_price("澜园", "陕西风味", "menu", "主食", "油泼面"), (10, 10, "reference_price"))
        self.assertEqual(apply_price("紫荆园", "", "assumed_rice", "主食", "米饭"), (2, 2, "reference_price"))
        self.assertEqual(apply_price("紫荆园", "", "menu", "主食", "牛肉拉面"), (16, 16, "reference_price"))
    def test_compatible_model_routing(self):
        with patch.dict(os.environ, {"MODEL_API_KEY": "test-key", "MODEL_BASE_URL": "https://example.test/v1",
                                    "TEXT_MODEL": "text-test", "VISION_MODEL": "vision-test"}, clear=True):
            self.assertEqual(model_key(), "test-key")
            for content, expected in (("hello", "text-test"), ([{"type": "text", "text": "hello"}], "vision-test")):
                response = io.BytesIO(json.dumps({"choices": [{"message": {"content": '{"ok":true}'}}]}).encode())
                with patch("app.vision.request.urlopen", return_value=response) as call:
                    self.assertTrue(model_json(content, model_key())["ok"])
                    req = call.call_args.args[0]
                    self.assertEqual(req.full_url, "https://example.test/v1/chat/completions")
                    self.assertEqual(json.loads(req.data)["model"], expected)
                    self.assertTrue(call.call_args.kwargs["context"].check_hostname)

    def test_short_noodle_requests(self):
        for query in ("想吃面", "今天想吃面", "想吃面，预算20元", "来一碗面", "面"):
            with self.subTest(query=query):
                order = parse_order(query, "lunch", [])[1]
                self.assertIn("面条", order["prefer_foods"])
        for query in ("想吃面包", "不想吃面", "不要面", "对面食堂预算20元"):
            with self.subTest(query=query):
                order = parse_order(query, "lunch", [])[1]
                self.assertNotIn("面条", order["prefer_foods"])

    def test_ledger_and_planner(self):
        with tempfile.TemporaryDirectory() as tmp:
            seed = Path(__file__).resolve().parents[1] / "data/menu-seed.db"
            if not seed.exists():
                seed = seed.with_name("app.db")
            target = Path(tmp) / "app.db"
            shutil.copy(seed, target)
            with patch.object(db, "DB_PATH", target):
                main.startup()
                main.register({"display_name":"meal-flow-test", "password":"test-pass"}, Response())
                with db.session() as conn:
                    uid = conn.execute("SELECT max(id) FROM users").fetchone()[0]
                with patch.object(main, "user_from_request", return_value={"id":uid}):
                    main.update_profile({"goal":"增肌","training_days":"0,1,2,3,4,5,6",
                                         "preferred_canteen":"紫荆园","budget_lunch":30},None)
                    order = main.create_plan({"query":"午餐6元以内 想吃清淡点","meal":"dinner"},None)
                    self.assertTrue(order["ok"])
                    self.assertEqual(order["meal"],"lunch")
                    self.assertLessEqual(sum(d["price_max"] for d in order["items"]),6)
                    self.assertIn("只有主食和蔬菜",order["note"])
                    day = "2026-12-11"
                    meal = main.save_log({"day":day,"meal":"lunch","items":[
                        {"free_text":"无糖豆浆250ml","portion":0.5,"is_extra":True},
                        {"free_text":"鸡肉卷 [标签 310 16 9 41]","portion":0.5}]},None)
                    self.assertIn("训练",meal["dinner"]["note"])
                    self.assertIn("1 项文字补记",meal["dinner"]["note"])
                    log = main.get_logs(None,day)["meals"]["lunch"]["items"]
                    self.assertAlmostEqual(sum(i["portion"]*i["protein_g_min"] for i in log),11.75)
                    main.save_log({"day":"2026-12-04","meal":"lunch","items":[{"free_text":"青菜","portion":1}]},None)
                    weeks = main.review(None,day)
                    self.assertEqual([w["days"] for w in weeks],[1,1])
                    self.assertEqual(weeks[1]["veg"],1)

    def test_limits(self):
        self.assertEqual(parse_order("午餐不吃花生、虾和鸡蛋","lunch",[])[1]["avoid"],["花生","虾","鸡蛋"])
        self.assertIsNone(text_estimate("看不清食材")[0])
        self.assertFalse(valid_ranges([10,5]*4))
        self.assertEqual(text_estimate("外卖 [估算 200 300 10 15 5 7 20 40]")[0],[200,300,10,15,5,7,20,40])
        self.assertEqual(parse_order("想吃川菜，预算３０元", "lunch", [])[1]["cuisines"], ["川菜"])
        self.assertFalse(cuisine_basis({"name": "湘味蒸腊鸡", "category": "四川风味"}, "川菜"))

    def test_order_interpretation_and_follow_up(self):
        query = "晚饭二十五块以内，想吃鸡肉，别放辣，紫荆园二楼"
        meal, order = parse_order(query, "lunch", ["紫荆园"])
        self.assertEqual(meal, "dinner")
        self.assertEqual(order["budget"], 25)
        self.assertEqual(order["canteens"], ["紫荆园"])
        self.assertEqual(order["floors"], ["2F"])
        self.assertEqual(order["prefer_foods"], ["鸡肉"])
        self.assertEqual(order["avoid"], ["辣"])
        self.assertTrue(order["no_spicy"])
        _, refined = parse_order("再换一下，预算二十", meal, ["紫荆园"], order)
        self.assertEqual(refined["budget"], 20)
        self.assertEqual(refined["floors"], ["2F"])
        self.assertTrue(refined["no_spicy"])

        text = "练完腿想吃点顶饱的，预算25元，不吃牛肉"
        _, base = parse_order(text, "dinner", [])
        enriched = enhance_order(text, base, lambda _: {"hints": [
            {"type": "style", "value": "高蛋白", "quote": "练完腿"},
            {"type": "like", "value": "牛肉", "quote": "牛肉"},
            {"type": "avoid", "value": "鸡肉", "quote": "不吃鱼"},
        ]})
        self.assertIn("高蛋白", enriched["prefer_styles"])
        self.assertNotIn("牛肉", enriched["prefer_foods"])
        self.assertEqual(enriched["avoid"], ["牛肉"])
        self.assertEqual(enriched["budget"], 25)

    def test_cuisine_rerolls_keep_constraints_and_change_main(self):
        seed = Path(__file__).resolve().parents[1] / "data"
        source = seed / "menu-seed.db"
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "app.db"
            shutil.copy(source if source.exists() else seed / "app.db", target)
            with patch.object(db, "DB_PATH", target):
                main.startup()
                main.register({"display_name": "cuisine-test", "password": "test-pass"}, Response())
                with db.session() as conn:
                    uid = conn.execute("SELECT max(id) FROM users").fetchone()[0]
                    conn.execute(
                        "UPDATE profiles SET goal='增肌',training_days='0,1,2,3,4,5,6' WHERE user_id=?",
                        (uid,),
                    )
                with patch.object(main, "user_from_request", return_value={"id": uid}):
                    payload = {"meal": "lunch", "day": "2026-12-11"}
                    plan = main.create_plan({**payload, "query": "想吃川菜，预算30元"}, None)
                    mains = []
                    for i in range(7):
                        self.assertTrue(plan["ok"], plan)
                        self.assertIn("川菜", plan["note"])
                        self.assertIn("预算上限 30 元", plan["note"])
                        self.assertLessEqual(sum(d["price_max"] for d in plan["items"]), 30)
                        protein = next(d for d in plan["items"] if d["role"] == "蛋白质")
                        mains.append(protein["name"])
                        if i < 6:
                            plan = main.create_plan({**payload, "regenerate": True}, None)
                    self.assertEqual(len(set(mains)), 7, mains)
                    retry = main.exclude_dish({**payload, "dish_id": protein["id"], "reason": "dislike"}, None)
                    self.assertIn("川菜", retry["note"])
                    self.assertNotIn(protein["name"], {d["name"] for d in retry["items"]})
                    miss = main.create_plan({**payload, "query": "想吃川菜，预算1元"}, None)
                    self.assertFalse(miss["ok"])
                    self.assertIn("川菜", miss["message"])
                    plan = main.create_plan({
                        **payload, "query": "晚饭二十五块以内，想吃鸡肉，别放辣，紫荆园二楼"
                    }, None)
                    self.assertTrue(plan["ok"], plan)
                    self.assertEqual((plan["meal"], plan["canteen"], plan["floor"]), ("dinner", "紫荆园", "2F"))
                    self.assertLessEqual(sum(d["price_max"] for d in plan["items"]), 25)
                    self.assertFalse(any(word in d["name"] for word in SPICY for d in plan["items"]))
                    bowl = main.create_plan({**payload, "query": "午餐25元以内，要一份盖饭"}, None)
                    self.assertTrue(bowl["ok"], bowl)
                    self.assertEqual(len(bowl["items"]), 1)
                    with db.session() as conn:
                        dish = conn.execute("SELECT name, category FROM dishes WHERE id=?",
                                            (bowl["items"][0]["id"],)).fetchone()
                    self.assertTrue(matches_form(dish, "盖饭"), dict(dish))
