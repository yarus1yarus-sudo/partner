from storage.database import get_connection
from pathlib import Path
import sqlite3

DB_PATH = Path('data/partner.db')

def migrate_scout_tables():
    conn = get_connection(DB_PATH)
    cursor = conn.cursor()
    
    # 1. ??????? ????????? ????? (?????? RESEARCHED, CONNECTED, FAILED)
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS discovered_networks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            workspace_id INTEGER NOT NULL,
            source_name TEXT NOT NULL, -- ?????? ????? (Admitad, Site, etc.)
            network_title TEXT NOT NULL,
            official_url TEXT NOT NULL,
            commission_model TEXT, -- % ??? ????
            payout_currency TEXT DEFAULT 'RUB',
            rf_support_status TEXT DEFAULT 'UNKNOWN', -- YES/NO/UNKNOWN
            api_available BOOLEAN DEFAULT 0,
            research_date DATETIME DEFAULT CURRENT_TIMESTAMP,
            connection_status TEXT DEFAULT 'DISCOVERED', -- DISCOVERED, CONNECTED, FAILED, MANUAL_REQUIRED
            auth_token_hash TEXT, -- ??????? ???, ?? ??? ?????!
            last_error_message TEXT,
            UNIQUE(workspace_id, official_url)
        )
    ''')
    
    # 2. ??????? ??????? ?? ????? (Queue ??? Scout)
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS scout_tasks (
            task_id TEXT PRIMARY KEY,
            workspace_id INTEGER NOT NULL,
            search_query TEXT, -- ????????: 'electronics partners ru'
            status TEXT DEFAULT 'PENDING', -- PENDING, RUNNING, COMPLETED, FAILED
            results_count INTEGER DEFAULT 0,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            completed_at DATETIME
        )
    ''')

    conn.commit()
    print("[MIGRATION] Tables 'discovered_networks' and 'scout_tasks' created.")
    conn.close()

if __name__ == '__main__':
    migrate_scout_tables()
