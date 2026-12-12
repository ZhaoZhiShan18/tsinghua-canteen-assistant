from __future__ import annotations

import sqlite3
from contextlib import contextmanager

from .config import DB_PATH, DERIVED, UPLOADS

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY,
  display_name TEXT UNIQUE NOT NULL,
  password_hash TEXT NOT NULL,
  salt TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
  token TEXT PRIMARY KEY,
  user_id INTEGER NOT NULL,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS profiles (
  user_id INTEGER PRIMARY KEY,
  goal TEXT,
  sex TEXT,
  age INTEGER,
  height_cm REAL,
  weight_kg REAL,
  activity TEXT,
  want_numbers INTEGER DEFAULT 0,
  budget_breakfast REAL,
  budget_lunch REAL,
  budget_dinner REAL,
  preferred_canteen TEXT,
  avoid_text TEXT DEFAULT '',
  allergens_text TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS favorites (
  user_id INTEGER NOT NULL,
  dish_id TEXT NOT NULL,
  PRIMARY KEY (user_id, dish_id)
);
CREATE TABLE IF NOT EXISTS dislikes (
  user_id INTEGER NOT NULL,
  dish_id TEXT NOT NULL,
  PRIMARY KEY (user_id, dish_id)
);
CREATE TABLE IF NOT EXISTS exclusions (
  user_id INTEGER NOT NULL,
  day TEXT NOT NULL,
  meal TEXT NOT NULL,
  dish_id TEXT NOT NULL,
  reason TEXT NOT NULL,
  PRIMARY KEY (user_id, day, meal, dish_id)
);
CREATE TABLE IF NOT EXISTS dishes (
  id TEXT PRIMARY KEY,
  canteen TEXT NOT NULL,
  floor TEXT NOT NULL,
  name TEXT NOT NULL,
  category TEXT,
  collected_on TEXT,
  supply_status TEXT NOT NULL,
  source TEXT NOT NULL,
  plate_role TEXT,
  protein_kind TEXT,
  price_min REAL,
  price_max REAL,
  price_source TEXT,
  kcal_min REAL,
  kcal_max REAL,
  protein_g_min REAL,
  protein_g_max REAL,
  fat_g_min REAL,
  fat_g_max REAL,
  cho_g_min REAL,
  cho_g_max REAL,
  nutrition_source TEXT,
  nutrition_note TEXT
);
CREATE TABLE IF NOT EXISTS hours (
  canteen TEXT NOT NULL,
  floor TEXT NOT NULL,
  meal TEXT NOT NULL,
  start_hm TEXT,
  end_hm TEXT,
  PRIMARY KEY (canteen, floor, meal)
);
CREATE TABLE IF NOT EXISTS canteen_info (
  name TEXT PRIMARY KEY,
  area TEXT,
  blurb TEXT
);
CREATE TABLE IF NOT EXISTS meal_logs (
  id INTEGER PRIMARY KEY,
  user_id INTEGER NOT NULL,
  day TEXT NOT NULL,
  meal TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS meal_items (
  id INTEGER PRIMARY KEY,
  log_id INTEGER NOT NULL,
  dish_id TEXT,
  free_text TEXT,
  portion REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS photos (
  id INTEGER PRIMARY KEY,
  item_id INTEGER NOT NULL,
  path TEXT NOT NULL
);
CREATE TRIGGER IF NOT EXISTS delete_meal_details
AFTER DELETE ON meal_logs
BEGIN
  DELETE FROM meal_items WHERE log_id = OLD.id;
END;
CREATE TRIGGER IF NOT EXISTS delete_meal_item_photos
AFTER DELETE ON meal_items
BEGIN
  DELETE FROM photos WHERE item_id = OLD.id;
END;
CREATE TABLE IF NOT EXISTS plans (
  id INTEGER PRIMARY KEY,
  user_id INTEGER NOT NULL,
  day TEXT NOT NULL,
  meal TEXT NOT NULL,
  canteen TEXT,
  floor TEXT,
  staple_id TEXT,
  protein_id TEXT,
  vegetable_id TEXT,
  note TEXT,
  reason TEXT,
  order_json TEXT,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS cleared_meals (
  user_id INTEGER NOT NULL,
  day TEXT NOT NULL,
  meal TEXT NOT NULL,
  PRIMARY KEY (user_id, day, meal)
);
CREATE TABLE IF NOT EXISTS current_plans (
  user_id INTEGER NOT NULL,
  day TEXT NOT NULL,
  meal TEXT NOT NULL,
  plan_id INTEGER NOT NULL,
  PRIMARY KEY (user_id, day, meal)
);
CREATE TABLE IF NOT EXISTS dris (
  id INTEGER PRIMARY KEY,
  table_no INTEGER,
  population TEXT,
  nutrient TEXT,
  metric TEXT,
  value TEXT,
  unit TEXT,
  image TEXT,
  note TEXT
);
"""


def connect() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    DERIVED.mkdir(parents=True, exist_ok=True)
    UPLOADS.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


@contextmanager
def session():
    conn = connect()
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db() -> None:
    with session() as conn:
        conn.executescript(SCHEMA)
        if "order_json" not in {r["name"] for r in conn.execute("PRAGMA table_info(plans)")}:
            conn.execute("ALTER TABLE plans ADD COLUMN order_json TEXT")
        if "is_extra" not in {r["name"] for r in conn.execute("PRAGMA table_info(meal_items)")}:
            conn.execute("ALTER TABLE meal_items ADD COLUMN is_extra INTEGER DEFAULT 0")
        conn.execute("DELETE FROM meal_items WHERE log_id NOT IN (SELECT id FROM meal_logs)")
        conn.execute("DELETE FROM photos WHERE item_id NOT IN (SELECT id FROM meal_items)")
        profile_columns = {row["name"] for row in conn.execute("PRAGMA table_info(profiles)")}
        if "training_days" not in profile_columns:
            conn.execute("ALTER TABLE profiles ADD COLUMN training_days TEXT DEFAULT ''")
        for meal in ("breakfast", "lunch", "dinner"):
            column = f"canteen_{meal}"
            if column not in profile_columns:
                conn.execute(f"ALTER TABLE profiles ADD COLUMN {column} TEXT")
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(meal_logs)")}
        if "photo_path" not in columns:
            conn.execute("ALTER TABLE meal_logs ADD COLUMN photo_path TEXT")
        if "memo" not in columns:
            conn.execute("ALTER TABLE meal_logs ADD COLUMN memo TEXT DEFAULT ''")
        if "outside" not in columns:
            conn.execute("ALTER TABLE meal_logs ADD COLUMN outside INTEGER DEFAULT 0")
