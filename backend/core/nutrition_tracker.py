"""Nutrition & Health Tracker Engine for Astryx.

Features:
- Meal logging (`logMeal` tool)
- Calorie, protein, carb, fat macro estimation
- SQLite persistent storage
- Daily nutritional budget status
"""

from __future__ import annotations

import os
import sqlite3
import time
from typing import Dict, List, Optional
import structlog

logger = structlog.get_logger(__name__)

DB_PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "nutrition.db")
os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)


class NutritionTracker:
    def __init__(self):
        self._init_db()

    def _init_db(self):
        conn = sqlite3.connect(DB_PATH)
        cursor = conn.cursor()
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS meal_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp REAL,
                date_str TEXT,
                meal_description TEXT,
                calories INTEGER,
                protein INTEGER,
                carbs INTEGER,
                fats INTEGER
            )
        """)
        conn.commit()
        conn.close()

    def estimate_macros(self, meal: str) -> dict:
        """Estimate calories & macros based on common meal keywords."""
        meal_lower = meal.lower()
        calories = 350
        protein = 20
        carbs = 35
        fats = 12

        if "pizza" in meal_lower:
            calories = 650; protein = 25; carbs = 75; fats = 28
        elif "chicken" in meal_lower or "protein" in meal_lower:
            calories = 450; protein = 40; carbs = 30; fats = 14
        elif "salad" in meal_lower:
            calories = 250; protein = 12; carbs = 18; fats = 15
        elif "burger" in meal_lower:
            calories = 700; protein = 32; carbs = 55; fats = 36
        elif "egg" in meal_lower or "breakfast" in meal_lower:
            calories = 380; protein = 22; carbs = 25; fats = 20
        elif "rice" in meal_lower or "bowl" in meal_lower:
            calories = 520; protein = 28; carbs = 65; fats = 16

        return {
            "calories": calories,
            "protein": protein,
            "carbs": carbs,
            "fats": fats
        }

    def log_meal(self, meal_description: str, custom_calories: Optional[int] = None) -> dict:
        """Record meal entry into SQLite database."""
        macros = self.estimate_macros(meal_description)
        cals = custom_calories if custom_calories is not None else macros["calories"]
        
        now = time.time()
        date_str = time.strftime("%Y-%m-%d")

        conn = sqlite3.connect(DB_PATH)
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO meal_logs (timestamp, date_str, meal_description, calories, protein, carbs, fats)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (now, date_str, meal_description, cals, macros["protein"], macros["carbs"], macros["fats"]))
        conn.commit()
        conn.close()

        logger.info("Meal logged successfully", meal=meal_description, calories=cals)
        return {
            "status": "success",
            "meal": meal_description,
            "calories": cals,
            "protein": macros["protein"],
            "carbs": macros["carbs"],
            "fats": macros["fats"],
            "date": date_str
        }

    def get_today_summary(self) -> dict:
        date_str = time.strftime("%Y-%m-%d")
        conn = sqlite3.connect(DB_PATH)
        cursor = conn.cursor()
        cursor.execute("""
            SELECT meal_description, calories, protein, carbs, fats
            FROM meal_logs WHERE date_str = ? ORDER BY timestamp ASC
        """, (date_str,))
        rows = cursor.fetchall()
        conn.close()

        total_calories = sum(r[1] for r in rows)
        total_protein = sum(r[2] for r in rows)
        total_carbs = sum(r[3] for r in rows)
        total_fats = sum(r[4] for r in rows)

        return {
            "date": date_str,
            "total_calories": total_calories,
            "target_calories": 2000,
            "total_protein": total_protein,
            "total_carbs": total_carbs,
            "total_fats": total_fats,
            "meals": [{"meal": r[0], "calories": r[1], "protein": r[2], "carbs": r[3], "fats": r[4]} for r in rows]
        }


nutrition_tracker = NutritionTracker()
