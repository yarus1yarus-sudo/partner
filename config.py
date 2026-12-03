import configparser
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
LOGS_DIR = BASE_DIR / "logs"

DB_PATH = DATA_DIR / "partner.db"
LOG_FILE = LOGS_DIR / "agent.log"

DEFAULT_MARKET = "RU"
DEFAULT_CURRENCY = "RUB"
HEARTBEAT_INTERVAL_SEC = 5

# --- ?????? ??????? ?? config.ini (???????????? ??????) ---
_config_parser = configparser.ConfigParser()
_config_file = BASE_DIR / "config.ini"

if _config_file.exists():
    # ?????????? utf-8-sig ??? ??????????????? ???????? BOM
    with open(_config_file, 'r', encoding='utf-8-sig') as f:
        content = f.read()
    # ????????? ?????? ???????? ? ??????
    _config_parser.read_string(content)
else:
    print(f"[CONFIG] ???? {_config_file} ?? ??????. ?????? ?????????...")
    _config_parser['SYSTEM'] = {
        'default_autonomy_mode': 'AUTOMATIC',
        'paid_spending_allowed': 'False',
        'max_budget_rub': '0'
    }
    _config_parser['TESTING'] = {
        'is_test_mode': 'True',
        'test_network_name': 'TestNetwork',
        'test_network_url': 'https://example.com'
    }
    # ????????? ????? ?????? ??? BOM
    with open(_config_file, 'w', encoding='utf-8') as f_out:
        _config_parser.write(f_out)

def get_setting(section: str, key: str, fallback=None):
    """?????????? ????????? ?????????."""
    try:
        val = _config_parser.get(section, key)
        if val.lower() == 'true': return True
        if val.lower() == 'false': return False
        try: return int(val)
        except ValueError: pass
        try: return float(val)
        except ValueError: pass
        return val
    except (KeyError, configparser.NoSectionError):
        return fallback

# ???????????? ?????????? ??????????
PAID_MODE_ENABLED_BY_DEFAULT = get_setting('SYSTEM', 'paid_spending_allowed', False)
MAX_BUDGET_RUB = get_setting('SYSTEM', 'max_budget_rub', 0.0)
IS_TEST_MODE = get_setting('TESTING', 'is_test_mode', False)
TEST_NETWORK_NAME = get_setting('TESTING', 'test_network_name', 'TestNetwork')
TEST_NETWORK_URL = get_setting('TESTING', 'test_network_url', 'https://example.com')
DEFAULT_AUTONOMY_MODE = get_setting('SYSTEM', 'default_autonomy_mode', 'AUTOMATIC')

YANDEX_GPT_API_KEY = get_setting('YANDEX_GPT', 'api_key', '')
YANDEX_GPT_FOLDER_ID = get_setting('YANDEX_GPT', 'folder_id', '')
YANDEX_GPT_PAID_ENABLED = get_setting('YANDEX_GPT', 'paid_enabled', False)

# --- Yandex Search API
YANDEX_SEARCH_API_KEY = get_setting('YANDEX_SEARCH', 'api_key', '')
YANDEX_SEARCH_USER_ID = get_setting('YANDEX_SEARCH', 'user_id', '')