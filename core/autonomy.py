# core/autonomy.py
from typing import Tuple, Optional
from storage.models import Workspace, Task, AutonomyMode, TaskStatus
from core.governance import GovernanceManager


class AutonomyDecisionMaker:
    def __init__(self, db_session, governance_manager: GovernanceManager):
        self.db = db_session
        self.gov = governance_manager

    def resolve_action_mode(self, task: Task, workspace: Workspace) -> Tuple[AutonomyMode, Optional[str]]:
        """
        Определяет режим выполнения для задачи.
        Возвращает: (Режим, Причина_Ограничения_if_Disabled)

        Логика приоритета:
        1. Системные запреты (DISABLED всегда побеждает).
        2. Настройки рабочего пространства (default_autonomy_mode).
        3. Тип операции (некоторые операции могут требовать APPROVAL независимо от настроек).
        """

        # 1. Проверка системных запретов (через Governance)
        if not self.gov.check_system_permission(task.payload_json.get('action_type')):
            return AutonomyMode.DISABLED, "System-wide ban active"

        # 2. Проверка финансовых ограничений (если операция платная)
        if task.payload_json.get('is_paid_operation', False):
            if not self.gov.check_budget_available(workspace.id, task.payload_json.get('estimated_cost', 0)):
                return AutonomyMode.DISABLED, "Insufficient budget or no authorization"

            # Требование Дополнения п.6.3: Платные операции требуют явного разрешения
            # Здесь можно добавить проверку флага paid_spending_authorized

        # 3. Определение базового режима из настроек WS
        base_mode = workspace.default_autonomy_mode

        # 4. Специальные правила типов операций
        # Пример: Публикация в соцсети всегда требует APPROVAL, даже если WS в AUTO
        if task.payload_json.get('operation_category') == 'EXTERNAL_PUBLICATION':
            # Можно переопределить на APPROVAL, если политика компании строгая
            pass

        return base_mode, None

    def prepare_execution_context(self, task: Task) -> dict:
        """
        Формирует Trusted Context (Дополнение п.7).
        Важно: НЕ доверять данным внутри task.payload_json о владельце!
        Берем все из БД.
        """
        ws = self.db.query(Workspace).filter(Workspace.id == task.workspace_id).first()
        if not ws:
            raise ValueError(f"Workspace {task.workspace_id} not found for Task {task.id}")

        user = ws.owner  # Получаем владельца из связи

        return {
            "task_id": task.id,
            "workspace_id": ws.id,
            "owner_id": user.id,
            "owner_role": user.role.value,
            "autonomy_mode": task.autonomy_mode_resolved,  # Уже решенный выше
            "payload_safe_view": self._sanitize_payload(task.payload_json),
            "timestamp": task.created_at.isoformat()
        }

    def _sanitize_payload(self, payload: dict) -> dict:
        """Убирает из payload потенциально опасные поля, которые должны браться из БД."""
        safe_copy = payload.copy()
        # Удаляем любые попытки указать другого владельца или бюджет внутри payload
        unsafe_keys = ['owner_id', 'budget_limit', 'permissions_override']
        for key in unsafe_keys:
            safe_copy.pop(key, None)
        return safe_copy
