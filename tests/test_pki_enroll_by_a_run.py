"""A board's certificate is given for a station's signed run (ground station, step 2, work item G4a): the play
carries the run, sends no key, and asks only at provision. Read from the plays."""
from __future__ import annotations

from pathlib import Path

import yaml

ANSIBLE = Path(__file__).resolve().parents[1] / "ansible"


def _tasks(name: str) -> list[dict]:
    return yaml.safe_load((ANSIBLE / "tasks" / name).read_text())


def test_the_enrolment_carries_the_stations_run_and_no_key():
    text = (ANSIBLE / "tasks" / "pki-enroll.yml").read_text()
    assert "X-GS-Key" not in text and "GS_API_KEY" not in text and "/api/pki/sign" not in text
    tasks = _tasks("pki-enroll.yml")
    ask = next(t for t in tasks if "ansible.builtin.uri" in t)
    uri = ask["ansible.builtin.uri"]
    assert uri["url"].endswith("/api/pki/board-certificate") and uri["method"] == "POST"
    assert uri["body"] == {"device_id": "{{ _pki_id }}", "csr_pem": "{{ _pki_csr.stdout }}", "run": "{{ provision_run }}"}
    assert "headers" not in uri and ask.get("no_log") is True                 # the run is a secret of the play
    # without a run the play stops before anything is asked, and before a key is made on the board
    names = [t.get("name", "") for t in tasks]
    first_check = next(i for i, t in enumerate(tasks) if "ansible.builtin.assert" in t)
    assert "provision_run" in tasks[first_check]["ansible.builtin.assert"]["that"]
    assert first_check < next(i for i, n in enumerate(names) if "generate the device key" in n)


def test_only_a_provision_asks_and_no_orchestrate_renews():
    orch = (ANSIBLE / "orchestrate.yml").read_text()
    prov = (ANSIBLE / "provision.yml").read_text()
    assert "pki-enroll.yml" not in orch
    assert prov.count("include_tasks: tasks/pki-enroll.yml") == 1
