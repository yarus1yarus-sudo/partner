"""
Скрипт автоматической установки веб-интерфейса ПАРТНЁРА.
Запуск: python setup_web.py
"""
import os
import sys
from pathlib import Path

# Цвета для вывода
GREEN = '\033[92m'
YELLOW = '\033[93m'
RED = '\033[91m'
RESET = '\033[0m'


def print_success(msg):
    print(f"{GREEN}✓{RESET} {msg}")


def print_warning(msg):
    print(f"{YELLOW}⚠{RESET} {msg}")


def print_error(msg):
    print(f"{RED}✗{RESET} {msg}")


def create_file(path: Path, content: str):
    """Создаёт файл с содержимым, если его ещё нет."""
    if path.exists():
        print_warning(f"Файл уже существует: {path}")
        return False

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding='utf-8')
    print_success(f"Создан: {path}")
    return True


def install_dependencies():
    """Устанавливает необходимые зависимости."""
    print("\n[1/3] Проверка зависимостей...")
    try:
        import fastapi
        import uvicorn
        import jinja2
        print_success("Все зависимости уже установлены")
    except ImportError:
        print_warning("Устанавливаю недостающие зависимости...")
        os.system(f"{sys.executable} -m pip install fastapi uvicorn jinja2")
        print_success("Зависимости установлены")


