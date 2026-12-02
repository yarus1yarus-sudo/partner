import textwrap
from pathlib import Path

# ????????? ??? web_ui.py ? ??????????? ????????? (?????? ???????)
CODE = '''from __future__ import annotations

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
    """???????? ??? ?????? ??? ????????."""
    init_db(db_path)
    init_task_queue(db_path)
    init_marketing_tables(db_path)
    
    creator_id, default_ws_id = ensure_initial_creator_workspace(db_path)
    ws_id = workspace_id or default_ws_id

    with get_connection(db_path) as conn:
        # 1. ??????? ????????????
        ws = conn.execute(
            "SELECT id, title, autonomy_mode FROM workspaces WHERE id = ?",
            (int(ws_id),),
        ).fetchone()
        
        # 2. ????????????? ?????
        mkt_report = generate_marketing_report(db_path, workspace_id=int(ws_id))
        
        # 3. ?????? ?????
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
        
        # 4. ??????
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
        
        # 5. ????
        networks = [
            dict(r)
            for r in conn.execute(
                "SELECT network_id, name, official_url FROM partner_networks WHERE workspace_id = ?",
                (int(ws_id),),
            ).fetchall()
        ]

        # 6. ??????????? ???? (Scout Data)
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
            print(f"[WARN] ?????? ?????? discovered_networks: {e}")
            discovered = []

    return {
        "workspace": dict(ws) if ws else {"id": ws_id, "title": "?? ?????????", "autonomy_mode": "AUTOMATIC"},
        "marketing": mkt_report,
        "tasks": tasks,
        "offers": offers,
        "networks": networks,
        "discovered_networks": discovered,
    }


def render_html_page(workspace_id: int) -> str:
    """?????????? HTML ?????????."""
    html_template = """<!doctype html>
<html lang="ru">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>??????? ? ???-??????</title>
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
      <h1>?? ??????? | ???-?????????</h1>
      <div class="sub" id="wsInfo">????????...</div>
    </div>
    <button onclick="refreshState()">?? ???????? ??????</button>
  </header>
  
  <main>
    <section class="card">
      <h2>?? ?????? ?? ??????????</h2>
      <div class="stat-grid" id="statsGrid"></div>
      <div class="sub" id="mktSummary"></div>
    </section>

    <section class="card">
      <h2>?? ???????? ?????? (????????? ?????????)</h2>
      
      <div class="mode-switcher">
        <label style="font-weight:bold;">????? ???????????:</label>
        <select id="globalConnectMode" onchange="updateGlobalMode(this.value)">
          <option value="AUTO">?? ?????????????? (????? ?????? ???)</option>
          <option value="MANUAL">? ?????? (? ?????, ????? ????????)</option>
        </select>
        <span class="sub" id="modeHint">????????? ????? ?????????? ??? ????????? ??????? "??????????".</span>
      </div>

      <div class="row" style="margin-bottom: 10px;">
        <button onclick="runScout()" style="background:#2ecc71; border-color:#2ecc71;">?? ????? ????? ?????????</button>
        <span class="sub" id="scoutStatus"></span>
      </div>
      
      <table>
        <thead><tr><th>???????? ????</th><th>???????? / ???????</th><th>??????</th><th>????????</th></tr></thead>
        <tbody id="discoveredBody"></tbody>
      </table>
      <div class="sub" id="scoutEmptyMsg" style="display:none; margin-top:10px;">?????? ????. ??????? "????? ????? ?????????".</div>
    </section>

    <div class="grid-2">
      <section class="card">
        <h2>? ???????? ???? ???????</h2>
        <div class="row">
          <input id="netNameInput" placeholder="???????? (????. Ozon)" style="flex:1;" />
          <input id="netUrlInput" placeholder="https://..." style="flex:2;" />
          <button onclick="addNetwork()">?????????</button>
        </div>
        <div class="sub" id="netMsg"></div>
      </section>

      <section class="card">
        <h2>?? ???????? ????? ???????</h2>
        <div class="row">
           <select id="offerNetSelect" style="flex:1;"><option value="">???????? ????...</option></select>
        </div>
        <div class="row">
          <input id="prodTitleInput" placeholder="???????? ??????" style="flex:2;" />
          <input id="prodPriceInput" type="number" placeholder="???? RUB" style="flex:1;" />
          <input id="prodDaysInput" type="number" placeholder="???? ????????" style="flex:1;" value="3"/>
        </div>
        <div class="row">
          <input id="prodUrlInput" placeholder="?????? ?? ?????" style="flex:1;" />
          <button onclick="addProduct()">????????</button>
        </div>
        <div class="sub" id="prodMsg"></div>
      </section>
    </div>

    <section class="card">
      <h2>?? ??????? ???????</h2>
      <table>
        <thead><tr><th>????????</th><th>????</th><th>??????</th><th>????????</th></tr></thead>
        <tbody id="offersBody"></tbody>
      </table>
    </section>

    <section class="card">
      <h2>?? ????????? ??????</h2>
      <table>
        <thead><tr><th>ID</th><th>????????</th><th>??????</th><th>?????</th></tr></thead>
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
            hint.textContent = "????? ????? ?????? ????????? ??????????.";
            hint.style.color = "#f39c12";
        } else {
            hint.textContent = "????? ?????????? ?????????????????? ???.";
            hint.style.color = "var(--muted)";
        }
    }

    async function refreshState() {
      try {
        const res = await fetch(/api/state?workspace_id=);
        const data = await res.json();
        
        document.getElementById("wsInfo").textContent = 
          ???????????? # | ?????: ;

        const m = data.marketing || {};
        document.getElementById("statsGrid").innerHTML = 
          <div class="stat-item"><div class="sub">????</div><div class="metric-val"></div></div>
          <div class="stat-item"><div class="sub">??????</div><div class="metric-val"></div></div>
          <div class="stat-item"><div class="sub">?????</div><div class="metric-val"></div></div>
        ;
        document.getElementById("mktSummary").textContent = 
          ???????????? (<5 ??):  | ?????? ???????? (>14 ??): ;

        const nets = data.networks || [];
        const netOptions = nets.map(n => <option value=""></option>).join("");
        document.getElementById("offerNetSelect").innerHTML = '<option value="">-- ???????? ???? --</option>' + netOptions;
        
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
                        statusBadge = '<span class="badge badge-pending">?? ??????????</span>';
                        actionBtn = <button onclick="connectNetwork()" style="font-size:11px; padding:4px 8px;">?? ?????????? ()</button>;
                    } else if (d.connection_status === 'MANUAL_REQUIRED') {
                        statusBadge = '<span class="badge badge-warning">????? ??????</span>';
                        actionBtn = <button onclick="alert('?????????? ???????? ?????')" style="font-size:11px; padding:4px 8px; background:#f39c12;">?? ??????</button>;
                    } else if (d.connection_status === 'CONNECTED') {
                        statusBadge = '<span class="badge badge-active">? ???????</span>';
                        actionBtn = <span class="sub">??????</span>;
                    } else {
                        statusBadge = <span class="badge"></span>;
                        actionBtn = <button onclick="connectNetwork()" style="font-size:11px; padding:4px 8px;">?? ?????????</button>;
                    }

                    return 
                    <tr>
                      <td><strong></strong><br><small class="sub"></small></td>
                      <td><br><small class="sub"> | ??: </small></td>
                      <td></td>
                      <td></td>
                    </tr>
                  ;
                }).join("");
            }
        }

        const offers = data.offers || [];
        document.getElementById("offersBody").innerHTML = offers.length
          ? offers.map(o => {
              let badgeClass = o.status === 'ACTIVE' ? 'badge-active' : (o.status === 'ARCHIVED_INTERNAL' ? 'badge-archive' : 'badge-pending');
              let delivLabel = o.delivery_days_rf > 14 ? '?? ?????' : (o.delivery_days_rf <= 5 ? '? ?????????' : '??????');
              return 
                <tr>
                  <td>...</td>
                  <td> ?</td>
                  <td><span class="badge "></span></td>
                  <td> ( ??.)</td>
                </tr>
              ;
            }).join("")
          : '<tr><td colspan="4" class="sub">??????? ????</td></tr>';

        const tasks = data.tasks || [];
        document.getElementById("tasksBody").innerHTML = tasks.length
          ? tasks.map(t => {
              let sBadge = t.status === 'COMPLETED' ? 'badge-active' : (t.status === 'FAILED' ? 'badge-archive' : 'badge-pending');
              return 
                <tr>
                  <td>...</td>
                  <td></td>
                  <td><span class="badge "></span></td>
                  <td></td>
                </tr>
              ;
            }).join("")
          : '<tr><td colspan="4" class="sub">??? ???????? ?????</td></tr>';

      } catch (err) {
        console.error(err);
        alert("?????? ???????? ??????: " + err.message);
      }
    }

    async function runScout() {
        document.getElementById("scoutStatus").textContent = "?????...";
        setTimeout(() => {
            alert("????? ??????? ? ????. ???????? ??????.");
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
            alert(?????? ???????. ?????: );
            setTimeout(refreshState, 1000);
        } else {
            alert("??????: " + out.error);
        }
    }

    async function addNetwork() {
      const name = document.getElementById("netNameInput").value.trim();
      const url = document.getElementById("netUrlInput").value.trim();
      if(!name || !url) return alert("????????? ???????? ? URL");
      
      const res = await fetch("/api/marketing/network", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ workspace_id: WS_ID, name, official_url: url })
      });
      const out = await res.json();
      document.getElementById("netMsg").textContent = out.ok ? "? ???? ?????????!" : "? " + out.error;
      if(out.ok) refreshState();
    }

    async function addProduct() {
      const netId = document.getElementById("offerNetSelect").value;
      const title = document.getElementById("prodTitleInput").value.trim();
      const price = parseFloat(document.getElementById("prodPriceInput").value);
      const days = parseInt(document.getElementById("prodDaysInput").value);
      const url = document.getElementById("prodUrlInput").value.trim();

      if(!netId) return alert("???????? ????!");
      if(!title || isNaN(price)) return alert("??????? ???????? ? ????");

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
      document.getElementById("prodMsg").textContent = out.ok ? "? ????? ????????!" : "? " + out.error;
      if(out.ok) refreshState();
    }

    refreshState();
  </script>
</body>
</html>"""
    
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
    print("[WEB] ?????? ???-???????...")
    try:
        server, actual_port = create_server(DB_PATH, host="127.0.0.1", port=8765)
        print(f"[WEB] ????????? ???????? ?? ??????: http://127.0.0.1:{actual_port}/")
        print("[WEB] ??????? Ctrl+C ??? ?????????.")
        server.serve_forever()
    except KeyboardInterrupt:
        print("\\n[WEB] ?????? ?????????? ?????????????.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
'''

# ?????????? ??? ? ????, ????????? ?????wrap.dedent ??? ???????????? ????????
clean_code = textwrap.dedent(CODE)

with open('web_ui.py', 'w', encoding='utf-8') as f:
    f.write(clean_code)

print("[OK] ???? web_ui.py ??????? ?????? ? ???????????????? ?????????.")
