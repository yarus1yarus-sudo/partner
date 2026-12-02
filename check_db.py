from storage.database import get_connection
from pathlib import Path

DB_PATH = Path('data/partner.db')
conn = get_connection(DB_PATH)

try:
    rows = conn.execute("SELECT offer_id, title, official_url, price_rub FROM partner_offers WHERE workspace_id=1").fetchall()
    print("--- ?????? ? ???? ---")
    if not rows:
        print("(?????? ????)")
    for r in rows:
        print(f"ID: {r['offer_id']}")
        print(f"   ????????: {r['title']}")
        print(f"   URL:      {r['official_url']}")
        print(f"   ????:     {r['price_rub']} RUB")
        print("-" * 30)
finally:
    conn.close()
