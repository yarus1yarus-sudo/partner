import sys

# ?????? ??? web_ui.py ???????? ?? (??? ?????????)
FULL_WEB_UI_CODE = r'''from __future__ import annotations

from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from config import DB_PATH
from core.finances import configure_financial_account, ensure_financial_account
from core.governance import init_governance_tables
from core.partner_marketing import (
    generate_marketing_report,
    init_marketing_tables,
    register_module,
    register_partner_network,
    upsert_partner_offer,
)
from core.task_queue import enqueue_task, init_task_queue
from security.access_control import PERMISSION_GROUPS, init_access_control_tables
from storage.database import ensure_initial_creator_workspace, get_connection, init_db


def collect_dashboard_state(db_path: Path, workspace_id: int) -> dict[str, Any]:
    """???????? ?????? ????????? ???????? ???????? ?? ?.14."""
    init_db(db_path)
    init_task_queue(db_path)
    init_governance_tables(db_path)
    init_access_control_tables(db_path)
    init_marketing_tables(db_path)
    
    acc = ensure_financial_account(db_path, workspace_id=workspace_id)
    mkt_report = generate_marketing_report(db_path, workspace_id=workspace_id)

    with get_connection(db_path) as conn:
        ws = conn.execute(
            "SELECT id, title, autonomy_mode, paid_mode_enabled FROM workspaces WHERE id = ?",
            (int(workspace_id),),
        ).fetchone()
        
        tasks = [
            dict(r)
            for r in conn.execute(
                """
                SELECT task_id, operation_type, status, is_mutating, is_paid, error_message, updated_at
                FROM task_queue
                WHERE workspace_id = ?
                ORDER BY created_at DESC
                LIMIT 20
                """,
                (int(workspace_id),),
            ).fetchall()
        ]
        
        approvals = [
            dict(r)
            for r in conn.execute(
                """
                SELECT approval_id, task_id, operation_type, status, summary, expires_at
                FROM approval_requests
                WHERE workspace_id = ?
                ORDER BY created_at DESC
                LIMIT 15
                """,
                (int(workspace_id),),
            ).fetchall()
        ]
        
        manuals = [
            dict(r)
            for r in conn.execute(
                """
                SELECT request_id, task_id, operation_type, status, instruction, expires_at
                FROM manual_requests
                WHERE workspace_id = ?
                ORDER BY created_at DESC
                LIMIT 15
                """,
                (int(workspace_id),),
            ).fetchall()
        ]
        
        modules = [
            dict(r)
            for r in conn.execute(
                """
                SELECT module_name, version, enabled, updated_at
                FROM agent_modules
                WHERE workspace_id = ?
                ORDER BY module_name ASC
                """,
                (int(workspace_id),),
            ).fetchall()
        ]
        
        audit = [
            dict(r)
            for r in conn.execute(
                """
                SELECT id, event_type, operation_type, decision, task_id, created_at
                FROM audit_log
                WHERE workspace_id = ? OR workspace_id IS NULL
                ORDER BY id DESC
                LIMIT 20
                """,
                (int(workspace_id),),
            ).fetchall()
        ]

        # ?????? ???????? (discovered_networks)
        discovered = []
        try:
            rows_disc = conn.execute("""
                SELECT id, network_title, official_url, source_name, 
                       commission_model, rf_support_status, api_available, connection_status
                FROM discovered_networks
                WHERE workspace_id = ? AND connection_status IN ('DISCOVERED', 'MANUAL_REQUIRED', 'FAILED')
                ORDER BY research_date DESC
            """, (int(workspace_id),)).fetchall()
            
            for r in rows_disc:
                discovered.append(dict(r))
        except Exception as e:
            print(f"[WARN] ?????? ?????? discovered_networks: {e}")
            discovered = []

    return {
        "workspace": dict(ws) if ws else {"id": workspace_id, "title": "????????????", "autonomy_mode": "APPROVAL", "paid_mode_enabled": 0},
        "finance": {
            "currency": acc.currency,
            "paid_mode_enabled": acc.paid_mode_enabled,
            "available_rub": acc.available_rub,
            "reserved_rub": acc.reserved_rub,
            "spent_rub": acc.spent_rub,
            "budget_limit_rub": acc.budget_limit_rub,
        },
        "marketing": mkt_report,
        "modules": modules,
        "permission_groups": PERMISSION_GROUPS,
        "tasks": tasks,
        "approvals": approvals,
        "manuals": manuals,
        "audit": audit,
        "discovered_networks": discovered,
    }


def render_html_page(workspace_id: int) -> str:
    """?????????? ?????? HTML ????????? ???????? ?? ?.14."""
    html_template = """<!doctype html>
<html lang="ru">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>??????? ? ??????????? ???-?????????</title>
  <style>
    :root { --bg: #121417; --panel: #1a1d22; --panel-2: #22262d; --text: #e6e9ef; --muted: #9aa3b2; --border: #2e343e; --accent: #4f8cff; }
    * { box-sizing: border-box; }
    body { margin: 0; font-family: Segoe UI, Roboto, Arial, sans-serif; background: var(--bg); color: var(--text); }
    header { background: var(--panel); border-bottom: 1px solid var(--border); padding: 16px 24px; display: flex; justify-content: space-between; align-items: center; }
    h1 { margin: 0; font-size: 18px; font-weight: 600; }
    .sub { color: var(--muted); font-size: 13px; }
    main { max-width: 1280px; margin: 20px auto; padding: 0 20px; display: grid; gap: 16px; }
    .grid-3 { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 12px; }
    .grid-2 { display: grid; grid-template-columns: repeat(auto-fit, minmax(320px, 1fr)); gap: 16px; }
    .card { background: var(--panel); border: 1px solid var(--border); border-radius: 8px; padding: 16px; }
    .card h2 { margin: 0 0 12px; font-size: 15px; }
    .metric-val { font-size: 20px; font-weight: 700; margin-top: 4px; }
    table { width: 100%; border-collapse: collapse; font-size: 13px; }
    th, td { text-align: left; padding: 8px; border-bottom: 1px solid var(--border); }
    th { color: var(--muted); font-weight: 600; }
    input, select, button {
      background: var(--panel-2); color: var(--text); border: 1px solid var(--border); border-radius: 6px; padding: 8px 10px; font-size: 13px;
    }
    button { background: var(--accent); border-color: var(--accent); color: #fff; cursor: pointer; font-weight: 600; }
    .row { display: flex; gap: 8px; flex-wrap: wrap; margin-bottom: 8px; }
    details { background: var(--panel-2); border: 1px solid var(--border); border-radius: 6px; padding: 10px 12px; margin-bottom: 8px; }
    summary { cursor: pointer; font-weight: 600; }
    .badge { padding: 2px 6px; border-radius: 4px; font-size: 10px; font-weight: bold; }
    .badge-active { background: #2ecc71; color: #fff; }
    .badge-archive { background: #e74c3c; color: #fff; }
    .badge-pending { background: #f39c12; color: #fff; }
    .mode-switcher { background: var(--panel-2); padding: 10px; border-radius: 6px; margin-bottom: 10px; display: flex; align-items: center; gap: 10px; }
  </style>
</head>
<body>
  <header>
    <div>
      <h1>??????? ? ??????????? ???-?????????</h1>
      <div class="sub" id="wsInfo">???????????? #__WS_ID__</div>
    </div>
    <button onclick="refreshState()">???????? ??????</button>
  </header>
  <main>
    <!-- ??????? -->
    <section class="grid-3" id="financeCards"></section>

    <div class="grid-2">
      <section class="card">
        <h2>?????????? ?????? (RUB)</h2>
        <div class="row">
          <label><input type="checkbox" id="paidModeChk" /> ??????? ?????</label>
          <input id="topUpInput" placeholder="????????? (RUB)" style="width:130px;" />
          <input id="limitInput" placeholder="????? ??????? (RUB)" style="width:150px;" />
          <button onclick="saveFinance()">?????????</button>
        </div>
        <div class="sub" id="financeMsg"></div>
      </section>

      <section class="card">
        <h2>??????????? ????????? (??, ?? 14 ????)</h2>
        <div class="row">
          <input id="netNameInput" placeholder="???? (????????: ??????????? ??)" />
          <input id="netUrlInput" placeholder="https://example.ru" />
          <button onclick="addNetwork()">???????? ????</button>
        </div>
        <div class="sub" id="mktSummary"></div>
        <div class="sub" id="mktMsg" style="margin-top:4px;"></div>
      </section>
    </div>

    <!-- ???????? ?????? (?.7 ??) -->
    <section class="card">
      <h2>?? ???????? ?????? (?????????? ????? ?????????)</h2>
      
      <div class="mode-switcher">
        <label style="font-weight:bold;">????? ???????????:</label>
        <select id="globalConnectMode" onchange="updateGlobalMode(this.value)">
          <option value="AUTO">?? ?????????????? (????? ?????? ???)</option>
          <option value="MANUAL">? ?????? (? ?????, ????? ????????)</option>
        </select>
        <span class="sub" id="modeHint">????????? ????? ?????????? ??? ????????? ??????? "??????????".</span>
      </div>

      <div class="row" style="margin-bottom: 10px;">
        <button onclick="runScoutDiscovery()" style="background:#2ecc71; border-color:#2ecc71;">?? ????????? ????? ????? ?????</button>
        <span class="sub" id="scoutStatus"></span>
      </div>
      
      <table>
        <thead><tr><th>???????? ????</th><th>???????? / ???????</th><th>??????</th><th>????????</th></tr></thead>
        <tbody id="discoveredBody"></tbody>
      </table>
      <div class="sub" id="scoutEmptyMsg" style="display:none; margin-top:10px;">?????? ????. ??????? "????????? ?????".</div>
    </section>

    <!-- ?????? -->
    <section class="card">
      <h2>?????????? ?????? ? ???????</h2>
      <div class="row">
        <input id="opInput" placeholder="???????? (????????: ping)" value="ping" />
        <input id="payloadInput" placeholder='????????? JSON' value='{"hello":"web"}' style="min-width:240px;" />
        <button onclick="sendTask()">????????? ??????</button>
      </div>
      <div class="sub" id="actionMsg"></div>
    </section>

    <!-- ?????? -->
    <section class="card">
      <h2>?????? ???????? ????????????</h2>
      <div class="row">
        <input id="modNameInput" placeholder="??? ?????? (????????: rf_catalog)" />
        <button onclick="toggleModule(true)">????????</button>
        <button onclick="toggleModule(false)">?????????</button>
      </div>
      <div id="modulesList" class="sub"></div>
    </section>

    <!-- ????? -->
    <section class="card">
      <h2>?????? ???? ??????????????? (?????????? ?????????????)</h2>
      <div id="permGroups"></div>
    </section>

    <!-- ??????? ????? -->
    <section class="card">
      <h2>?????? ???????? ????????????</h2>
      <table>
        <thead><tr><th>ID ??????</th><th>????????</th><th>??????</th><th>?????????</th></tr></thead>
        <tbody id="tasksBody"></tbody>
      </table>
    </section>

    <!-- ????? -->
    <section class="card">
      <h2>?????? ??????</h2>
      <table>
        <thead><tr><th>#</th><th>???????</th><th>????????</th><th>???????</th><th>?????</th></tr></thead>
        <tbody id="auditBody"></tbody>
      </table>
    </section>
  </main>

  <script>
    const WS_ID = __WS_ID__;
    let currentPreferredMode = 'AUTO';
    const GROUP_LABELS = {
      users_and_admins: "???????????? ? ??????????????",
      workspaces_and_autonomy: "???????????? ? ????????????",
      tasks_and_approvals: "?????? ? ?????????????",
      finances_and_billing: "??????? ? ??????",
      modules_integrations_and_audit: "??????, ?????????? ? ?????"
    };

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
      const res = await fetch(/api/state?workspace_id=);
      const data = await res.json();
      
      document.getElementById("wsInfo").textContent =
        ???????????? # ?  | ?????:  | ??????? ?????: ;

      document.getElementById("paidModeChk").checked = !!data.finance.paid_mode_enabled;
      if (data.finance.budget_limit_rub !== null && data.finance.budget_limit_rub !== undefined) {
        document.getElementById("limitInput").value = data.finance.budget_limit_rub;
      }

      document.getElementById("financeCards").innerHTML = 
        <div class="card"><div class="sub">????????</div><div class="metric-val"> RUB</div></div>
        <div class="card"><div class="sub">???????????????</div><div class="metric-val"> RUB</div></div>
        <div class="card"><div class="sub">?????????????</div><div class="metric-val"> RUB</div></div>
      ;

      const m = data.marketing || {};
      document.getElementById("mktSummary").textContent =
        ?????:  | ???????:  (???????????? <=5 ??.: ) | ??????????:  | ???????:  RUB;

      const mods = data.modules || [];
      document.getElementById("modulesList").textContent = mods.length
        ? mods.map(x => ${x.module_name} ()).join(", ")
        : "?????? ??? ?? ????????????????";

      const groupsHtml = Object.entries(data.permission_groups || {}).map(([gKey, perms]) => {
        const label = GROUP_LABELS[gKey] || gKey;
        const items = perms.map(p => <li></li>).join("");
        return <details><summary></summary><ul></ul></details>;
      }).join("");
      document.getElementById("permGroups").innerHTML = groupsHtml;

      document.getElementById("tasksBody").innerHTML = (data.tasks || []).map(t => 
        <tr><td></td><td></td><td></td><td></td></tr>
      ).join("") || <tr><td colspan="4" class="sub">????? ???? ???</td></tr>;

      document.getElementById("auditBody").innerHTML = (data.audit || []).map(a => 
        <tr><td></td><td></td><td></td><td></td><td></td></tr>
      ).join("") || <tr><td colspan="5" class="sub">??????? ?????? ???? ???</td></tr>;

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
                      statusBadge = '<span class="badge badge-pending">?? ??????????</span>';
                      actionBtn = <button onclick="connectNetwork()" style="font-size:11px; padding:4px 8px;">?? ?????????? ()</button>;
                  } else if (d.connection_status === 'MANUAL_REQUIRED') {
                      statusBadge = '<span class="badge badge-warning">????? ??????</span>';
                      actionBtn = <button onclick="showManualInstruction()" style="font-size:11px; padding:4px 8px; background:#f39c12;">?? ??????????</button>;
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
    }

    async function saveFinance() {
      const paid = document.getElementById("paidModeChk").checked;
      const topUpRaw = document.getElementById("topUpInput").value.trim();
      const limitRaw = document.getElementById("limitInput").value.trim();
      const body = {
        workspace_id: WS_ID,
        paid_mode_enabled: paid,
        top_up_rub: topUpRaw ? topUpRaw : null,
        budget_limit_rub: limitRaw ? limitRaw : null
      };
      const res = await fetch("/api/finance/configure", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body)
      });
      const out = await res.json();
      document.getElementById("financeMsg").textContent = out.ok ? "?????????? ????????? ?????????" : ??????: ;
      document.getElementById("topUpInput").value = "";
      refreshState();
    }

    async function addNetwork() {
      const name = document.getElementById("netNameInput").value.trim();
      const url = document.getElementById("netUrlInput").value.trim();
      const res = await fetch("/api/marketing/network", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ workspace_id: WS_ID, name, official_url: url })
      });
      const out = await res.json();
      document.getElementById("mktMsg").textContent = out.ok ? ???? ?????????:  : ??????: ;
      refreshState();
    }

    async function toggleModule(enabled) {
      const module_name = document.getElementById("modNameInput").value.trim();
      const res = await fetch("/api/modules/toggle", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ workspace_id: WS_ID, module_name, enabled })
      });
      const out = await res.json();
      if (!out.ok) alert(??????: );
      refreshState();
    }

    async function sendTask() {
      const op = document.getElementById("opInput").value.trim();
      let payloadObj = {};
      try {
        payloadObj = JSON.parse(document.getElementById("payloadInput").value || "{}");
      } catch (e) {
        document.getElementById("actionMsg").textContent = "?????? ? JSON ??????????";
        return;
      }
      const res = await fetch("/api/enqueue", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ workspace_id: WS_ID, operation_type: op, payload: payloadObj })
      });
      const out = await res.json();
      document.getElementById("actionMsg").textContent = out.ok
        ? ?????? ???????:  (??????: )
        : ??????: ;
      refreshState();
    }

    async function runScoutDiscovery() {
        document.getElementById("scoutStatus").textContent = "???????? ??????? ?? ?????...";
        // ?????? ?????? ? ??????? ????. ???? ???? ???????? ?????.
        const res = await fetch("/api/enqueue", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ 
                workspace_id: WS_ID, 
                operation_type: "run_scout_discovery", 
                payload: { keywords: ["general"] },
                is_mutating: true
            })
        });
        
        const out = await res.json();
        if (out.ok) {
            document.getElementById("scoutStatus").textContent = ?????? ?????? ???????: . ????? ?????????? ??????.;
            setTimeout(refreshState, 5000); // ??????? ????? 5 ???
        } else {
            document.getElementById("scoutStatus").textContent = "?????? ?????????? ??????: " + out.error;
        }
    }

    async function connectNetwork(id) {
        document.getElementById("scoutStatus").textContent = "?????? ?? ???????????...";
        // ?????? ?????? ? ??????? ????. ???? ???? ????? AUTO ??? MANUAL.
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
            alert(?????? ?? ??????????? ???????. ?????: );
            setTimeout(refreshState, 2000);
        } else {
            alert("??????: " + out.error);
        }
    }

    function showManualInstruction(id) {
        alert("?????????? ?? ?????? ??????????? ???????? ? ??????? '?????? ??????' ??? ??????? ??????.");
        // TODO: ??????????? ????????? ????????? ?????????? ?? backend (/api/manual_instruction?id=...)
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
                self._send_json(HTTPStatus.OK, collect_dashboard_state(db_path, ws_id))
                return
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "?? ???????"})

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            length = int(self.headers.get("Content-Length", "0") or "0")
            body_raw = self.rfile.read(length) if length > 0 else b"{}"
            try:
                data = json.loads(body_raw.decode("utf-8") or "{}")
            except Exception:
                self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "???????????? JSON"})
                return

            ws_id = int(data.get("workspace_id") or default_ws_id)

            try:
                if parsed.path == "/api/enqueue":
                    op_type = str(data.get("operation_type") or "").strip()
                    payload = data.get("payload") if isinstance(data.get("payload"), dict) else {}
                    if not op_type:
                        self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "?? ?????? operation_type"})
                        return
                    rec = enqueue_task(
                        db_path,
                        workspace_id=ws_id,
                        operation_type=op_type,
                        payload=payload,
                        is_mutating=bool(data.get("is_mutating", False)),
                        is_paid=bool(data.get("is_paid", False)),
                        actor_id=creator_id,
                    )
                    self._send_json(HTTPStatus.OK, {"ok": True, "task_id": rec.task_id, "status": rec.status.value})
                    return

                if parsed.path == "/api/finance/configure":
                    acc = configure_financial_account(
                        db_path,
                        workspace_id=ws_id,
                        actor_id=creator_id,
                        paid_mode_enabled=data.get("paid_mode_enabled"),
                        top_up_rub=data.get("top_up_rub"),
                        budget_limit_rub=data.get("budget_limit_rub"),
                    )
                    self._send_json(HTTPStatus.OK, {"ok": True, "available_rub": acc.available_rub, "spent_rub": acc.spent_rub})
                    return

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

                if parsed.path == "/api/modules/toggle":
                    mod = register_module(
                        db_path,
                        workspace_id=ws_id,
                        module_name=str(data.get("module_name") or ""),
                        enabled=bool(data.get("enabled", True)),
                        actor_id=creator_id,
                    )
                    self._send_json(HTTPStatus.OK, {"ok": True, **mod})
                    return
                    
            except Exception as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)})
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "?? ???????"})

        def log_message(self, format: str, *args: Any) -> None:
            return

    server = ThreadingHTTPServer((host, port), Handler)
    return server, server.server_address[1]


def main() -> None:
    server, actual_port = create_server(DB_PATH, host="127.0.0.1", port=8765)
    print(f"[WEB] ???-????????? ???????: http://127.0.0.1:{actual_port}/ (Ctrl + C ??? ?????????)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[WEB] ??????????.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
'''

with open('web_ui.py', 'w', encoding='utf-8') as f:
    f.write(FULL_WEB_UI_CODE)

print("[OK] ???? web_ui.py ????????? ???????????? ???????? ?? (??? ?????????).")