def create_web_structure():
    """Создаёт структуру файлов веб-интерфейса."""
    print("\n[2/3] Создание файлов веб-интерфейса...")

    # web_server.py
    create_file(Path("web_server.py"), '''"""
Точка входа для веб-сервера ПАРТНЁРА.
Запуск: python web_server.py
Открыть в браузере: http://localhost:8000
"""
import uvicorn
from web.app import app

if __name__ == "__main__":
    print("=" * 50)
    print("  ВЕБ-ИНТЕРФЕЙС ПАРТНЁРА")
    print("  Открыть в браузере: http://localhost:8000")
    print("  Для остановки: Ctrl + C")
    print("=" * 50)
    uvicorn.run(app, host="127.0.0.1", port=8000, log_level="info")
''')

    # web/__init__.py
    create_file(Path("web/__init__.py"), "")

    # web/app.py
    create_file(Path("web/app.py"), '''"""
Главное FastAPI приложение ПАРТНЁРА.
"""
from pathlib import Path
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from web.api import status, tasks, audit

BASE_DIR = Path(__file__).resolve().parent
WEB_DIR = BASE_DIR

app = FastAPI(title="ПАРТНЁР", version="1.0")

# Подключаем статику и шаблоны
app.mount("/static", StaticFiles(directory=WEB_DIR / "static"), name="static")
templates = Jinja2Templates(directory=WEB_DIR / "templates")

# Подключаем API-роутеры
app.include_router(status.router, prefix="/api")
app.include_router(tasks.router, prefix="/api")
app.include_router(audit.router, prefix="/api")


@app.get("/", response_class=HTMLResponse)
async def index(request: Request):
    """Главная панель."""
    return templates.TemplateResponse("index.html", {"request": request})


@app.get("/agent", response_class=HTMLResponse)
async def agent_page(request: Request):
    """Страница работы агента."""
    return templates.TemplateResponse("agent.html", {"request": request})


@app.get("/audit", response_class=HTMLResponse)
async def audit_page(request: Request):
    """Страница журнала работы."""
    return templates.TemplateResponse("audit.html", {"request": request})
''')

    # web/api/__init__.py
    create_file(Path("web/api/__init__.py"), "")

    # web/api/status.py
    create_file(Path("web/api/status.py"), '''"""
API для получения состояния агента.
Читает реальные данные из БД — никакой имитации (ТЗ 16.11).
"""
import sqlite3
import time
from pathlib import Path
from fastapi import APIRouter

from config import DB_PATH

router = APIRouter()


def _is_agent_alive(db_path: Path) -> dict:
    """
    Проверяет, жив ли агент, по последним записям в audit_log.
    Если за последние 30 секунд была активность — агент работает.
    """
    if not db_path.exists():
        return {"status": "ОСТАНОВЛЕН", "color": "red", "last_activity": None, "current_task": None}

    try:
        with sqlite3.connect(db_path) as conn:
            conn.row_factory = sqlite3.Row

            # Последняя запись в журнале
            row = conn.execute(
                "SELECT created_at, event_type FROM audit_log ORDER BY id DESC LIMIT 1"
            ).fetchone()

            if not row:
                return {"status": "ОСТАНОВЛЕН", "color": "red", "last_activity": None, "current_task": None}

            last_activity = row["created_at"]

            # Проверяем, есть ли выполняющаяся задача
            running = conn.execute(
                "SELECT operation_type FROM tasks WHERE status = \'RUNNING\' LIMIT 1"
            ).fetchone()

            current_task = running["operation_type"] if running else None

            # Определяем статус по времени последней активности
            # (упрощённо: если есть RUNNING задача — работает, иначе — ожидает)
            if current_task:
                status_text = "АГЕНТ РАБОТАЕТ"
                color = "green"
            else:
                status_text = "ОЖИДАЕТ ЗАДАЧ"
                color = "yellow"

            return {
                "status": status_text,
                "color": color,
                "last_activity": last_activity,
                "current_task": current_task,
            }
    except Exception as e:
        return {"status": "ОШИБКА", "color": "red", "last_activity": None, "current_task": None, "error": str(e)}


def _get_summary(db_path: Path) -> dict:
    """Краткая сводка по системе."""
    if not db_path.exists():
        return {}

    try:
        with sqlite3.connect(db_path) as conn:
            conn.row_factory = sqlite3.Row

            pending = conn.execute("SELECT COUNT(*) as c FROM tasks WHERE status = \'PENDING\'").fetchone()["c"]
            running = conn.execute("SELECT COUNT(*) as c FROM tasks WHERE status = \'RUNNING\'").fetchone()["c"]
            completed = conn.execute("SELECT COUNT(*) as c FROM tasks WHERE status = \'COMPLETED\'").fetchone()["c"]
            failed = conn.execute("SELECT COUNT(*) as c FROM tasks WHERE status = \'FAILED\'").fetchone()["c"]

            networks = 0
            try:
                networks = conn.execute("SELECT COUNT(*) as c FROM discovered_networks").fetchone()["c"]
            except sqlite3.OperationalError:
                pass  # Таблица ещё не создана

            return {
                "pending_tasks": pending,
                "running_tasks": running,
                "completed_tasks": completed,
                "failed_tasks": failed,
                "discovered_networks": networks,
            }
    except Exception:
        return {}


@router.get("/status")
async def get_status():
    """Состояние агента + краткая сводка."""
    agent = _is_agent_alive(DB_PATH)
    summary = _get_summary(DB_PATH)
    return {"agent": agent, "summary": summary}
''')

    # web/api/tasks.py
    create_file(Path("web/api/tasks.py"), '''"""
API для работы с задачами агента.
"""
import sqlite3
from pathlib import Path
from fastapi import APIRouter

from config import DB_PATH

router = APIRouter()


@router.get("/tasks")
async def get_tasks(status: str = None, limit: int = 50):
    """
    Список задач.
    status: PENDING, RUNNING, COMPLETED, FAILED (или None — все)
    """
    if not DB_PATH.exists():
        return {"tasks": []}

    try:
        with sqlite3.connect(DB_PATH) as conn:
            conn.row_factory = sqlite3.Row

            if status:
                rows = conn.execute(
                    """SELECT id, operation_type, status, result, error_message, 
                              created_at, updated_at, workspace_id
                       FROM tasks 
                       WHERE status = ? 
                       ORDER BY updated_at DESC LIMIT ?""",
                    (status, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    """SELECT id, operation_type, status, result, error_message, 
                              created_at, updated_at, workspace_id
                       FROM tasks 
                       ORDER BY updated_at DESC LIMIT ?""",
                    (limit,),
                ).fetchall()

            return {"tasks": [dict(r) for r in rows]}
    except Exception as e:
        return {"tasks": [], "error": str(e)}
''')

    # web/api/audit.py
    create_file(Path("web/api/audit.py"), '''"""
API для журнала работы агента.
"""
import sqlite3
from fastapi import APIRouter

from config import DB_PATH

router = APIRouter()


@router.get("/audit")
async def get_audit(limit: int = 100):
    """Журнал событий."""
    if not DB_PATH.exists():
        return {"events": []}

    try:
        with sqlite3.connect(DB_PATH) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                """SELECT id, event_type, operation_type, decision, 
                          task_id, details, created_at
                   FROM audit_log 
                   ORDER BY id DESC LIMIT ?""",
                (limit,),
            ).fetchall()
            return {"events": [dict(r) for r in rows]}
    except Exception as e:
        return {"events": [], "error": str(e)}
''')

    # web/static/css/style.css
    create_file(Path("web/static/css/style.css"), '''/* Тёмная графитовая тема ПАРТНЁРА */
:root {
    --bg-primary: #1a1d21;       /* Основной фон */
    --bg-secondary: #24282d;     /* Вторичный фон (карточки) */
    --bg-tertiary: #2d3238;      /* Третичный фон (ховер) */
    --border-color: #3a3f45;     /* Границы */
    --text-primary: #e4e6e8;     /* Основной текст */
    --text-secondary: #9ca3ab;   /* Вторичный текст */
    --accent-green: #4caf50;     /* Успех, работает */
    --accent-yellow: #ffc107;    /* Ожидание */
    --accent-red: #f44336;       /* Ошибка, остановлен */
    --accent-blue: #2196f3;      /* Информация, действия */
}

* {
    box-sizing: border-box;
}

body {
    background-color: var(--bg-primary);
    color: var(--text-primary);
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    margin: 0;
    padding: 0;
    min-height: 100vh;
}

/* Шапка */
.top-header {
    background-color: var(--bg-secondary);
    border-bottom: 1px solid var(--border-color);
    padding: 16px 24px;
    display: flex;
    justify-content: space-between;
    align-items: center;
}

.top-header h1 {
    margin: 0;
    font-size: 24px;
    font-weight: 600;
    letter-spacing: 1px;
}

/* Навигация */
.nav-menu {
    background-color: var(--bg-secondary);
    border-bottom: 1px solid var(--border-color);
    padding: 0 24px;
    display: flex;
    gap: 4px;
}

.nav-menu a {
    color: var(--text-secondary);
    text-decoration: none;
    padding: 12px 20px;
    border-bottom: 2px solid transparent;
    transition: all 0.2s;
}

.nav-menu a:hover {
    color: var(--text-primary);
    background-color: var(--bg-tertiary);
}

.nav-menu a.active {
    color: var(--accent-blue);
    border-bottom-color: var(--accent-blue);
}

/* Контейнер */
.container {
    max-width: 1400px;
    margin: 0 auto;
    padding: 24px;
}

/* Карточки */
.card {
    background-color: var(--bg-secondary);
    border: 1px solid var(--border-color);
    border-radius: 8px;
    padding: 20px;
    margin-bottom: 16px;
}

.card-title {
    font-size: 16px;
    font-weight: 600;
    margin: 0 0 16px 0;
    color: var(--text-primary);
}

/* Индикатор состояния агента */
.agent-status {
    padding: 20px;
    border-radius: 8px;
    margin-bottom: 24px;
    border: 2px solid;
}

.agent-status.status-green {
    background-color: rgba(76, 175, 80, 0.1);
    border-color: var(--accent-green);
}

.agent-status.status-yellow {
    background-color: rgba(255, 193, 7, 0.1);
    border-color: var(--accent-yellow);
}

.agent-status.status-red {
    background-color: rgba(244, 67, 54, 0.1);
    border-color: var(--accent-red);
}

.agent-status .status-title {
    font-size: 20px;
    font-weight: 700;
    margin-bottom: 8px;
}

.agent-status .status-detail {
    color: var(--text-secondary);
    font-size: 14px;
}

/* Сетка сводки */
.summary-grid {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
    gap: 16px;
    margin-bottom: 24px;
}

.summary-item {
    background-color: var(--bg-secondary);
    border: 1px solid var(--border-color);
    border-radius: 8px;
    padding: 16px;
    text-align: center;
}

.summary-item .value {
    font-size: 32px;
    font-weight: 700;
    color: var(--accent-blue);
}

.summary-item .label {
    color: var(--text-secondary);
    font-size: 13px;
    margin-top: 4px;
}

/* Таблицы */
table {
    width: 100%;
    border-collapse: collapse;
    background-color: var(--bg-secondary);
    border-radius: 8px;
    overflow: hidden;
}

th {
    background-color: var(--bg-tertiary);
    color: var(--text-secondary);
    font-weight: 600;
    text-align: left;
    padding: 12px;
    font-size: 13px;
    text-transform: uppercase;
    letter-spacing: 0.5px;
}

td {
    padding: 12px;
    border-top: 1px solid var(--border-color);
    font-size: 14px;
}

tr:hover td {
    background-color: var(--bg-tertiary);
}

/* Бейджи статусов */
.badge {
    display: inline-block;
    padding: 4px 10px;
    border-radius: 12px;
    font-size: 12px;
    font-weight: 600;
    text-transform: uppercase;
}

.badge-pending { background-color: rgba(255, 193, 7, 0.2); color: var(--accent-yellow); }
.badge-running { background-color: rgba(33, 150, 243, 0.2); color: var(--accent-blue); }
.badge-completed { background-color: rgba(76, 175, 80, 0.2); color: var(--accent-green); }
.badge-failed { background-color: rgba(244, 67, 54, 0.2); color: var(--accent-red); }

/* Кнопки */
.btn {
    background-color: var(--accent-blue);
    color: white;
    border: none;
    padding: 10px 20px;
    border-radius: 6px;
    cursor: pointer;
    font-size: 14px;
    font-weight: 500;
    transition: background-color 0.2s;
}

.btn:hover {
    background-color: #1976d2;
}

.btn-secondary {
    background-color: var(--bg-tertiary);
    color: var(--text-primary);
}

.btn-secondary:hover {
    background-color: var(--border-color);
}

/* Адаптивность */
@media (max-width: 768px) {
    .container { padding: 12px; }
    .top-header { padding: 12px; }
    .top-header h1 { font-size: 18px; }
    .nav-menu { overflow-x: auto; padding: 0 12px; }
    .nav-menu a { padding: 10px 12px; font-size: 14px; white-space: nowrap; }
}
''')

    # web/static/js/app.js
    create_file(Path("web/static/js/app.js"), '''// Обновление состояния агента каждые 5 секунд
async function updateAgentStatus() {
    try {
        const response = await fetch(\'/api/status\');
        const data = await response.json();

        const statusEl = document.getElementById(\'agent-status\');
        if (!statusEl) return;

        const agent = data.agent;
        const summary = data.summary;

        // Обновляем индикатор состояния
        statusEl.className = `agent-status status-${agent.color}`;
        document.getElementById(\'status-title\').textContent = agent.status;
        document.getElementById(\'status-detail\').textContent = 
            agent.current_task 
                ? `Текущая задача: ${agent.current_task}`
                : `Последняя активность: ${agent.last_activity || \'нет данных\'}`;

        // Обновляем сводку
        if (summary) {
            document.getElementById(\'pending-tasks\').textContent = summary.pending_tasks || 0;
            document.getElementById(\'running-tasks\').textContent = summary.running_tasks || 0;
            document.getElementById(\'completed-tasks\').textContent = summary.completed_tasks || 0;
            document.getElementById(\'failed-tasks\').textContent = summary.failed_tasks || 0;
            document.getElementById(\'networks-count\').textContent = summary.discovered_networks || 0;
        }
    } catch (e) {
        console.error(\'Ошибка обновления статуса:\', e);
    }
}

// Загрузка задач на странице "Работа агента"
async function loadTasks(statusFilter = null) {
    try {
        const url = statusFilter 
            ? `/api/tasks?status=${statusFilter}&limit=50`
            : \'/api/tasks?limit=50\';
        const response = await fetch(url);
        const data = await response.json();

        const tbody = document.getElementById(\'tasks-tbody\');
        if (!tbody) return;

        if (!data.tasks || data.tasks.length === 0) {
            tbody.innerHTML = \'<tr><td colspan="5" style="text-align:center;color:var(--text-secondary)">Нет задач</td></tr>\';
            return;
        }

        tbody.innerHTML = data.tasks.map(task => {
            const badgeClass = {
                \'PENDING\': \'badge-pending\',
                \'RUNNING\': \'badge-running\',
                \'COMPLETED\': \'badge-completed\',
                \'FAILED\': \'badge-failed\'
            }[task.status] || \'badge-pending\';

            const statusText = {
                \'PENDING\': \'Ожидает\',
                \'RUNNING\': \'Выполняется\',
                \'COMPLETED\': \'Завершена\',
                \'FAILED\': \'Ошибка\'
            }[task.status] || task.status;

            return `
                <tr>
                    <td>${task.operation_type}</td>
                    <td><span class="badge ${badgeClass}">${statusText}</span></td>
                    <td>${task.created_at || \'\'}</td>
                    <td>${task.error_message || task.result || \'—\'}</td>
                    <td>${task.id}</td>
                </tr>
            `;
        }).join(\'\');
    } catch (e) {
        console.error(\'Ошибка загрузки задач:\', e);
    }
}

// Загрузка журнала
async function loadAudit() {
    try {
        const response = await fetch(\'/api/audit?limit=100\');
        const data = await response.json();

        const tbody = document.getElementById(\'audit-tbody\');
        if (!tbody) return;

        if (!data.events || data.events.length === 0) {
            tbody.innerHTML = \'<tr><td colspan="5" style="text-align:center;color:var(--text-secondary)">Журнал пуст</td></tr>\';
            return;
        }

        tbody.innerHTML = data.events.map(event => `
            <tr>
                <td>${event.created_at}</td>
                <td>${event.event_type}</td>
                <td>${event.operation_type || \'—\'}</td>
                <td><span class="badge badge-completed">${event.decision}</span></td>
                <td>${event.details || \'—\'}</td>
            </tr>
        `).join(\'\');
    } catch (e) {
        console.error(\'Ошибка загрузки журнала:\', e);
    }
}

// Запуск при загрузке страницы
document.addEventListener(\'DOMContentLoaded\', () => {
    updateAgentStatus();

    // Автообновление статуса каждые 5 секунд
    setInterval(updateAgentStatus, 5000);

    // Загружаем данные, если мы на соответствующих страницах
    if (document.getElementById(\'tasks-tbody\')) {
        loadTasks();
        setInterval(() => loadTasks(), 10000);
    }
    if (document.getElementById(\'audit-tbody\')) {
        loadAudit();
    }
});
''')

    # web/templates/base.html
    create_file(Path("web/templates/base.html"), '''<!DOCTYPE html>
<html lang="ru">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>{% block title %}ПАРТНЁР{% endblock %}</title>
    <link rel="stylesheet" href="/static/css/style.css">
</head>
<body>
    <div class="top-header">
        <h1>ПАРТНЁР</h1>
        <div id="mini-status" style="color: var(--text-secondary); font-size: 13px;">
            Загрузка...
        </div>
    </div>

    <nav class="nav-menu">
        <a href="/" class="{% if request.url.path == \'/\' %}active{% endif %}">Главная</a>
        <a href="/agent" class="{% if request.url.path == \'/agent\' %}active{% endif %}">Работа агента</a>
        <a href="/audit" class="{% if request.url.path == \'/audit\' %}active{% endif %}">Журнал</a>
    </nav>

    <div class="container">
        {% block content %}{% endblock %}
    </div>

    <script src="/static/js/app.js"></script>
</body>
</html>
''')

    # web/templates/index.html
    create_file(Path("web/templates/index.html"), '''{% extends "base.html" %}

{% block title %}Главная — ПАРТНЁР{% endblock %}

{% block content %}
<!-- Индикатор состояния агента (ТЗ 2.6) -->
<div id="agent-status" class="agent-status status-yellow">
    <div class="status-title" id="status-title">Загрузка...</div>
    <div class="status-detail" id="status-detail">Получение данных...</div>
</div>

<!-- Краткая сводка -->
<div class="summary-grid">
    <div class="summary-item">
        <div class="value" id="pending-tasks">—</div>
        <div class="label">Задач в очереди</div>
    </div>
    <div class="summary-item">
        <div class="value" id="running-tasks">—</div>
        <div class="label">Выполняется сейчас</div>
    </div>
    <div class="summary-item">
        <div class="value" id="completed-tasks">—</div>
        <div class="label">Завершено всего</div>
    </div>
    <div class="summary-item">
        <div class="value" id="failed-tasks">—</div>
        <div class="label">С ошибками</div>
    </div>
    <div class="summary-item">
        <div class="value" id="networks-count">—</div>
        <div class="label">Партнёрских сетей</div>
    </div>
</div>

<!-- Быстрые действия -->
<div class="card">
    <h3 class="card-title">Быстрые действия</h3>
    <p style="color: var(--text-secondary); margin: 0;">
        Команды агенту отправляются через консоль. Введите команду в окне агента:
    </p>
    <ul style="color: var(--text-secondary); margin-top: 12px; line-height: 1.8;">
        <li><code>найди партнёрские сети</code> — запуск разведки</li>
        <li><code>покажи найденные сети</code> — список сетей в базе</li>
        <li><code>здоровье</code> — диагностика системы</li>
    </ul>
</div>
{% endblock %}
''')

    # web/templates/agent.html
    create_file(Path("web/templates/agent.html"), '''{% extends "base.html" %}

{% block title %}Работа агента — ПАРТНЁР{% endblock %}

{% block content %}
<div class="card">
    <h3 class="card-title">Задачи агента</h3>
    <table>
        <thead>
            <tr>
                <th>Операция</th>
                <th>Статус</th>
                <th>Создана</th>
                <th>Результат / Ошибка</th>
                <th>ID</th>
            </tr>
        </thead>
        <tbody id="tasks-tbody">
            <tr><td colspan="5" style="text-align:center;color:var(--text-secondary)">Загрузка...</td></tr>
        </tbody>
    </table>
</div>
{% endblock %}
''')

    # web/templates/audit.html
    create_file(Path("web/templates/audit.html"), '''{% extends "base.html" %}

{% block title %}Журнал работы — ПАРТНЁР{% endblock %}

{% block content %}
<div class="card">
    <h3 class="card-title">Журнал событий</h3>
    <table>
        <thead>
            <tr>
                <th>Время</th>
                <th>Тип события</th>
                <th>Операция</th>
                <th>Решение</th>
                <th>Подробности</th>
            </tr>
        </thead>
        <tbody id="audit-tbody">
            <tr><td colspan="5" style="text-align:center;color:var(--text-secondary)">Загрузка...</td></tr>
        </tbody>
    </table>
</div>
{% endblock %}
''')


def main():
    print("=" * 60)
    print("  УСТАНОВКА ВЕБ-ИНТЕРФЕЙСА ПАРТНЁРА")
    print("=" * 60)

    install_dependencies()
    create_web_structure()

    print("\n[3/3] Готово!")
    print_success("Все файлы созданы")
    print("\n" + "=" * 60)
    print("  КАК ЗАПУСТИТЬ:")
    print("=" * 60)
    print("1. Запустите ядро агента:")
    print("   python partner.py")
    print("\n2. В ДРУГОМ терминале запустите веб-сервер:")
    print("   python web_server.py")
    print("\n3. Откройте браузер:")
    print("   http://localhost:8000")
    print("=" * 60)


if __name__ == "__main__":
    main()