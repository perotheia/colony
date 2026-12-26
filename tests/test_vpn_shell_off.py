"""The VPN's own shell feature stays off (security model, rule H7): there is no remote hand but the ones the
model names. No play joins a board with `tailscale up --ssh` (or switches it on later with `tailscale set`),
and the fleet's VPN policy has no "ssh" section that would grant a VPN shell to anybody."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
POLICY = ROOT / "docs" / "tailscale-fleet-policy.hujson"


def _strip_comments(hujson: str) -> str:
    return "\n".join(re.sub(r"//.*$", "", line) for line in hujson.splitlines())


def test_no_play_switches_the_vpn_shell_on():
    bad = []
    for f in sorted(p for d in ("ansible", "bin", "api", "tools") for p in (ROOT / d).rglob("*") if p.is_file()):
        text = f.read_text(errors="replace")
        if "tailscale" not in text:
            continue
        for n, line in enumerate(text.splitlines(), 1):
            if re.search(r"--ssh(?!=false)\b", line) or re.search(r"\bRunSSH\b", line):
                bad.append(f"{f.relative_to(ROOT)}:{n}: {line.strip()}")
    assert not bad, "the VPN's shell feature is switched on:\n" + "\n".join(bad)


def test_the_play_that_joins_a_board_is_seen_by_this_check():
    """The check above reads the file that runs `tailscale up`: if the join moves, this fails first."""
    text = (ROOT / "ansible" / "tasks" / "install-tailscale.yml").read_text()
    assert re.search(r"tailscale up\b", text) and "--ssh" not in text


def test_the_vpn_policy_grants_no_shell():
    policy = _strip_comments(POLICY.read_text())
    assert not re.search(r'"ssh"\s*:', policy), 'the VPN policy has an "ssh" section'
    assert not re.search(r'"sshTests"\s*:', policy)
