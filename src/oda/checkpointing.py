from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any, Optional


STAGE_ORDER = [
    "s1_collect",
    "s2_filter",
    "s3_synthesize",
    "s4_feasibility",
    "s5_evidence",
    "s5b_deep_synthesis",
    "s6_narrate",
    "s7_ic_score",
    "s8_dedupe",
]


class CheckpointStore:
    """File-based checkpoint storage for one logical run key."""

    def __init__(self, run_dir: Path) -> None:
        self.run_dir = run_dir
        self.checkpoints_dir = run_dir / "checkpoints"
        self.manifest_path = run_dir / "run_manifest.json"

    def ensure_dirs(self) -> None:
        self.checkpoints_dir.mkdir(parents=True, exist_ok=True)

    def exists(self) -> bool:
        return self.run_dir.exists()

    def stage_path(self, stage: str) -> Path:
        return self.checkpoints_dir / f"{stage}.json"

    def save_manifest(self, payload: dict[str, Any]) -> None:
        self.ensure_dirs()
        self.manifest_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    def load_manifest(self) -> Optional[dict[str, Any]]:
        if not self.manifest_path.exists():
            return None
        return json.loads(self.manifest_path.read_text(encoding="utf-8"))

    def save_stage(self, stage: str, payload: dict[str, Any]) -> None:
        self.ensure_dirs()
        self.stage_path(stage).write_text(json.dumps(payload, indent=2), encoding="utf-8")

    def load_stage(self, stage: str) -> Optional[dict[str, Any]]:
        path = self.stage_path(stage)
        if not path.exists():
            return None
        return json.loads(path.read_text(encoding="utf-8"))

    def latest_completed_stage(self) -> str:
        latest = ""
        for stage in STAGE_ORDER:
            if self.stage_path(stage).exists():
                latest = stage
        return latest

    def clear(self) -> None:
        if self.run_dir.exists():
            shutil.rmtree(self.run_dir, ignore_errors=True)
