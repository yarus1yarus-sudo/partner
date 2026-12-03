import sqlite3
from pathlib import Path

db_path = Path("data/partner.db")

if db_path.exists():
    print(f"Подключение к базе: {db_path}")
    conn = sqlite3.connect(db_path)
    # Удаляем устаревшую таблицу разведки
    conn.execute("DROP TABLE IF EXISTS discovered_networks")
    conn.commit()
    conn.close()
    print("✅ Таблица 'discovered_networks' успешно удалена.")
    print("Теперь запустите 'python partner.py' и введите 'найди партнёрские сети'.")
    print("Агент сам создаст таблицу с правильными колонками.")
else:
    print("❌ Файл базы данных data/partner.db не найден.")