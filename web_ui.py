import json
import sqlite3
from http.server import HTTPServer, BaseHTTPRequestHandler
from pathlib import Path

DB_PATH = Path(__file__).parent / "data" / "partner.db"

# === ЕДИНЫЕ СЛОВАРИ РУССКОЙ ЛОКАЛИЗАЦИИ (ТЗ п. 14.4) ===
OP_RU = {
    "add_product": "Добавление / обновление товара",
    "create_marketing_post": "Создание рекламного поста",
    "publish_post": "Публикация поста",
    "restore_offer": "Восстановление товара из архива",
    "register_network": "Регистрация партнёрской сети",
    "health_check": "Диагностика системы",
    "queue_stats": "Статистика очереди задач",
    "storage_stats": "Статистика хранилища",
    "find_products": "Отчёт по каталогу товаров",
    "run_scout_discovery": "Разведка партнёрских сетей",
    "list_discovered_networks": "Список разведанных сетей",
    "process_inbox": "Разбор входящих файлов",
    "backup_data": "Резервное копирование",
    "list_backups": "Список резервных копий",
    "maintenance_cycle": "Цикл обслуживания",
    "write_note": "Сохранение заметки",
    "list_notes": "Список заметок",
    "search_notes": "Поиск по заметкам",
    "export_digest": "Сборка дайджеста",
    "read_digest": "Чтение дайджеста",
    "export_metrics": "Экспорт метрик",
    "list_reports": "Список отчётов",
    "list_pending_approvals": "Список ожидающих одобрения",
    "attempt_auto_connect": "Автоподключение сети",
    "get_catalog_report": "Отчёт по каталогу",
    "ping": "Проверка связи",
}

STATUS_RU = {
    "PENDING": "В очереди",
    "RUNNING": "Выполняется",
    "WAITING_APPROVAL": "Ждёт одобрения",
    "WAITING_MANUAL": "Ждёт человека",
    "COMPLETED": "Выполнено",
    "FAILED": "Ошибка",
    "REJECTED": "Отклонено",
    "BLOCKED": "Заблокировано",
}

EVENT_RU = {
    "heartbeat_check": "Пульс ядра",
    "task_execution": "Выполнение задачи",
    "partner_publication": "Публикация партнёра",
    "partner_publication_update": "Обновление публикации",
    "partner_publication_guard": "Защита публикации",
    "partner_network": "Партнёрская сеть",
    "partner_price_monitor": "Мониторинг цен",
    "partner_delivery_label": "Метка доставки",
    "partner_offer_restore": "Восстановление товара",
    "policy_evaluation": "Проверка политики",
    "module_registry": "Реестр модулей",
    "approval_request": "Запрос одобрения",
    "manual_request": "Ручное действие",
    "system_error": "Системная ошибка",
    "recovery": "Восстановление",
}

DECISION_RU = {
    "ALLOWED": "Разрешено",
    "ALLOW": "Разрешено",
    "DENY": "Отказано",
    "COMPLETED": "Завершено",
    "FAILED": "Ошибка",
    "PUBLISHED": "Опубликовано",
    "UPDATED": "Обновлено",
    "RESTORED": "Восстановлено",
    "REGISTERED": "Зарегистрировано",
    "ENABLED": "Включено",
    "DISABLED": "Выключено",
    "APPROVED": "Одобрено",
    "REJECTED": "Отклонено",
    "EXTENDED_DELIVERY_OVER_14D": "Доставка более 14 дней",
    "PRICE_SPIKE_OVER_15PCT": "Скачок цены более 15%",
}


def get_db():
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    return conn


def get_metrics():
    try:
        conn = get_db()
        offers = conn.execute("SELECT COUNT(*) AS c FROM partner_offers").fetchone()["c"]
        pubs = conn.execute("SELECT COUNT(*) AS c FROM partner_publications").fetchone()["c"]
        priority = conn.execute(
            "SELECT COUNT(*) AS c FROM partner_offers WHERE priority_delivery = 1"
        ).fetchone()["c"]
        nets = conn.execute("SELECT COUNT(*) AS c FROM partner_networks").fetchone()["c"]
        conn.close()
        return {"offers": offers, "publications": pubs, "priority": priority, "networks": nets}
    except Exception as e:
        print("metrics error:", e)
        return {"offers": 0, "publications": 0, "priority": 0, "networks": 0}


def get_pending():
    try:
        conn = get_db()
        rows = conn.execute(
            "SELECT task_id, operation_type, payload_json FROM task_queue "
            "WHERE status = 'WAITING_APPROVAL' ORDER BY created_at DESC LIMIT 10"
        ).fetchall()
        conn.close()
        return [dict(r) for r in rows]
    except Exception as e:
        print("pending error:", e)
        return []


