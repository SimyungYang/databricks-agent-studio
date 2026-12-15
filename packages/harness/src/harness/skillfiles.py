"""Read skill files through the Files API: UC Skills location first, Volume mirror second."""

from __future__ import annotations


def read_skill_file(w, *, catalog: str, schema: str, name: str, rel: str = "SKILL.md",
                    mirror_root: str | None = None) -> str:
    paths = [f"/Skills/{catalog}/{schema}/{name}/{rel}"]
    if mirror_root:
        paths.append(f"{mirror_root}/{name}/{rel}")
    last: Exception | None = None
    for p in paths:
        try:
            return w.files.download(p).contents.read().decode("utf-8")
        except Exception as e:  # noqa: BLE001 — not found / no permission / feature off → next location
            last = e
    raise LookupError(f"skill file not found: {name}/{rel} ({type(last).__name__})")
