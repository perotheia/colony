"""Regression (live UI test 2026-11-19): two tasks in install-runtime-s3.yml registered `_dpkg`; on a debian rig
the SKIPPED second task ran last and overwrote the result with changed=false, so a runtime upgrade never
restarted the supervisor (0.3.1 installed, 0.3.0 processes kept running). A register name is unique per file."""
import re
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "ansible"


def test_register_names_unique_per_file():
    bad = []
    for f in sorted(ROOT.rglob("*.yml")):
        names = re.findall(r"^\s*register:\s*([A-Za-z_][A-Za-z0-9_]*)\s*$", f.read_text(), re.M)
        bad += [f"{f.relative_to(ROOT)}: {n} x{c}" for n, c in Counter(names).items() if c > 1]
    assert not bad, "a register name used twice in one file (a skipped task overwrites it):\n  " + "\n  ".join(bad)


def test_every_notify_has_its_handler_and_no_task_calls_tdb():
    """`tdb reload` was colony's only answer to a changed tree, and no board has had tdb since the test tools left the
    runtime: the play said ok, the board ran the old tree. A changed configuration restarts the supervisor."""
    import yaml
    heard, said = set(), set()
    for f in sorted(ROOT.rglob("*.yml")):
        text = f.read_text()
        assert "bin/tdb" not in text or f.name == "cleanup.yml", f.name      # its app scope: open
        said |= set(re.findall(r'^\s*notify:\s*"?([^"\n]+)"?\s*$', text, re.M))
        for play in yaml.safe_load(text) or []:
            for h in (play.get("handlers") or []) if isinstance(play, dict) else []:
                heard |= {h.get("name"), h.get("listen")}
    assert said <= heard, f"nobody hears: {said - heard}"
    unit = (ROOT / "tasks" / "install-supervisor-unit.yml").read_text()
    assert unit.count("_config_after is changed") == 2, "systemd rigs and the others"
