from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
LOGS_DIR = BASE_DIR / "logs"

DB_PATH = DATA_DIR / "partner.db"
LOG_FILE = LOGS_DIR / "agent.log"

DEFAULT_MARKET = "RU"
DEFAULT_CURRENCY = "RUB"
PAID_MODE_ENABLED_BY_DEFAULT = False
HEARTBEAT_INTERVAL_SEC = 5