def get_history():
    try:
        conn = get_db()
        rows = conn.execute(
            "SELECT task_id, operation_type, status, error_message, created_at, updated_at "
            "FROM task_queue ORDER BY created_at DESC LIMIT 20"
        ).fetchall()
        conn.close()
        return [dict(r) for r in rows]
    except Exception as e:
        print("history error:", e)
        return []


def get_audit():
    try:
        conn = get_db()
        rows = conn.execute(
            "SELECT event_type, decision, operation_type, created_at "
            "FROM audit_log ORDER BY id DESC LIMIT 20"
        ).fetchall()
        conn.close()
        return [dict(r) for r in rows]
    except Exception as e:
        print("audit error:", e)
        return []


def approve_task(task_id):
    try:
        conn = get_db()
        cur = conn.execute(
            "UPDATE task_queue SET status = 'PENDING', updated_at = strftime('%Y-%m-%dT%H:%M:%fZ','now') "
            "WHERE task_id = ? AND status = 'WAITING_APPROVAL'",
            (task_id,),
        )
        conn.commit()
        ok = cur.rowcount > 0
        conn.close()
        return ok
    except Exception:
        return False


def reject_task(task_id, reason=""):
    try:
        conn = get_db()
        cur = conn.execute(
            "UPDATE task_queue SET status = 'REJECTED', error_message = ?, "
            "updated_at = strftime('%Y-%m-%dT%H:%M:%fZ','now') "
            "WHERE task_id = ? AND status = 'WAITING_APPROVAL'",
            (reason, task_id),
        )
        conn.commit()
        ok = cur.rowcount > 0
        conn.close()
        return ok
    except Exception:
        return False


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/api/metrics":
            data = get_metrics()
        elif self.path == "/api/pending":
            data = get_pending()
        elif self.path == "/api/history":
            data = get_history()
        elif self.path == "/api/audit":
            data = get_audit()
        elif self.path == "/":
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(HTML.encode())
            return
        else:
            data = {"error": "не найдено"}

        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.end_headers()
        self.wfile.write(json.dumps(data, ensure_ascii=False).encode())

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(length)) if length else {}
        task_id = body.get("task_id", "")
        reason = body.get("reason", "")

        if self.path == "/api/approve":
            ok = approve_task(task_id)
        elif self.path == "/api/reject":
            ok = reject_task(task_id, reason)
        else:
            ok = False

        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.end_headers()
        self.wfile.write(json.dumps({"ok": ok}, ensure_ascii=False).encode())

    def log_message(self, format, *args):
        pass


