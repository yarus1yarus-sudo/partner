from storage.database import get_connection
from pathlib import Path

DB_PATH = Path('data/partner.db')

conn = get_connection(DB_PATH)
try:
    conn.execute("UPDATE workspaces SET autonomy_mode='AUTOMATIC' WHERE id=1")
    conn.commit()
    print('[OK] ????? ??????? ?? AUTOMATIC ??? ???????? ???????????? #1')
except Exception as e:
    print(f'[ERROR] {e}')
finally:
    conn.close()
