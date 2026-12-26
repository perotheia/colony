"""colony-api runs as a user of its own, not as root (ground station security model, step 2)."""
from __future__ import annotations

import importlib
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def test_the_image_ends_as_a_user_that_is_not_root():
    lines = (REPO / "api" / "Dockerfile").read_text().splitlines()
    users = [ln.split()[1] for ln in lines if ln.startswith("USER ")]
    assert users == ["colony"], f"USER lines: {users}"
    assert any(re.search(r"useradd --uid \"\$COLONY_API_UID\"", ln) for ln in lines)
    cmd = next(i for i, ln in enumerate(lines) if ln.startswith("CMD "))
    assert cmd > next(i for i, ln in enumerate(lines) if ln.startswith("USER "))      # the service starts as that user


def test_nothing_of_the_service_names_roots_home():
    for f in (REPO / "api").rglob("*.py"):
        assert "/root" not in f.read_text(), f"{f.relative_to(REPO)} names root's home"


def test_the_ssh_key_is_the_running_users_own_or_the_one_named(monkeypatch, tmp_path):
    sys.path.insert(0, str(REPO / "api"))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("COLONY_SSH_KEY", raising=False)
    app = importlib.reload(importlib.import_module("colony_api.app"))
    assert app.SSH_KEY_FILE == str(tmp_path / ".ssh" / "id_rsa")
    monkeypatch.setenv("COLONY_SSH_KEY", "/run/keys/fleet")
    assert importlib.reload(app).SSH_KEY_FILE == "/run/keys/fleet"
