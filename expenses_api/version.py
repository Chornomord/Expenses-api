"""Версія застосунку: статична (файл VERSION) і git-версія (хеш коміту).

Git-версія визначається автоматично під час старту:
1. змінна оточення GIT_COMMIT (якщо задана під час деплою);
2. команда `git rev-parse` у каталозі репозиторію;
3. інакше "unknown".
"""
import os
import subprocess

from .config import ROOT


def app_version() -> str:
    try:
        return (ROOT / "VERSION").read_text(encoding="utf-8").strip()
    except OSError:
        return "0.0.0"


def git_info() -> dict:
    env = os.environ.get("GIT_COMMIT")
    if env:
        return {"commit": env, "short": env[:7], "source": "env"}
    try:
        full = subprocess.run(
            ["git", "-C", str(ROOT), "rev-parse", "HEAD"],
            capture_output=True, text=True, timeout=3, check=True,
        ).stdout.strip()
        date = subprocess.run(
            ["git", "-C", str(ROOT), "log", "-1", "--format=%cI"],
            capture_output=True, text=True, timeout=3, check=True,
        ).stdout.strip()
        return {"commit": full, "short": full[:7], "date": date, "source": "git"}
    except (OSError, subprocess.SubprocessError):
        return {"commit": "unknown", "short": "unknown", "source": "none"}


VERSION = app_version()
GIT = git_info()
