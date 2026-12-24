"""bin/colony with a registry file hands the playbook what the playbook requires.

The three playbooks refuse to run without `ansible_host` and read `role` / `machine`
from the extra vars; no playbook reads a registry file. The CLI gave them only the
file's directory, so `colony provision <rig>` (and a deployment by a rig's name through
colony-api) ended at the first task.
"""
import importlib.machinery
import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def cli(monkeypatch, tmp_path):
    monkeypatch.setenv("COLONY_REGISTRY", str(tmp_path))
    loader = importlib.machinery.SourceFileLoader("colony_cli", str(ROOT / "bin" / "colony"))
    mod = importlib.util.module_from_spec(importlib.util.spec_from_loader("colony_cli", loader))
    loader.exec_module(mod)
    ran = []
    monkeypatch.setattr(mod, "_run", lambda cmd, cwd: ran.append(cmd) or 0)
    return mod, ran, tmp_path


def _vars(cmd):
    out = {}
    for i, a in enumerate(cmd):
        if a == "-e" and cmd[i + 1].startswith("{"):
            out.update(json.loads(cmd[i + 1]))
    return out


@pytest.mark.parametrize("verb", ["provision", "orchestrate", "cleanup"])
def test_a_rig_of_the_registry_gets_its_host_and_its_slice(cli, verb):
    mod, ran, reg = cli
    (reg / "board-a.yml").write_text(
        "ansible_host: 192.0.2.7\nansible_port: 2201\nmachine: central\nruntime_version: 0.3.0-x\n")
    assert mod.main([verb, "board-a"]) == 0
    ev = _vars(ran[0])
    assert ev["target"] == "board-a"
    assert (ev["ansible_host"], ev["ansible_port"]) == ("192.0.2.7", 2201)
    assert (ev["machine"], ev["runtime_version"]) == ("central", "0.3.0-x")


def test_a_later_var_of_the_caller_wins(cli):
    mod, ran, reg = cli
    (reg / "board-a.yml").write_text("ansible_host: 192.0.2.7\nruntime_version: old\n")
    assert mod.main(["provision", "board-a", "-e", '{"runtime_version":"new"}']) == 0
    assert _vars(ran[0])["runtime_version"] == "new"


@pytest.mark.parametrize("text, word", [("machine: central\n", "ansible_host"),
                                        ("- a\n- b\n", "mapping"),
                                        ("ansible_host: [unclosed\n", "read"),
                                        ("ansible_host: '-oProxyCommand=x'\n", "ansible_host")])
def test_an_entry_that_cannot_work_is_refused_before_ansible(cli, capsys, text, word):
    mod, ran, reg = cli
    (reg / "board-a.yml").write_text(text)
    assert mod.main(["provision", "board-a"]) == 1
    assert ran == [] and word in capsys.readouterr().err


def test_the_file_cannot_rename_the_target(cli):
    mod, ran, reg = cli
    (reg / "board-a.yml").write_text("ansible_host: 192.0.2.7\ntarget: other\n")
    assert mod.main(["cleanup", "board-a"]) == 0
    assert _vars(ran[0])["target"] == "board-a"
