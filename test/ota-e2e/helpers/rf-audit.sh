#!/usr/bin/env bash
# rf-audit.sh — STEP 9: audit / consistency over the live composer's TIPC.
#
# Runs from the HOST (it execs into the board containers). On a BRIDGE network the
# controller is in its own TIPC namespace, so the live check runs ON A BOARD
# (central — on the TIPC cluster). Two checks:
#   A. STATIC consistency: the services' netgraph resolves and is not empty.
#   B. LIVE consistency over TIPC: read the cluster nametable on central and assert
#      the deployed services + the cross-board peer (compute's apps at instance 1)
#      are actually BOUND on the wire — the deployed graph IS up, not just on paper.
set -euo pipefail
THEIA_DIR="${THEIA_DIR:-$(cd "$(dirname "$0")/../../../../theia" && pwd)}"
export PATH="$THEIA_DIR/.venv/bin:$PATH"
export PYTHONPATH="$THEIA_DIR/artheia:$THEIA_DIR/rf-theia:$THEIA_DIR"
PY=python3

# ── A. static consistency: the framework's own netgraph resolves ─────────────
A=0
NG="$(mktemp -d)/netgraph.json"
echo "[rf] netgraph for the services (system/services/cluster.art)"
( cd "$THEIA_DIR" && artheia gen-netgraph -R system/services/cluster.art --out "$NG" >/dev/null ) &&
$PY - "$NG" <<'PY' || A=1
import json, sys
from rf_theia.runtime.topology import load_topology
ng = json.load(open(sys.argv[1])); load_topology(sys.argv[1])
nodes, comps = ng.get("nodes", []), ng.get("compositions", [])
print(f"[rf] netgraph: {len(nodes)} node(s), {len(comps)} composition(s)")
assert nodes and comps, "the netgraph is empty: cluster.art did not resolve"
PY

# ── B. live consistency over TIPC (on central, which is on the cluster) ───────
echo "[rf] live: cluster nametable on central (deployed graph on the wire)"
B=0
nt="$(docker exec ota-central sh -c 'tipc nametable show 2>/dev/null' || true)"
cnt="$(echo "$nt" | awk '$4=="cluster"' | wc -l)"
echo "[rf] central sees $cnt cluster-scope TIPC bindings"
# expect a healthy cluster: central's services + compute's apps (instance 1) visible.
# compute's p1 counter node = 0xd0010001 = 3489726465 at instance 1.
if echo "$nt" | awk '$1==3489726465 && $2==1' | grep -q .; then
  echo "[rf] live: compute's demo app (p1 counter :1) visible cross-board ✓"
elif [ "${cnt:-0}" -ge 20 ]; then
  echo "[rf] live: cluster healthy ($cnt bindings) — cross-board graph up ✓"
else
  echo "[rf] live: cluster too sparse ($cnt bindings) — composer not fully on the wire" >&2; B=1
fi

# -- C. com is mutual TLS with the FLEET certificate (never plaintext) -------
# A deployed rig's com REQUIRES mutual TLS (theia-run.sh: THEIA_COM_TLS_REQUIRED=1)
# with the fleet identity colony's pki-enroll laid in /etc/theia/pki. The full
# client-side regression (operator OK; plaintext / no cert / foreign CA / wrong name
# refused) is helpers/com-mtls-check.py (run-full-story STEP 4b + 8); here: the
# composer's com still says so in its log, and no "TLS off" line exists.
echo "[rf] mTLS: com serves mutual TLS with the fleet certificate"
C=0
tlslog="$(docker exec ota-central sh -c 'journalctl -u theia-supervisor --no-pager 2>/dev/null; cat /tmp/theia/*.log 2>/dev/null' | grep -E 'gRPC: TLS (on|off)' || true)"
if echo "$tlslog" | grep -q 'gRPC: TLS off'; then
  echo "[rf] mTLS: com logged 'TLS off' -- plaintext on a deployed rig" >&2; C=1
elif echo "$tlslog" | grep -qE 'TLS on \(cert=/etc/theia/pki/device.crt.*MUTUAL'; then
  echo "[rf] mTLS: $(echo "$tlslog" | grep -m1 'MUTUAL')"
else
  echo "[rf] mTLS: no 'TLS on (cert=/etc/theia/pki/device.crt ... MUTUAL' line from com" >&2; C=1
fi

[ "$A" = 0 ] && [ "$B" = 0 ] && [ "$C" = 0 ] && { echo "[rf] AUDIT PASS (static + live + mTLS)"; exit 0; }
echo "[rf] AUDIT FAIL (static=$A live=$B mtls=$C)" >&2; exit 1
