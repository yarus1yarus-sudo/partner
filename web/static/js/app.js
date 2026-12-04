// Обновление состояния агента каждые 5 секунд
async function updateAgentStatus() {
    try {
        const response = await fetch('/api/status');
        const data = await response.json();

        const statusEl = document.getElementById('agent-status');
        if (!statusEl) return;

        const agent = data.agent;
        const summary = data.summary;

        // Обновляем индикатор состояния
        statusEl.className = `agent-status status-${agent.color}`;
        document.getElementById('status-title').textContent = agent.status;
        document.getElementById('status-detail').textContent = 
            agent.current_task 
                ? `Текущая задача: ${agent.current_task}`
                : `Последняя активность: ${agent.last_activity || 'нет данных'}`;

        // Обновляем сводку
        if (summary) {
            document.getElementById('pending-tasks').textContent = summary.pending_tasks || 0;
            document.getElementById('running-tasks').textContent = summary.running_tasks || 0;
            document.getElementById('completed-tasks').textContent = summary.completed_tasks || 0;
            document.getElementById('failed-tasks').textContent = summary.failed_tasks || 0;
            document.getElementById('networks-count').textContent = summary.discovered_networks || 0;
        }
    } catch (e) {
        console.error('Ошибка обновления статуса:', e);
    }
}

// Загрузка задач на странице "Работа агента"
async function loadTasks(statusFilter = null) {
    try {
        const url = statusFilter 
            ? `/api/tasks?status=${statusFilter}&limit=50`
            : '/api/tasks?limit=50';
        const response = await fetch(url);
        const data = await response.json();

        const tbody = document.getElementById('tasks-tbody');
        if (!tbody) return;

        if (!data.tasks || data.tasks.length === 0) {
            tbody.innerHTML = '<tr><td colspan="5" style="text-align:center;color:var(--text-secondary)">Нет задач</td></tr>';
            return;
        }

        tbody.innerHTML = data.tasks.map(task => {
            const badgeClass = {
                'PENDING': 'badge-pending',
                'RUNNING': 'badge-running',
                'COMPLETED': 'badge-completed',
                'FAILED': 'badge-failed'
            }[task.status] || 'badge-pending';

            const statusText = {
                'PENDING': 'Ожидает',
                'RUNNING': 'Выполняется',
                'COMPLETED': 'Завершена',
                'FAILED': 'Ошибка'
            }[task.status] || task.status;

            return `
                <tr>
                    <td>${task.operation_type}</td>
                    <td><span class="badge ${badgeClass}">${statusText}</span></td>
                    <td>${task.created_at || ''}</td>
                    <td>${task.error_message || task.result || '—'}</td>
                    <td>${task.id}</td>
                </tr>
            `;
        }).join('');
    } catch (e) {
        console.error('Ошибка загрузки задач:', e);
    }
}

// Загрузка журнала
async function loadAudit() {
    try {
        const response = await fetch('/api/audit?limit=100');
        const data = await response.json();

        const tbody = document.getElementById('audit-tbody');
        if (!tbody) return;

        if (!data.events || data.events.length === 0) {
            tbody.innerHTML = '<tr><td colspan="5" style="text-align:center;color:var(--text-secondary)">Журнал пуст</td></tr>';
            return;
        }

        tbody.innerHTML = data.events.map(event => `
            <tr>
                <td>${event.created_at}</td>
                <td>${event.event_type}</td>
                <td>${event.operation_type || '—'}</td>
                <td><span class="badge badge-completed">${event.decision}</span></td>
                <td>${event.details || '—'}</td>
            </tr>
        `).join('');
    } catch (e) {
        console.error('Ошибка загрузки журнала:', e);
    }
}

// Запуск при загрузке страницы
document.addEventListener('DOMContentLoaded', () => {
    updateAgentStatus();

    // Автообновление статуса каждые 5 секунд
    setInterval(updateAgentStatus, 5000);

    // Загружаем данные, если мы на соответствующих страницах
    if (document.getElementById('tasks-tbody')) {
        loadTasks();
        setInterval(() => loadTasks(), 10000);
    }
    if (document.getElementById('audit-tbody')) {
        loadAudit();
    }
});
