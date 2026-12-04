"""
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
