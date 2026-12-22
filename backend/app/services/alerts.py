"""Tell the user when a nightly run did not produce results.

A failed night used to leave only a traceback in launchd.err.log, so several
nights could fail before anyone noticed. Each failure now leaves a short note
in the digest folder and, on macOS, a notification.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from app.logging_config import get_logger

logger = get_logger(__name__)


def database_unreachable(exc: BaseException) -> bool:
    """True when the error (or one it was raised from) is a refused or failed connect."""
    seen: set[int] = set()
    cur: BaseException | None = exc
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        if isinstance(cur, ConnectionRefusedError) or "Connect call failed" in str(cur):
            return True
        cur = cur.__cause__ or cur.__context__
    return False


def describe_failure(exc: BaseException) -> str:
    if database_unreachable(exc):
        return (
            "Database unreachable: nothing answered on the database port. "
            "Is Docker running with the quant-agent-db-local container started?"
        )
    return f"{type(exc).__name__}: {exc}"[:500]


def _applescript_string(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def notify(title: str, message: str) -> bool:
    """Show a macOS notification. Never raises; False when none was shown."""
    if sys.platform != "darwin" or not shutil.which("osascript"):
        return False
    script = (
        f"display notification {_applescript_string(message[:200])} "
        f"with title {_applescript_string(title[:80])}"
    )
    try:
        subprocess.run(["osascript", "-e", script], check=True, capture_output=True, timeout=10)
        return True
    except Exception:  # noqa: BLE001 — an alert must never fail the night
        logger.warning("autopilot_notify_failed", exc_info=True)
        return False


def write_failure_note(export_dir: str | Path, reason: str, detail: str = "") -> Path:
    """Write ``exports/autopilot/YYYY-MM-DD-FAILED-HHMM.md`` and return its path."""
    now = datetime.now().astimezone()
    out_dir = Path(export_dir) / "autopilot"
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{now:%Y-%m-%d}-FAILED-{now:%H%M}.md"
    lines = [
        f"# Autopilot FAILED — {now:%Y-%m-%d %H:%M %Z}",
        "",
        reason,
    ]
    if detail:
        lines += ["", detail]
    lines += ["", "Details: exports/autopilot/launchd.err.log and launchd.out.log."]
    path.write_text("\n".join(lines) + "\n")
    return path


def alert_failure(export_dir: str | Path, reason: str, detail: str = "", *, notify_user: bool = True) -> Path:
    """Record a failed night: a note in the digest folder plus a notification."""
    path = write_failure_note(export_dir, reason, detail)
    logger.error("autopilot_failed", reason=reason, note=str(path))
    if notify_user:
        notify("Quant agent: nightly run failed", reason)
    return path