HTML = """
<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>ПАРТНЁР</title>
<style>
*{margin:0;padding:0;box-sizing:border-box}
body{background:#1a1a1a;color:#e0e0e0;font-family:'Segoe UI',Arial,sans-serif;padding:20px}
h1{font-size:18px;margin-bottom:16px}
.card{background:#2a2a2a;border:1px solid #3a3a3a;border-radius:8px;padding:16px;margin-bottom:16px}
.card h2{font-size:14px;margin-bottom:12px;color:#aaa}
table{width:100%;border-collapse:collapse}
th{text-align:left;font-size:11px;color:#777;padding:6px 8px;border-bottom:1px solid #3a3a3a}
td{font-size:13px;padding:8px;border-bottom:1px solid #2f2f2f}
.badge{padding:2px 8px;border-radius:4px;font-size:11px}
.badge-completed{background:#2ecc71;color:#000}
.badge-pending{background:#f39c12;color:#000}
.badge-failed{background:#e74c3c;color:#fff}
.badge-rejected{background:#95a5a6;color:#000}
.badge-active{background:#3498db;color:#fff}
.grid-3{display:grid;grid-template-columns:repeat(4,1fr);gap:16px;margin-bottom:16px}
.grid-2{display:grid;grid-template-columns:1fr 1fr;gap:16px}
.metric{background:#2a2a2a;border:1px solid #3a3a3a;border-radius:8px;padding:16px;text-align:center}
.metric-val{font-size:24px;font-weight:bold;color:#4a90e2}
.metric-label{font-size:12px;color:#777;margin-top:4px}
.empty{text-align:center;color:#555;padding:20px;font-size:13px}
button{padding:4px 10px;border:none;border-radius:4px;cursor:pointer;font-size:12px;margin-right:6px}
.btn-ok{background:#2ecc71;color:#000}
.btn-rej{background:#e74c3c;color:#fff}
.btn-refresh{background:#4a90e2;color:#fff;font-size:13px;padding:8px 14px;margin-bottom:16px}
.payload{font-size:11px;color:#888;max-width:300px;word-break:break-word}
.err{color:#e74c3c;font-size:11px}
@media(max-width:768px){.grid-3{grid-template-columns:1fr 1fr}.grid-2{grid-template-columns:1fr}}
</style>
</head>
<body>
<h1>ПАРТНЁР</h1>
<button class="btn-refresh" onclick="load()">Обновить данные</button>
<div class="grid-3" id="metrics"></div>
<div class="card">
  <h2>Ожидают одобрения</h2>
  <div id="pending"><div class="empty">Загрузка...</div></div>
</div>
<div class="grid-2">
  <div class="card">
    <h2>История задач</h2>
    <div id="history"><div class="empty">Загрузка...</div></div>
  </div>
  <div class="card">
    <h2>Журнал аудита</h2>
    <div id="audit"><div class="empty">Загрузка...</div></div>
  </div>
</div>
<script>
const OP_RU = {
  "add_product":"Добавление / обновление товара",
  "create_marketing_post":"Создание рекламного поста",
  "publish_post":"Публикация поста",
  "restore_offer":"Восстановление товара из архива",
  "register_network":"Регистрация партнёрской сети",
  "health_check":"Диагностика системы",
  "queue_stats":"Статистика очереди задач",
  "storage_stats":"Статистика хранилища",
  "find_products":"Отчёт по каталогу товаров",
  "run_scout_discovery":"Разведка партнёрских сетей",
  "list_discovered_networks":"Список разведанных сетей",
  "process_inbox":"Разбор входящих файлов",
  "backup_data":"Резервное копирование",
  "list_backups":"Список резервных копий",
  "maintenance_cycle":"Цикл обслуживания",
  "write_note":"Сохранение заметки",
  "list_notes":"Список заметок",
  "search_notes":"Поиск по заметкам",
  "export_digest":"Сборка дайджеста",
  "read_digest":"Чтение дайджеста",
  "export_metrics":"Экспорт метрик",
  "list_reports":"Список отчётов",
  "list_pending_approvals":"Список ожидающих одобрения",
  "attempt_auto_connect":"Автоподключение сети",
  "get_catalog_report":"Отчёт по каталогу",
  "ping":"Проверка связи"
};
const STATUS_RU = {
  "PENDING":"В очереди","RUNNING":"Выполняется","WAITING_APPROVAL":"Ждёт одобрения",
  "WAITING_MANUAL":"Ждёт человека","COMPLETED":"Выполнено","FAILED":"Ошибка",
  "REJECTED":"Отклонено","BLOCKED":"Заблокировано"
};
const STATUS_CLASS = {
  "PENDING":"badge-pending","RUNNING":"badge-active","WAITING_APPROVAL":"badge-pending",
  "WAITING_MANUAL":"badge-pending","COMPLETED":"badge-completed","FAILED":"badge-failed",
  "REJECTED":"badge-rejected","BLOCKED":"badge-failed"
};
const EVENT_RU = {
  "heartbeat_check":"Пульс ядра","task_execution":"Выполнение задачи",
  "partner_publication":"Публикация партнёра","partner_publication_update":"Обновление публикации",
  "partner_publication_guard":"Защита публикации","partner_network":"Партнёрская сеть",
  "partner_price_monitor":"Мониторинг цен","partner_delivery_label":"Метка доставки",
  "partner_offer_restore":"Восстановление товара","policy_evaluation":"Проверка политики",
  "module_registry":"Реестр модулей","approval_request":"Запрос одобрения",
  "manual_request":"Ручное действие","system_error":"Системная ошибка","recovery":"Восстановление"
};
const DECISION_RU = {
  "ALLOWED":"Разрешено","ALLOW":"Разрешено","DENY":"Отказано","COMPLETED":"Завершено",
  "FAILED":"Ошибка","PUBLISHED":"Опубликовано","UPDATED":"Обновлено","RESTORED":"Восстановлено",
  "REGISTERED":"Зарегистрировано","ENABLED":"Включено","DISABLED":"Выключено",
  "APPROVED":"Одобрено","REJECTED":"Отклонено",
  "EXTENDED_DELIVERY_OVER_14D":"Доставка более 14 дней","PRICE_SPIKE_OVER_15PCT":"Скачок цены более 15%"
};

function opName(s){return OP_RU[s]||s||"—";}
function statusName(s){return STATUS_RU[s]||s||"—";}
function eventName(s){return EVENT_RU[s]||s||"—";}
function decisionName(s){return DECISION_RU[s]||s||"—";}

function statusBadge(s){
  const cls = STATUS_CLASS[s]||'badge-active';
  return '<span class="badge '+cls+'">'+statusName(s)+'</span>';
}

function fmtTime(iso){
  if(!iso)return '—';
  const d = new Date(iso);
  if(isNaN(d.getTime()))return iso;
  return d.toLocaleString('ru-RU',{day:'2-digit',month:'2-digit',year:'numeric',hour:'2-digit',minute:'2-digit'});
}

function humanizePayload(op, raw){
  let p;
  try{ p = typeof raw==='string'?JSON.parse(raw):raw; }catch(e){ return '—'; }
  if(!p||typeof p!=='object')return '—';
  if(op==='add_product'){
    const parts=[];
    if(p.title)parts.push('товар: '+p.title);
    if(p.price_rub!==undefined)parts.push('цена: '+p.price_rub+' руб');
    if(p.delivery_days_rf!==undefined)parts.push('доставка: '+p.delivery_days_rf+' дн');
    return parts.join(' · ')||'—';
  }
  if(op==='create_marketing_post'||op==='publish_post'){
    const parts=[];
    if(p.offer_id)parts.push('товар: '+String(p.offer_id).substring(0,8)+'…');
    if(p.channel)parts.push('канал: '+p.channel);
    return parts.join(' · ')||'—';
  }
  if(op==='restore_offer'){
    return p.offer_id?('товар: '+String(p.offer_id).substring(0,8)+'…'):'—';
  }
  if(op==='register_network'){
    return p.name?('сеть: '+p.name):'—';
  }
  if(op==='run_scout_discovery'){
    return 'поиск новых партнёрских сетей';
  }
  const keys=Object.keys(p);
  if(!keys.length)return '—';
  return keys.slice(0,3).map(k=>k+': '+String(p[k]).substring(0,20)).join(' · ');
}

function renderTable(id, rows, cols){
  const el=document.getElementById(id);
  if(!rows.length){el.innerHTML='<div class="empty">Нет данных</div>';return;}
  let h='<table><tr>'+cols.map(c=>'<th>'+c[1]+'</th>').join('')+'</tr>';
  rows.forEach(r=>{
    h+='<tr>'+cols.map(c=>{
      const v=c[2](r);
      const cls=c[3]||'';
      return '<td class="'+cls+'">'+v+'</td>';
    }).join('')+'</tr>';
  });
  h+='</table>';
  el.innerHTML=h;
}

async function load(){
  try{
    const m=await(await fetch('/api/metrics')).json();
    document.getElementById('metrics').innerHTML=
      '<div class="metric"><div class="metric-val">'+m.offers+'</div><div class="metric-label">Товаров</div></div>'+
      '<div class="metric"><div class="metric-val">'+m.publications+'</div><div class="metric-label">Постов</div></div>'+
      '<div class="metric"><div class="metric-val">'+m.priority+'</div><div class="metric-label">Приоритетных</div></div>'+
      '<div class="metric"><div class="metric-val">'+m.networks+'</div><div class="metric-label">Сетей</div></div>';

    const p=await(await fetch('/api/pending')).json();
    if(p.length){
      let h='<table><tr><th>Операция</th><th>Данные</th><th>Действия</th></tr>';
      p.forEach(r=>{
        h+='<tr><td>'+opName(r.operation_type)+'</td>'+
           '<td class="payload">'+humanizePayload(r.operation_type,r.payload_json)+'</td>'+
           '<td><button class="btn-ok" onclick="approve(\\''+r.task_id+'\\')">Одобрить</button>'+
           '<button class="btn-rej" onclick="reject(\\''+r.task_id+'\\')">Отклонить</button></td></tr>';
      });
      h+='</table>';
      document.getElementById('pending').innerHTML=h;
    } else {
      document.getElementById('pending').innerHTML='<div class="empty">Нет задач, требующих одобрения. Агент работает автономно.</div>';
    }

    const hist=await(await fetch('/api/history')).json();
    renderTable('history',hist,[
      ['op','Операция',r=>opName(r.operation_type)],
      ['st','Статус',r=>statusBadge(r.status)],
      ['er','Примечание',r=>r.error_message?'<span class="err">'+r.error_message+'</span>':'—','payload'],
      ['tm','Время',r=>fmtTime(r.created_at)]
    ]);

    const audit=await(await fetch('/api/audit')).json();
    renderTable('audit',audit,[
      ['ev','Событие',r=>eventName(r.event_type)],
      ['dc','Решение',r=>decisionName(r.decision)],
      ['op','Операция',r=>opName(r.operation_type)],
      ['tm','Время',r=>fmtTime(r.created_at)]
    ]);
  }catch(e){console.error(e);}
}

async function approve(id){
  if(!confirm('Одобрить выполнение этой задачи?'))return;
  await fetch('/api/approve',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({task_id:id})});
  load();
}
async function reject(id){
  const reason=prompt('Причина отклонения:','Отклонено пользователем');
  if(reason===null)return;
  await fetch('/api/reject',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({task_id:id,reason:reason})});
  load();
}
load();
setInterval(load,8000);
</script>
</body>
</html>
"""

if __name__ == "__main__":
    server = HTTPServer(("127.0.0.1", 8080), Handler)
    print("ПАРТНЁР запущен: http://127.0.0.1:8080")
    server.serve_forever()