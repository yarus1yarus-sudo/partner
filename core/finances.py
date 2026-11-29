from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
import sqlite3
from typing import Any
import uuid

from storage.database import get_connection, init_db, utc_now, write_audit_event

CURRENCY_RUB = "RUB"


def _to_rub(amount: Any) -> Decimal:
    dec = Decimal(str(amount))
    if dec.is_nan() or dec.is_infinite():
        raise ValueError("Некорректная сумма в рублях")
    return dec.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _format_rub(amount: Decimal) -> str:
    return f"{amount:.2f}"


@dataclass(frozen=True)
class FinancialAccountRecord:
    workspace_id: int
    currency: str
    paid_mode_enabled: bool
    available_rub: str
    reserved_rub: str
    spent_rub: str
    budget_limit_rub: str | None
    updated_at: str


def init_finance_tables(db_path: str | Path) -> None:
    init_db(db_path)
    with get_connection(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS financial_accounts (
                workspace_id INTEGER PRIMARY KEY,
                currency TEXT NOT NULL DEFAULT 'RUB',
                paid_mode_enabled INTEGER NOT NULL DEFAULT 0,
                available_rub TEXT NOT NULL DEFAULT '0.00',
                reserved_rub TEXT NOT NULL DEFAULT '0.00',
                spent_rub TEXT NOT NULL DEFAULT '0.00',
                budget_limit_rub TEXT,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (workspace_id) REFERENCES workspaces(id) ON DELETE RESTRICT
            );

            CREATE TABLE IF NOT EXISTS financial_reservations (
                reservation_id TEXT PRIMARY KEY,
                workspace_id INTEGER NOT NULL,
                task_id TEXT,
                purpose TEXT NOT NULL,
                amount_rub TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN ('RESERVED', 'COMMITTED', 'RELEASED')),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (workspace_id) REFERENCES workspaces(id) ON DELETE RESTRICT
            );
            """
        )
        conn.commit()


def ensure_financial_account(db_path: str | Path, *, workspace_id: int) -> FinancialAccountRecord:
    init_finance_tables(db_path)
    ws_id = int(workspace_id)
    now = utc_now()
    with get_connection(db_path) as conn:
        ws = conn.execute(
            "SELECT id, paid_mode_enabled FROM workspaces WHERE id = ?",
            (ws_id,),
        ).fetchone()
        if ws is None:
            raise ValueError(f"Рабочее пространство #{ws_id} не найдено")

        row = conn.execute(
            "SELECT * FROM financial_accounts WHERE workspace_id = ?",
            (ws_id,),
        ).fetchone()
        if row is None:
            conn.execute(
                """
                INSERT INTO financial_accounts (
                    workspace_id, currency, paid_mode_enabled,
                    available_rub, reserved_rub, spent_rub, budget_limit_rub, updated_at
                ) VALUES (?, 'RUB', ?, '0.00', '0.00', '0.00', NULL, ?)
                """,
                (ws_id, int(ws["paid_mode_enabled"] or 0), now),
            )
            conn.commit()
            row = conn.execute(
                "SELECT * FROM financial_accounts WHERE workspace_id = ?",
                (ws_id,),
            ).fetchone()

    return _row_to_account(row)


def configure_financial_account(
    db_path: str | Path,
    *,
    workspace_id: int,
    actor_id: int,
    paid_mode_enabled: bool | None = None,
    top_up_rub: Any = None,
    budget_limit_rub: Any = None,
) -> FinancialAccountRecord:
    acc = ensure_financial_account(db_path, workspace_id=workspace_id)
    ws_id = int(workspace_id)
    avail = _to_rub(acc.available_rub)
    limit_val = _to_rub(budget_limit_rub) if budget_limit_rub is not None else (
        _to_rub(acc.budget_limit_rub) if acc.budget_limit_rub is not None else None
    )
    paid_flag = acc.paid_mode_enabled if paid_mode_enabled is None else bool(paid_mode_enabled)

    if top_up_rub is not None:
        inc = _to_rub(top_up_rub)
        if inc < Decimal("0.00"):
            raise ValueError("Сумма пополнения не может быть отрицательной")
        avail = avail + inc

    if limit_val is not None and limit_val < Decimal("0.00"):
        raise ValueError("Лимит бюджета не может быть отрицательным")

    now = utc_now()
    with get_connection(db_path) as conn:
        conn.execute(
            "UPDATE workspaces SET paid_mode_enabled = ? WHERE id = ?",
            (1 if paid_flag else 0, ws_id),
        )
        conn.execute(
            """
            UPDATE financial_accounts
            SET paid_mode_enabled = ?,
                available_rub = ?,
                budget_limit_rub = ?,
                updated_at = ?
            WHERE workspace_id = ?
            """,
            (
                1 if paid_flag else 0,
                _format_rub(avail),
                _format_rub(limit_val) if limit_val is not None else None,
                now,
                ws_id,
            ),
        )
        conn.commit()
        row = conn.execute(
            "SELECT * FROM financial_accounts WHERE workspace_id = ?",
            (ws_id,),
        ).fetchone()

    write_audit_event(
        db_path,
        event_type="finance_config",
        decision="UPDATED",
        details={
            "paid_mode_enabled": paid_flag,
            "available_rub": _format_rub(avail),
            "budget_limit_rub": _format_rub(limit_val) if limit_val is not None else None,
        },
        actor_id=actor_id,
        workspace_id=ws_id,
        operation_type="configure_financial_account",
    )
    return _row_to_account(row)


def reserve_funds_rub(
    db_path: str | Path,
    *,
    workspace_id: int,
    amount_rub: Any,
    purpose: str,
    task_id: str | None = None,
    actor_id: int | None = None,
) -> tuple[bool, str, str | None]:
    """Атомарно резервирует средства в рублях при включённом платном режиме и наличии лимита/остатка."""
    acc = ensure_financial_account(db_path, workspace_id=workspace_id)
    ws_id = int(workspace_id)
    amt = _to_rub(amount_rub)
    if amt <= Decimal("0.00"):
        return False, "Сумма резервирования должна быть больше 0.00 RUB", None

    if not acc.paid_mode_enabled:
        write_audit_event(
            db_path,
            event_type="finance_reserve",
            decision="DENY",
            details={"reason": "Платный режим выключен", "amount_rub": _format_rub(amt), "purpose": purpose},
            actor_id=actor_id,
            workspace_id=ws_id,
            task_id=task_id,
            operation_type="reserve_funds_rub",
        )
        return False, "Платные траты запрещены: платный режим выключен по умолчанию", None

    avail = _to_rub(acc.available_rub)
    reserved = _to_rub(acc.reserved_rub)
    spent = _to_rub(acc.spent_rub)
    limit_val = _to_rub(acc.budget_limit_rub) if acc.budget_limit_rub is not None else None

    if avail < amt:
        return False, f"Недостаточно доступных средств: доступно {avail} RUB, требуется {amt} RUB", None

    if limit_val is not None and (reserved + spent + amt) > limit_val:
        return False, f"Превышен установленный лимит бюджета ({limit_val} RUB)", None

    res_id = str(uuid.uuid4())
    now = utc_now()
    new_avail = avail - amt
    new_reserved = reserved + amt

    with get_connection(db_path) as conn:
        conn.execute(
            """
            INSERT INTO financial_reservations (
                reservation_id, workspace_id, task_id, purpose, amount_rub, status, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, 'RESERVED', ?, ?)
            """,
            (res_id, ws_id, task_id, str(purpose), _format_rub(amt), now, now),
        )
        conn.execute(
            """
            UPDATE financial_accounts
            SET available_rub = ?, reserved_rub = ?, updated_at = ?
            WHERE workspace_id = ?
            """,
            (_format_rub(new_avail), _format_rub(new_reserved), now, ws_id),
        )
        conn.commit()

    write_audit_event(
        db_path,
        event_type="finance_reserve",
        decision="RESERVED",
        details={"reservation_id": res_id, "amount_rub": _format_rub(amt), "purpose": purpose},
        actor_id=actor_id,
        workspace_id=ws_id,
        task_id=task_id,
        operation_type="reserve_funds_rub",
    )
    return True, "Средства зарезервированы", res_id


def commit_reservation_rub(
    db_path: str | Path,
    *,
    reservation_id: str,
    actor_id: int | None = None,
) -> tuple[bool, str]:
    now = utc_now()
    with get_connection(db_path) as conn:
        res_row = conn.execute(
            "SELECT * FROM financial_reservations WHERE reservation_id = ?",
            (reservation_id,),
        ).fetchone()
        if res_row is None:
            return False, "Резерв не найден"
        if res_row["status"] != "RESERVED":
            return False, f"Резерв уже в статусе {res_row['status']}"

        ws_id = int(res_row["workspace_id"])
        amt = _to_rub(res_row["amount_rub"])
        acc_row = conn.execute(
            "SELECT * FROM financial_accounts WHERE workspace_id = ?",
            (ws_id,),
        ).fetchone()
        reserved = _to_rub(acc_row["reserved_rub"]) - amt
        spent = _to_rub(acc_row["spent_rub"]) + amt

        conn.execute(
            "UPDATE financial_reservations SET status = 'COMMITTED', updated_at = ? WHERE reservation_id = ?",
            (now, reservation_id),
        )
        conn.execute(
            """
            UPDATE financial_accounts
            SET reserved_rub = ?, spent_rub = ?, updated_at = ?
            WHERE workspace_id = ?
            """,
            (_format_rub(max(Decimal("0.00"), reserved)), _format_rub(spent), now, ws_id),
        )
        conn.commit()

    write_audit_event(
        db_path,
        event_type="finance_commit",
        decision="COMMITTED",
        details={"reservation_id": reservation_id, "amount_rub": _format_rub(amt)},
        actor_id=actor_id,
        workspace_id=ws_id,
        task_id=res_row["task_id"],
        operation_type="commit_reservation_rub",
    )
    return True, "Расход зафиксирован"


def release_reservation_rub(
    db_path: str | Path,
    *,
    reservation_id: str,
    actor_id: int | None = None,
) -> tuple[bool, str]:
    now = utc_now()
    with get_connection(db_path) as conn:
        res_row = conn.execute(
            "SELECT * FROM financial_reservations WHERE reservation_id = ?",
            (reservation_id,),
        ).fetchone()
        if res_row is None:
            return False, "Резерв не найден"
        if res_row["status"] != "RESERVED":
            return False, f"Резерв уже в статусе {res_row['status']}"

        ws_id = int(res_row["workspace_id"])
        amt = _to_rub(res_row["amount_rub"])
        acc_row = conn.execute(
            "SELECT * FROM financial_accounts WHERE workspace_id = ?",
            (ws_id,),
        ).fetchone()
        avail = _to_rub(acc_row["available_rub"]) + amt
        reserved = _to_rub(acc_row["reserved_rub"]) - amt

        conn.execute(
            "UPDATE financial_reservations SET status = 'RELEASED', updated_at = ? WHERE reservation_id = ?",
            (now, reservation_id),
        )
        conn.execute(
            """
            UPDATE financial_accounts
            SET available_rub = ?, reserved_rub = ?, updated_at = ?
            WHERE workspace_id = ?
            """,
            (_format_rub(avail), _format_rub(max(Decimal("0.00"), reserved)), now, ws_id),
        )
        conn.commit()

    write_audit_event(
        db_path,
        event_type="finance_release",
        decision="RELEASED",
        details={"reservation_id": reservation_id, "amount_rub": _format_rub(amt)},
        actor_id=actor_id,
        workspace_id=ws_id,
        task_id=res_row["task_id"],
        operation_type="release_reservation_rub",
    )
    return True, "Резерв возвращён в доступные средства"


def _row_to_account(row: sqlite3.Row) -> FinancialAccountRecord:
    return FinancialAccountRecord(
        workspace_id=int(row["workspace_id"]),
        currency=str(row["currency"] or CURRENCY_RUB),
        paid_mode_enabled=bool(row["paid_mode_enabled"]),
        available_rub=str(row["available_rub"]),
        reserved_rub=str(row["reserved_rub"]),
        spent_rub=str(row["spent_rub"]),
        budget_limit_rub=str(row["budget_limit_rub"]) if row["budget_limit_rub"] is not None else None,
        updated_at=str(row["updated_at"]),
    )