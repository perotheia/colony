#!/usr/bin/env python3
"""pki-signer.py — the e2e's THROWAWAY fleet signer (TEST ONLY).

Runs the ground station's REAL signer, the security vault's code (ground-station vault/gs_vault), from the
ground-station checkout, so the e2e certificates are made by the same code that makes a field rig's. Around
it, only what the e2e needs:

  - a vault in GS_VAULT_DIR (a temp dir inside the controller container: it dies with the container at
    teardown), with one fleet, and ONE STATION made as the fleet owner makes one at the host;
  - for each board named with --units, the station's signed run for that board, written to
    <--runs>/<unit>.json as {"provision_run": "..."} (0600). The e2e hands that file to `colony provision`
    as its secrets file (COLONY_SECRETS_FILE), as colony-api does with the run the ground station passes;
  - the ground station's route that the play asks, POST /api/pki/board-certificate, and GET /api/pki/ca.
    No key: the run proves itself, as in the field;
  - with --operator-dir, the test operator's client certificate, asked the way a person asks: a request
    signed with an SSH key that is listed for the fleet (both made here, for this run only).

  GS_VAULT_DIR=/tmp/e2e-vault python3 pki-signer.py --runs /tmp/e2e-runs --units central,compute \\
      --operator-dir /tmp/e2e-operator [--port 8099]
"""
from __future__ import annotations

import argparse
import base64
import importlib.util
import json
import os
import secrets
import subprocess
import sys
import tempfile
import time
from pathlib import Path

GS_DIR = Path(os.environ.get("GROUND_STATION_DIR", "/repo/ground-station"))


try:                                      # (at module level: FastAPI reads the body's model by its name here)
    from pydantic import BaseModel

    class BoardRequest(BaseModel):
        model_config = {"extra": "forbid"}
        device_id: str
        csr_pem: str
        run: str = ""
except ImportError:                       # the controller has it; a bare --help does not need it
    BoardRequest = None
FLEET = "e2e"
STATION = "e2e-station"


def _stationrun():
    # By path, not `import gs_api…`: the package pulls the whole gs-api app (update server client, S3, …).
    spec = importlib.util.spec_from_file_location("gs_stationrun", GS_DIR / "api" / "gs_api" / "stationrun.py")
    if spec is None or spec.loader is None:
        sys.exit("pki-signer: cannot load the ground station's stationrun.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _key_and_csr(name: str):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID
    key = ec.generate_private_key(ec.SECP256R1())
    csr = (x509.CertificateSigningRequestBuilder().subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)]))
           .sign(key, hashes.SHA256()).public_bytes(serialization.Encoding.PEM).decode())
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    return key, pem, csr


def _write_private(path: Path, data: str) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(data)


def _runs(signer, stationrun, units: list[str], out: Path) -> None:
    """The station signs one run for each board, good for an hour, as tools/station.py does."""
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    key, _, csr = _key_and_csr(STATION)
    cert = signer.host_cert(FLEET, STATION, "station", csr)["cert_pem"]
    out.mkdir(mode=0o700, parents=True, exist_ok=True)
    for unit in units:
        text = json.dumps({"purpose": "provision-run", "fleet": FLEET, "time": int(time.time()),
                           "nonce": secrets.token_urlsafe(18), "units": [unit], "worker": "e2e"}).encode()
        word = stationrun.pack(text, key.sign(text, ec.ECDSA(hashes.SHA256())), cert)
        _write_private(out / f"{unit}.json", json.dumps({"provision_run": word}))


def _operator(signer, out: Path, name: str = "e2e-operator") -> None:
    """The test operator's certificate, by a request signed with an SSH key listed for the fleet."""
    with tempfile.TemporaryDirectory() as d:
        sk = Path(d) / "id"
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "e2e", "-f", str(sk)], check=True)
        signer.person_add(FLEET, name, ["operator"], sk.with_suffix(".pub").read_text().strip())
        _, key_pem, csr = _key_and_csr(name)
        text = json.dumps({"purpose": "person-certificate", "fleet": FLEET, "time": int(time.time()),
                           "nonce": secrets.token_urlsafe(18), "name": name, "role": "operator", "csr_pem": csr})
        (Path(d) / "req").write_text(text)
        subprocess.run(["ssh-keygen", "-Y", "sign", "-q", "-f", str(sk), "-n", signer.ssh_namespace(signer.PERSON_PURPOSE),
                        str(Path(d) / "req")], check=True)
        got = signer.person_certificate(FLEET, text.encode(), (Path(d) / "req.sig").read_text())
    out.mkdir(mode=0o700, parents=True, exist_ok=True)
    _write_private(out / "operator.key", key_pem.decode())
    (out / "operator.crt").write_text(got["cert_pem"])
    (out / "ca.crt").write_text(got["ca_pem"])


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8099)
    ap.add_argument("--runs", type=Path, required=True, help="where the station's run for each board is written")
    ap.add_argument("--units", required=True, help="the boards of this run, comma-separated (the play's target names)")
    ap.add_argument("--operator-dir", type=Path, help="where the test operator's certificate is written")
    a = ap.parse_args()
    vault = os.environ.get("GS_VAULT_DIR", "")
    if not vault:
        sys.exit("pki-signer: set GS_VAULT_DIR (a throwaway directory for the test vault)")
    Path(vault).mkdir(mode=0o700, parents=True, exist_ok=True)
    os.environ.setdefault("GS_WEB_TLS_DIR", str(Path(vault).parent / "e2e-web-tls"))
    sys.path.insert(0, str(GS_DIR / "vault"))
    from gs_vault import signer, store
    from gs_vault.store import Refused
    stationrun = _stationrun()
    if FLEET not in store.fleets():
        signer.fleet_new(FLEET)
    _runs(signer, stationrun, [u for u in a.units.split(",") if u], a.runs)
    if a.operator_dir:
        _operator(signer, a.operator_dir)

    import uvicorn
    from fastapi import FastAPI, HTTPException

    app = FastAPI(title="e2e fleet signer (test only)")

    @app.get("/api/pki/ca")
    def ca() -> dict:
        from gs_vault import certs
        return {"fleet": FLEET, "ca_pem": certs.public_ca(FLEET).public_bytes(certs.PEM).decode()}

    @app.post("/api/pki/board-certificate")
    def board_certificate(req: BoardRequest) -> dict:
        f = stationrun.unpack(req.run)
        try:
            return signer.board_certificate(FLEET, f["text"].encode(), f["signature"], f["cert_pem"],
                                            req.device_id, req.csr_pem)
        except Refused as e:
            raise HTTPException(status_code=e.status, detail=e.reason) from None

    print(f"pki-signer: the vault's signer on http://{a.host}:{a.port} (vault in {vault}, fleet {FLEET}, "
          f"runs in {a.runs})", flush=True)
    uvicorn.run(app, host=a.host, port=a.port, log_level="warning")
    return 0


if __name__ == "__main__":
    sys.exit(main())
