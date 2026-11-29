from pathlib import Path

from core.task_queue import init_task_queue
from core.task_runner import init_db, startup_recovery
from handlers import build_handlers
from runner_loop import print_recent_audit, run_loop_with_ctrl_c
from security.permissions import AutonomyMode, normalize_mode


def main() -> None:
    db_path = Path("data/partner.db")
    workspace_id = 1
    owner_id = 1
    mode = normalize_mode("AUTOMATIC") if callable(normalize_mode) else AutonomyMode.AUTOMATIC
    mode_str = mode.value if hasattr(mode, "value") else str(mode)

    init_db(db_path)
    init_task_queue(db_path)

    recovered = startup_recovery(db_path)
    print(f"[AGENT] Startup recovery: {recovered}")

    handlers = build_handlers()

    run_loop_with_ctrl_c(
        db_path=db_path,
        workspace_id=workspace_id,
        owner_id=owner_id,
        handlers=handlers,
        mode_str=mode_str,
        poll_interval=1.0,
        max_idle_steps=2,
        snapshot_interval_sec=15.0,
    )
    print_recent_audit(db_path=db_path, limit=5)
    print("[AGENT] Остановлен.")


if __name__ == "__main__":
    main()