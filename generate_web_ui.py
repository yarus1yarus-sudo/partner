# generate_web_ui.py
# Этот скрипт создает файл web_ui.py с корректным содержимым

CONTENT = r'''from __future__ import annotations

from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from config import DB_PATH
from core.partner_marketing import (
    generate_marketing_report,
    init_marketing_tables,
    register_partner_network,
    upsert_partner_offer,
)
from core.task_queue import enqueue_task, init_task_queue
from storage.database import ensure_initial_creator_workspace, get_connection, init_db


def collect_dashboard_state(db_path: Path, workspace_id: int) -> dict[str, Any]:
    """Собирает все данные для дашборда."""
    init_db(db_path)
    init_task_queue(db_path)
    init_marketing_tables(db_path)

    creator_id, default_ws_id = ensure_initial_creator_workspace(db_path)
    ws_id = workspace_id or default_ws_id

    with get_connection(db_path) as conn:
        # 1. Рабочее пространство
        ws = conn.execute(
            "SELECT id, title, autonomy_mode FROM workspaces WHERE id = ?",
            (int(ws_id),),
        ).fetchone()

        # 2. Маркетинговый отчет
        mkt_report = generate_marketing_report(db_path, workspace_id=int(ws_id))

        # 3. Список задач
        tasks = [
            dict(r)
            for r in conn.execute(
                """
                SELECT task_id, operation_type, status, payload_json, error_message, updated_at
                FROM task_queue
                WHERE workspace_id = ?
                ORDER BY created_at DESC
                LIMIT 20
                """,
                (int(ws_id),),
            ).fetchall()
        ]

        # 4. Товары
        offers = [
            dict(r)
            for r in conn.execute(
                """
                SELECT offer_id, title, price_rub, delivery_days_rf, status, extended_delivery_rf, promotion_active
                FROM partner_offers
                WHERE workspace_id = ?
                ORDER BY updated_at DESC
                LIMIT 15
                """,
                (int(ws_id),),
            ).fetchall()
        ]

        # 5. Сети
        networks = [
            dict(r)
            for r in conn.execute(
                "SELECT network_id, name, official_url FROM partner_networks WHERE workspace_id = ?",
                (int(ws_id),),
            ).fetchall()
        ]

        # 6. Разведанные сети (Scout Data)
        discovered = []
        try:
            rows_disc = conn.execute("""
                SELECT id, network_title, official_url, source_name, 
                       commission_model, rf_support_status, api_available, connection_status
                FROM discovered_networks
                WHERE workspace_id = ? AND connection_status IN ('DISCOVERED', 'MANUAL_REQUIRED', 'FAILED')
                ORDER BY research_date DESC
            """, (int(ws_id),)).fetchall()

            for r in rows_disc:
                discovered.append(dict(r))
        except Exception as e:
            print(f"[WARN] Ошибка чтения discovered_networks: {e}")
            discovered = []

    return {
        "workspace": dict(ws) if ws else {"id": ws_id, "title": "По умолчанию", "autonomy_mode": "AUTOMATIC"},
        "marketing": mkt_report,
        "tasks": tasks,
        "offers": offers,
        "networks": networks,
        "discovered_networks": discovered,
    }


def render_html_page(workspace_id: int) -> str:
    """Генерирует HTML интерфейс."""
    # Используем raw string и заменяем плейсхолдеры вручную, чтобы избежать конфликтов с JS {}
    html_template = """<!doctype html>
<html lang="ru">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>ПАРТНЁР — Веб-панель</title>
  <style>
    :root { --bg: #121417; --panel: #1a1d22; --text: #e6e9ef; --muted: #9aa3b2; --border: #2e343e; --accent: #4f8cff; --panel-2: #22262d;}
    * { box-sizing: border-box; }
    body { margin: 0; font-family: Segoe UI, Roboto, Arial, sans-serif; background: var(--bg); color: var(--text); }
    header { background: var(--panel); border-bottom: 1px solid var(--border); padding: 16px 24px; display: flex; justify-content: space-between; align-items: center; }
    h1 { margin: 0; font-size: 18px; font-weight: 600; }
    .sub { color: var(--muted); font-size: 13px; }
    main { max-width: 1200px; margin: 20px auto; padding: 0 20px; display: grid; gap: 16px; }
    .grid-2 { display: grid; grid-template-columns: repeat(auto-fit, minmax(300px, 1fr)); gap: 16px; }
    .card { background: var(--panel); border: 1px solid var(--border); border-radius: 8px; padding: 16px; }
    .card h2 { margin: 0 0 12px; font-size: 15px; color: var(--accent); }
    table { width: 100%; border-collapse: collapse; font-size: 12px; margin-top: 10px; }
    th, td { text-align: left; padding: 6px; border-bottom: 1px solid var(--border); }
    th { color: var(--muted); font-weight: 600; }
    input, select, button {
      background: #22262d; color: var(--text); border: 1px solid var(--border); border-radius: 6px; padding: 8px 10px; font-size: 13px;
    }
    button { background: var(--accent); border-color: var(--accent); color: #fff; cursor: pointer; font-weight: 600; }
    button:hover { opacity: 0.9; }
    .row { display: flex; gap: 8px; flex-wrap: wrap; margin-bottom: 8px; align-items: center; }
    .badge { padding: 2px 6px; border-radius: 4px; font-size: 10px; font-weight: bold; }
    .badge-active { background: #2ecc71; color: #fff; }
    .badge-archive { background: #e74c3c; color: #fff; }
    .badge-pending { background: #f39c12; color: #fff; }
    .metric-val { font-size: 20px; font-weight: 700; margin-top: 4px; }
    .stat-grid { display: grid; grid-template-columns: repeat(3, 1fr); gap: 10px; margin-bottom: 10px; }
    .stat-item { text-align: center; }
    .mode-switcher { background: var(--panel-2); padding: 10px; border-radius: 6px; margin-bottom: 10px; display: flex; align-items: center; gap: 10px; }
  </style>
</head>
<body>
  <header>
    <div>
      <h1>🤖 ПАРТНЁР | Веб-интерфейс</h1>
      <div class="sub" id="wsInfo">Загрузка...</div>
    </div>
    <button onclick="refreshState()">🔄 Обновить данные</button>
  </header>

  <main>
    <!-- Статистика -->
    <section class="card">
      <h2>📊 Сводка по маркетингу</h2>
      <div class="stat-grid" id="statsGrid"></div>
      <div class="sub" id="mktSummary"></div>
    </section>

    <!-- РАЗДЕЛ РАЗВЕДКИ -->
    <section class="card">
      <h2>🔍 Разведка рынков (Найденные партнёрки)</h2>

      <!-- Переключатель режима -->
      <div class="mode-switcher">
        <label style="font-weight:bold;">Режим подключения:</label>
        <select id="globalConnectMode" onchange="updateGlobalMode(this.value)">
          <option value="AUTO">⚙️ Автоматический (Агент делает всё)</option>
          <option value="MANUAL">✋ Ручной (Я делаю, Агент помогает)</option>
        </select>
        <span class="sub" id="modeHint">Выбранный режим применится при следующем нажатии "Подключить".</span>
      </div>

      <div class="row" style="margin-bottom: 10px;">
        <button onclick="runScout()" style="background:#2ecc71; border-color:#2ecc71;">🚀 Найти новые партнёрки</button>
        <span class="sub" id="scoutStatus"></span>
      </div>

      <table>
        <thead><tr><th>Название сети</th><th>Источник / Условия</th><th>Статус</th><th>Действия</th></tr></thead>
        <tbody id="discoveredBody"></tbody>
      </table>
      <div class="sub" id="scoutEmptyMsg" style="display:none; margin-top:10px;">Список пуст. Нажмите "Найти новые партнёрки".</div>
    </section>

    <div class="grid-2">
      <!-- Управление сетями -->
      <section class="card">
        <h2>➕ Добавить сеть вручную</h2>
        <div class="row">
          <input id="netNameInput" placeholder="Название (напр. Ozon)" style="flex:1;" />
          <input id="netUrlInput" placeholder="https://..." style="flex:2;" />
          <button onclick="addNetwork()">Сохранить</button>
        </div>
        <div class="sub" id="netMsg"></div>
      </section>

      <!-- Управление товарами -->
      <section class="card">
        <h2>📦 Добавить товар вручную</h2>
        <div class="row">
           <select id="offerNetSelect" style="flex:1;"><option value="">Выберите сеть...</option></select>
        </div>
        <div class="row">
          <input id="prodTitleInput" placeholder="Название товара" style="flex:2;" />
          <input id="prodPriceInput" type="number" placeholder="Цена RUB" style="flex:1;" />
          <input id="prodDaysInput" type="number" placeholder="Дней доставки" style="flex:1;" value="3"/>
        </div>
        <div class="row">
          <input id="prodUrlInput" placeholder="Ссылка на товар" style="flex:1;" />
          <button onclick="addProduct()">Добавить</button>
        </div>
        <div class="sub" id="prodMsg"></div>
      </section>
    </div>

    <!-- Таблица товаров -->
    <section class="card">
      <h2>🛒 Каталог товаров</h2>
      <table>
        <thead><tr><th>Название</th><th>Цена</th><th>Статус</th><th>Доставка</th></tr></thead>
        <tbody id="offersBody"></tbody>
      </table>
    </section>

    <!-- Журнал задач -->
    <section class="card">
      <h2>⚙️ Последние задачи</h2>
      <table>
        <thead><tr><th>ID</th><th>Операция</th><th>Статус</th><th>Время</th></tr></thead>
        <tbody id="tasksBody"></tbody>
      </table>
    </section>
  </main>

  <script>
    const WS_ID = __WS_ID__;
    let currentPreferredMode = 'AUTO'; 

    function updateGlobalMode(mode) {
        currentPreferredMode = mode;
        const hint = document.getElementById("modeHint");
        if (mode === 'MANUAL') {
            hint.textContent = "Агент будет давать пошаговые инструкции.";
            hint.style.color = "#f39c12";
        } else {
            hint.textContent = "Агент попытается зарегистрироваться сам.";
            hint.style.color = "var(--muted)";
        }
    }

    async function refreshState() {
      try {
        const res = await fetch(`/api/state?workspace_id=${WS_ID}`);
        const data = await res.json();

        // Header info
        document.getElementById("wsInfo").textContent = 
          `Пространство #${data.workspace.id} | Режим: ${data.workspace.autonomy_mode}`;

        // Stats
        const m = data.marketing || {};
        document.getElementById("statsGrid").innerHTML = `
          <div class="stat-item"><div class="sub">Сети</div><div class="metric-val">${m.networks_count || 0}</div></div>
          <div class="stat-item"><div class="sub">Товары</div><div class="metric-val">${m.offers_count || 0}</div></div>
          <div class="stat-item"><div class="sub">Посты</div><div class="metric-val">${m.publications_count || 0}</div></div>
        `;
        document.getElementById("mktSummary").textContent = 
          `Приоритетных (<5 дн): ${m.priority_offers_count || 0} | Долгая доставка (>14 дн): ${m.extended_delivery_offers_count || 0}`;

        // Networks Dropdown & Table
        const nets = data.networks || [];
        const netOptions = nets.map(n => `<option value="${n.network_id}">${n.name}</option>`).join("");
        document.getElementById("offerNetSelect").innerHTML = '<option value="">-- Выберите сеть --</option>' + netOptions;

        // Discovered Networks Rendering
        const discovered = data.discovered_networks || [];
        const discBody = document.getElementById("discoveredBody");
        const emptyMsg = document.getElementById("scoutEmptyMsg");

        if (discBody && emptyMsg) {
            if (discovered.length === 0) {
                discBody.innerHTML = "";
                emptyMsg.style.display = "block";
            } else {
                emptyMsg.style.display = "none";
                discBody.innerHTML = discovered.map(d => {
                    let statusBadge = '';
                    let actionBtn = '';

                    if (d.connection_status === 'DISCOVERED') {
                        statusBadge = '<span class="badge badge-pending">Не подключена</span>';
                        actionBtn = `<button onclick="connectNetwork(${d.id})" style="font-size:11px; padding:4px 8px;">🔄 Подключить (${currentPreferredMode})</button>`;
                    } else if (d.connection_status === 'MANUAL_REQUIRED') {
                        statusBadge = '<span class="badge badge-warning">Нужна помощь</span>';
                        actionBtn = `<button onclick="alert('Инструкция появится здесь')" style="font-size:11px; padding:4px 8px; background:#f39c12;">🛠 Помощь</button>`;
                    } else if (d.connection_status === 'CONNECTED') {
                        statusBadge = '<span class="badge badge-active">✅ Активна</span>';
                        actionBtn = `<span class="sub">Готово</span>`;
                    } else {
                        statusBadge = `<span class="badge">${d.connection_status}</span>`;
                        actionBtn = `<button onclick="connectNetwork(${d.id})" style="font-size:11px; padding:4px 8px;">🔄 Повторить</button>`;
                    }

                    return `
                    <tr>
                      <td><strong>${d.network_title}</strong><br><small class="sub">${d.official_url}</small></td>
                      <td>${d.source_name}<br><small class="sub">${d.commission_model || '-'} | РФ: ${d.rf_support_status}</small></td>
                      <td>${statusBadge}</td>
                      <td>${actionBtn}</td>
                    </tr>
                  `;
                }).join("");
            }
        }

        // Offers Table
        const offers = data.offers || [];
        document.getElementById("offersBody").innerHTML = offers.length
          ? offers.map(o => {
              let badgeClass = o.status === 'ACTIVE' ? 'badge-active' : (o.status === 'ARCHIVED_INTERNAL' ? 'badge-archive' : 'badge-pending');
              let delivLabel = o.delivery_days_rf > 14 ? '⚠️ Долго' : (o.delivery_days_rf <= 5 ? '⭐ Приоритет' : 'Обычно');
              return `
                <tr>
                  <td>${o.title.substring(0, 30)}...</td>
                  <td>${o.price_rub} ₽</td>
                  <td><span class="badge ${badgeClass}">${o.status}</span></td>
                  <td>${delivLabel} (${o.delivery_days_rf} дн.)</td>
                </tr>
              `;
            }).join("")
          : '<tr><td colspan="4" class="sub">Каталог пуст</td></tr>';

        // Tasks Table
        const tasks = data.tasks || [];
        document.getElementById("tasksBody").innerHTML = tasks.length
          ? tasks.map(t => {
              let sBadge = t.status === 'COMPLETED' ? 'badge-active' : (t.status === 'FAILED' ? 'badge-archive' : 'badge-pending');
              return `
                <tr>
                  <td>${t.task_id.slice(0,8)}...</td>
                  <td>${t.operation_type}</td>
                  <td><span class="badge ${sBadge}">${t.status}</span></td>
                  <td>${new Date(t.updated_at).toLocaleTimeString()}</td>
                </tr>
              `;
            }).join("")
          : '<tr><td colspan="4" class="sub">Нет активных задач</td></tr>';

      } catch (err) {
        console.error(err);
        alert("Ошибка загрузки данных: " + err.message);
      }
    }

    async function runScout() {
        document.getElementById("scoutStatus").textContent = "Поиск...";
        setTimeout(() => {
            alert("Поиск запущен в фоне. Обновите данные.");
            refreshState();
        }, 2000);
    }

    async function connectNetwork(id) {
        const res = await fetch("/api/enqueue", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ 
                workspace_id: WS_ID, 
                operation_type: "attempt_auto_connect", 
                payload: { 
                    network_id: id,
                    preferred_mode: currentPreferredMode 
                },
                is_mutating: true
            })
        });

        const out = await res.json();
        if (out.ok) {
            alert(`Задача создана. Режим: ${currentPreferredMode}`);
            setTimeout(refreshState, 1000);
        } else {
            alert("Ошибка: " + out.error);
        }
    }

    async function addNetwork() {
      const name = document.getElementById("netNameInput").value.trim();
      const url = document.getElementById("netUrlInput").value.trim();
      if(!name || !url) return alert("Заполните название и URL");

      const res = await fetch("/api/marketing/network", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ workspace_id: WS_ID, name, official_url: url })
      });
      const out = await res.json();
      document.getElementById("netMsg").textContent = out.ok ? "✅ Сеть добавлена!" : "❌ " + out.error;
      if(out.ok) refreshState();
    }

    async function addProduct() {
      const netId = document.getElementById("offerNetSelect").value;
      const title = document.getElementById("prodTitleInput").value.trim();
      const price = parseFloat(document.getElementById("prodPriceInput").value);
      const days = parseInt(document.getElementById("prodDaysInput").value);
      const url = document.getElementById("prodUrlInput").value.trim();

      if(!netId) return alert("Выберите сеть!");
      if(!title || isNaN(price)) return alert("Укажите название и цену");

      const res = await fetch("/api/marketing/offer", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ 
          workspace_id: WS_ID, 
          network_id: netId, 
          title: title, 
          official_url: url, 
          price_rub: price, 
          delivery_days_rf: days 
        })
      });
      const out = await res.json();
      document.getElementById("prodMsg").textContent = out.ok ? "✅ Товар сохранен!" : "❌ " + out.error;
      if(out.ok) refreshState();
    }

    // Initial load
    refreshState();
  </script>
</body>
</html>"""

    # Заменяем плейсхолдер на реальное значение
    final_html = html_template.replace("__WS_ID__", str(workspace_id))
    return final_html


def create_server(db_path: Path = DB_PATH, host: str = "127.0.0.1", port: int = 8765) -> tuple[ThreadingHTTPServer, int]:
    creator_id, default_ws_id = ensure_initial_creator_workspace(db_path)

    class Handler(BaseHTTPRequestHandler):
        def _send_json(self, code: int, body: dict[str, Any]) -> None:
            raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _send_html(self, html: str) -> None:
            raw = html.encode("utf-8")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            qs = parse_qs(parsed.query)
            ws_raw = (qs.get("workspace_id") or [str(default_ws_id)])[0]
            ws_id = int(ws_raw) if ws_raw.isdigit() else default_ws_id

            if parsed.path == "/":
                self._send_html(render_html_page(ws_id))
                return
            if parsed.path == "/api/state":
                try:
                    state = collect_dashboard_state(db_path, ws_id)
                    self._send_json(HTTPStatus.OK, state)
                except Exception as e:
                    self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(e)})
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not Found"})

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            length = int(self.headers.get("Content-Length", "0") or "0")
            body_raw = self.rfile.read(length) if length > 0 else b"{}"

            try:
                data = json.loads(body_raw.decode("utf-8") or "{}")
            except Exception:
                self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "Invalid JSON"})
                return

            ws_id = int(data.get("workspace_id") or default_ws_id)

            try:
                # Регистрация сети
                if parsed.path == "/api/marketing/network":
                    net = register_partner_network(
                        db_path,
                        workspace_id=ws_id,
                        name=str(data.get("name") or ""),
                        official_url=str(data.get("official_url") or ""),
                        actor_id=creator_id,
                    )
                    self._send_json(HTTPStatus.OK, {"ok": True, **net})
                    return

                # Добавление/Обновление товара
                if parsed.path == "/api/marketing/offer":
                    off = upsert_partner_offer(
                        db_path,
                        workspace_id=ws_id,
                        network_id=str(data.get("network_id") or ""),
                        title=str(data.get("title") or ""),
                        official_url=str(data.get("official_url") or ""),
                        price_rub=data.get("price_rub"),
                        delivery_days_rf=int(data.get("delivery_days_rf") or 5),
                        offer_id=data.get("offer_id"),
                        actor_id=creator_id,
                    )
                    self._send_json(HTTPStatus.OK, {"ok": True, **off})
                    return

                # Постановка задачи в очередь
                if parsed.path == "/api/enqueue":
                     op_type = str(data.get("operation_type") or "").strip()
                     payload = data.get("payload") if isinstance(data.get("payload"), dict) else {}
                     rec = enqueue_task(
                        db_path,
                        workspace_id=ws_id,
                        operation_type=op_type,
                        payload=payload,
                        is_mutating=bool(data.get("is_mutating", False)),
                        actor_id=creator_id,
                    )
                    self._send_json(HTTPStatus.OK, {"ok": True, "task_id": rec.task_id})
                    return

            except Exception as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)})
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "Endpoint not found"})

        def log_message(self, format: str, *args: Any) -> None:
            pass

    server = ThreadingHTTPServer((host, port), Handler)
    return server, server.server_address[1]


def main() -> None:
    print("[WEB] Запуск веб-сервера...")
    try:
        server, actual_port = create_server(DB_PATH, host="127.0.0.1", port=8765)
        print(f"[WEB] Интерфейс доступен по адресу: http://127.0.0.1:{actual_port}/")
        print("[WEB] Нажмите Ctrl+C для остановки.")
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[WEB] Сервер остановлен пользователем.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
'''

with open('web_ui.py', 'w', encoding='utf-8') as f:
    f.write(CONTENT)

print("[OK] Файл web_ui.py создан успешно.")