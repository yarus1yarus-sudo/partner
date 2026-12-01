# storage/models.py
import uuid
from datetime import datetime
from sqlalchemy import Column, String, Integer, Float, Boolean, DateTime, ForeignKey, JSON, Text, Enum as SQLEnum
from sqlalchemy.orm import relationship, declarative_base
import enum

Base = declarative_base()


# --- Enums for Statuses ---
class UserRole(str, enum.Enum):
    CREATOR = "creator"
    ADMIN = "admin"
    USER = "user"


class TaskStatus(str, enum.Enum):
    PENDING = "pending"  # Создана, ждет очереди
    CHECKING = "checking"  # Проверяются права и автономность
    AWAITING_APPROVAL = "awaiting_approval"  # Режим APPROVAL: ждем подтверждения
    AWAITING_MANUAL_INPUT = "awaiting_manual_input"  # Режим MANUAL: ждем данных от человека
    EXECUTING = "executing"  # Выполняется сейчас
    COMPLETED = "completed"  # Успешно завершена
    FAILED = "failed"  # Ошибка выполнения
    ARCHIVED_INTERNAL = "archived_internal"  # Внутренний архив (товар/кампания), но пост жив


class AutonomyMode(str, enum.Enum):
    AUTOMATIC = "automatic"
    APPROVAL = "approval"
    MANUAL = "manual"
    DISABLED = "disabled"


class FinancialState(str, enum.Enum):
    ACCRUED = "accrued"  # Начислено в сети
    CONFIRMED = "confirmed"  # Подтверждено сетью
    AVAILABLE_WITHDRAWAL = "available_withdrawal"  # Доступно к выводу
    WITHDRAWN = "withdrawn"  # Выведено
    RECEIVED_RUBLES = "received_rubles"  # Фактически получено на карту РФ


# --- Core Entities ---

class User(Base):
    """
    Хранит информацию о пользователях системы.
    Создатель тоже является пользователем, но с особыми флагами.
    """
    __tablename__ = 'users'

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    username = Column(String, unique=True, nullable=False)
    role = Column(SQLEnum(UserRole), nullable=False, default=UserRole.USER)
    is_creator = Column(Boolean, default=False)  # Явный флаг создателя

    created_at = Column(DateTime, default=datetime.utcnow)
    last_login = Column(DateTime, nullable=True)

    # Связь с рабочими пространствами
    workspaces = relationship("Workspace", back_populates="owner")


class Workspace(Base):
    """
    Рабочее пространство. Изоляция данных происходит здесь.
    Каждый пользователь (включая создателя) имеет минимум одно WS.
    """
    __tablename__ = 'workspaces'

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    owner_id = Column(String, ForeignKey('users.id'), nullable=False)
    name = Column(String, nullable=False)  # Название WS (например, "Основное", "Тестовое")

    # Настройки автономии по умолчанию для этого WS
    default_autonomy_mode = Column(SQLEnum(AutonomyMode), default=AutonomyMode.AUTOMATIC)

    # Финансовые настройки
    budget_limit_rubles = Column(Float, default=0.0)  # Максимальный месячный лимит расходов
    current_balance_rubles = Column(Float, default=0.0)  # Текущий доступный остаток

    created_at = Column(DateTime, default=datetime.utcnow)

    owner = relationship("User", back_populates="workspaces")
    tasks = relationship("Task", back_populates="workspace")


class PermissionGrant(Base):
    """
    Выборочные полномочия администраторов.
    Позволяет создателю давать права только на конкретные действия.
    """
    __tablename__ = 'permission_grants'

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    admin_user_id = Column(String, ForeignKey('users.id'), nullable=False)  # Кому дали право
    granted_by_user_id = Column(String, ForeignKey('users.id'),
                                nullable=False)  # Кто дал право (Создатель или другой Админ)

    action_code = Column(String, nullable=False)  # Код действия, напр.: "manage_users", "view_financials"
    scope_workspace_id = Column(String, ForeignKey('workspaces.id'),
                                nullable=True)  # Если null - глобально для всех WS админа

    granted_at = Column(DateTime, default=datetime.utcnow)
    expires_at = Column(DateTime, nullable=True)  # Срок действия права
    is_revoked = Column(Boolean, default=False)


