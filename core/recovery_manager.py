from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import shutil
from typing import Any

from storage.database import write_audit_event


def compute_file_sha256(file_path: Path) -> str:
    h = hashlib.sha256()
    with file_path.open("rb") as f:
        while True:
            chunk = f.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def create_code_checkpoint(
    project_root: Path,
    checkpoint_dir: Path,
    *,
    relative_files: list[str],
    db_path: Path | None = None,
    actor_id: int | None = None,
) -> dict[str, Any]:
    """Создаёт контрольную точку исходного кода с манифестом SHA-256."""
    root = project_root.resolve()
    ckpt = checkpoint_dir.resolve()
    ckpt.mkdir(parents=True, exist_ok=True)

    manifest: dict[str, str] = {}
    copied: list[str] = []

    for rel in relative_files:
        clean_rel = Path(rel)
        src = (root / clean_rel).resolve()
        if root not in src.parents or not src.is_file():
            continue
        dst = (ckpt / clean_rel).resolve()
        if ckpt not in dst.parents and dst != ckpt:
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        manifest[str(clean_rel).replace("\\", "/")] = compute_file_sha256(src)
        copied.append(str(clean_rel).replace("\\", "/"))

    manifest_file = ckpt / "manifest.json"
    manifest_file.write_text(
        json.dumps(
            {
                "created_at": datetime.now(timezone.utc).isoformat(),
                "files": manifest,
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    if db_path is not None:
        write_audit_event(
            db_path,
            event_type="code_checkpoint",
            decision="CREATED",
            details={"checkpoint_dir": str(ckpt), "files_count": len(copied)},
            actor_id=actor_id,
            owner_id=actor_id,
            operation_type="create_code_checkpoint",
        )

    return {
        "checkpoint_dir": str(ckpt),
        "manifest_path": str(manifest_file),
        "files_count": len(copied),
        "files": copied,
    }


def verify_and_restore_code(
    project_root: Path,
    checkpoint_dir: Path,
    *,
    db_path: Path | None = None,
    actor_id: int | None = None,
) -> dict[str, Any]:
    """Проверяет целостность файлов по manifest.json и восстанавливает повреждённые/изменённые файлы."""
    root = project_root.resolve()
    ckpt = checkpoint_dir.resolve()
    manifest_file = ckpt / "manifest.json"
    if not manifest_file.is_file():
        raise FileNotFoundError(f"Манифест контрольной точки не найден: {manifest_file}")

    doc = json.loads(manifest_file.read_text(encoding="utf-8"))
    expected_map: dict[str, str] = doc.get("files") or {}
    restored: list[str] = []
    intact: list[str] = []

    for rel_str, expected_hash in expected_map.items():
        clean_rel = Path(rel_str)
        src = (ckpt / clean_rel).resolve()
        dst = (root / clean_rel).resolve()
        if not src.is_file() or root not in dst.parents:
            continue

        need_restore = True
        if dst.is_file() and compute_file_sha256(dst) == expected_hash:
            need_restore = False

        if need_restore:
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            restored.append(rel_str)
        else:
            intact.append(rel_str)

    if db_path is not None:
        write_audit_event(
            db_path,
            event_type="code_recovery",
            decision="RESTORED" if restored else "VERIFIED",
            details={"intact_count": len(intact), "restored": restored},
            actor_id=actor_id,
            owner_id=actor_id,
            operation_type="verify_and_restore_code",
        )

    return {
        "intact_count": len(intact),
        "restored_count": len(restored),
        "restored": restored,
    }