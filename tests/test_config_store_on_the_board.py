"""The configuration store listens on the board only (security model, rule N5).

etcd has no login here: whoever reaches port 2379 writes the firewall's rules and the place keys are read from.
A provisioning with colony's defaults must therefore never open it to another machine, also when a value is
missing. A rig whose store another board must reach sets `etcd_listen_host` in its own registry, by name.
"""
import re
from pathlib import Path

import jinja2
import yaml

ROOT = Path(__file__).resolve().parents[1]
ANSIBLE = ROOT / "ansible"
LOOPBACK = ("127.0.0.1", "localhost", "::1")


def _etcd_default_file(**variables) -> dict:
    """/etc/default/etcd as tasks/etcd.yml writes it for the given variables."""
    tasks = yaml.safe_load((ANSIBLE / "tasks" / "etcd.yml").read_text())
    content = next(t["ansible.builtin.copy"]["content"] for t in tasks
                   if t.get("ansible.builtin.copy", {}).get("dest") == "/etc/default/etcd")
    env = jinja2.Environment(undefined=jinja2.StrictUndefined)
    text = env.from_string(content).render(ansible_architecture="x86_64", ansible_host="192.0.2.10", **variables)
    return dict(line.split("=", 1) for line in text.splitlines() if "=" in line and not line.lstrip().startswith("#"))


def test_a_missing_value_never_opens_the_store():
    assert _etcd_default_file()["ETCD_LISTEN_CLIENT_URLS"] == "http://127.0.0.1:2379"


def test_the_named_exception_still_works():
    got = _etcd_default_file(etcd_listen_host="192.0.2.10", etcd_advertise_host="central")
    assert got["ETCD_LISTEN_CLIENT_URLS"] == "http://192.0.2.10:2379"
    assert got["ETCD_ADVERTISE_CLIENT_URLS"] == "http://central:2379"


def test_provision_threads_the_board_only_default():
    """provision.yml hands etcd_listen_host to the play's host: its own default is the board."""
    text = (ANSIBLE / "provision.yml").read_text()
    m = re.search(r"etcd_listen_host:\s*\"\{\{\s*etcd_listen_host\s*\|\s*default\('([^']*)'\)\s*\}\}\"", text)
    assert m, "provision.yml no longer threads etcd_listen_host"
    assert m.group(1) in LOOPBACK


def test_the_inventory_names_the_board():
    line = next(x for x in (ANSIBLE / "inventory" / "hosts").read_text().splitlines()
                if x.strip().startswith("etcd_listen_host"))
    assert line.split("=", 1)[1].strip() in LOOPBACK


def test_no_play_names_every_interface():
    """Nothing under ansible/ binds or defaults to every interface."""
    bad = [f"{f.relative_to(ROOT)}:{n}: {line.strip()}"
           for f in sorted(ANSIBLE.rglob("*")) if f.is_file()
           for n, line in enumerate(f.read_text(errors="replace").splitlines(), 1)
           if re.search(r"0\.0\.0\.0|\[::\]", line)]
    assert not bad, "\n".join(bad)