class Task(Base):
    """
    Единица работы агента.
    Payload хранится как JSON, но контекст берется из связанных таблиц.
    """
    __tablename__ = 'tasks'

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    workspace_id = Column(String, ForeignKey('workspaces.id'), nullable=False)

    title = Column(String, nullable=False)
    description = Column(Text, nullable=True)

    status = Column(SQLEnum(TaskStatus), default=TaskStatus.PENDING)
    autonomy_mode_resolved = Column(SQLEnum(AutonomyMode), nullable=True)  # Какой режим выбрал центр автономии

    payload_json = Column(JSON, nullable=False)  # Данные задачи (URL товара, текст поста и т.д.)
    result_json = Column(JSON, nullable=True)  # Результат выполнения

    error_message = Column(Text, nullable=True)
    retry_count = Column(Integer, default=0)
    max_retries = Column(Integer, default=3)

    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    started_at = Column(DateTime, nullable=True)
    completed_at = Column(DateTime, nullable=True)

    workspace = relationship("Workspace", back_populates="tasks")


class ApprovalRequest(Base):
    """
    Для режима APPROVAL. Хранит запрос на подтверждение операции.
    """
    __tablename__ = 'approval_requests'

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    task_id = Column(String, ForeignKey('tasks.id'), nullable=False)
    workspace_id = Column(String, ForeignKey('workspaces.id'), nullable=False)

    operation_summary = Column(Text, nullable=False)  # Что именно будет сделано
    data_checksum = Column(String, nullable=False)  # Хеш данных операции (защита от подмены после подтверждения)

    status = Column(String, default='PENDING')  # PENDING, APPROVED, REJECTED, EXPIRED
    decided_by_user_id = Column(String, ForeignKey('users.id'), nullable=True)
    decided_at = Column(DateTime, nullable=True)

    created_at = Column(DateTime, default=datetime.utcnow)
    expires_at = Column(DateTime, nullable=False)  # Срок жизни запроса


class ManualInputRequest(Base):
    """
    Для режима MANUAL. Хранит запрос к человеку на ввод данных (CAPTCHA, SMS, выбор варианта).
    """
    __tablename__ = 'manual_input_requests'

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    task_id = Column(String, ForeignKey('tasks.id'), nullable=False)
    workspace_id = Column(String, ForeignKey('workspaces.id'), nullable=False)

    request_type = Column(String, nullable=False)  # e.g., "SMS_CODE", "IMAGE_CAPTCHA", "CHOICE_OPTION"
    instruction_text = Column(Text, nullable=False)  # Инструкция для пользователя

    response_data = Column(JSON, nullable=True)  # Ответ пользователя
    verified = Column(Boolean, default=False)

    created_at = Column(DateTime, default=datetime.utcnow)
    resolved_at = Column(DateTime, nullable=True)


class FinancialReservation(Base):
    """
    Атомарное резервирование средств перед платной операцией.
    """
    __tablename__ = 'financial_reservations'

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    workspace_id = Column(String, ForeignKey('workspaces.id'), nullable=False)
    task_id = Column(String, ForeignKey('tasks.id'), nullable=False)

    amount_rubles = Column(Float, nullable=False)
    currency_original = Column(String, nullable=True)  # Исходная валюта, если была конвертация
    exchange_rate_used = Column(Float, nullable=True)

    status = Column(String, default='RESERVED')  # RESERVED, SPENT, RELEASED, UNKNOWN_STATE

    created_at = Column(DateTime, default=datetime.utcnow)
    released_at = Column(DateTime, nullable=True)


class AuditLog(Base):
    """
    Неизменяемый журнал событий.
    """
    __tablename__ = 'audit_logs'

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    timestamp = Column(DateTime, default=datetime.utcnow)

    actor_user_id = Column(String, ForeignKey('users.id'), nullable=True)  # Кто инициировал (или система)
    workspace_id = Column(String, ForeignKey('workspaces.id'), nullable=True)

    event_type = Column(String, nullable=False)  # e.g., "TASK_CREATED", "PERMISSION_CHECK_FAILED", "FUNDS_RESERVED"
    details_json = Column(JSON, nullable=True)

    prev_hash = Column(String, nullable=True)  # Hash предыдущей записи (chain integrity)
    record_hash = Column(String, nullable=False)  # Hash этой записи


class ExternalObjectMap(Base):
    """
    Карта соответствия внутренних ID внешним объектам (для идемпотентности).
    Например: Internal_Task_ID <-> Telegram_Post_URL/ID
    """
    __tablename__ = 'external_object_map'

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    internal_ref_type = Column(String, nullable=False)  # e.g., "TASK", "PRODUCT", "LINK"
    internal_ref_id = Column(String, nullable=False)  # UUID нашей задачи/товара

    external_service_name = Column(String, nullable=False)  # e.g., "TELEGRAM", "Vkontakte", "AliExpress"
    external_object_id = Column(String, nullable=True)  # ID поста/ссылки у провайдера
    external_url = Column(String, nullable=True)

    verification_status = Column(String, default='UNKNOWN')  # VERIFIED, NOT_FOUND, ERROR
    last_verified_at = Column(DateTime, nullable=True)