from storage.database import get_connection
from pathlib import Path
import sqlite3

DB_PATH = Path('data/partner.db')

def create_scout_table():
    conn = get_connection(DB_PATH)
    cursor = conn.cursor()
    
    # ??????? ???????, ???? ?? ???
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS discovered_networks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            workspace_id INTEGER NOT NULL,
            source_name TEXT NOT NULL,
            network_title TEXT NOT NULL,
            official_url TEXT NOT NULL,
            commission_model TEXT,
            payout_currency TEXT DEFAULT 'RUB',
            rf_support_status TEXT DEFAULT 'UNKNOWN',
            api_available BOOLEAN DEFAULT 0,
            research_date DATETIME DEFAULT CURRENT_TIMESTAMP,
            connection_status TEXT DEFAULT 'DISCOVERED',
            auth_token_hash TEXT,
            last_error_message TEXT,
            UNIQUE(workspace_id, official_url)
        )
    ''')
    
    conn.commit()
    print("[OK] ??????? 'discovered_networks' ??????.")
    conn.close()

if __name__ == '__main__':
    create_scout_table()
