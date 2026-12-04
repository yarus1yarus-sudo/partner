"""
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