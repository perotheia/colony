# OTA end-to-end test (isolated, CI-runnable)

Reproduces — hermetically in containers — the full Mender OTA campaign that was
proven live on rpi4 + jetson:

```
provision (colony ansible) → enroll (Mender server) → first install
  → update v2 → deliberate-fail rollback
```

asserting at every step. No physical boards, no host networking; everything runs
on an isolated Docker bridge so it is reproducible in CI.

The story CI runs today (`run-full-story.sh`), its topology and the CI setup are in
[docs/ci/ota-e2e.md](../../docs/ci/ota-e2e.md). The parts below marked **LEGACY**
describe the older `run-e2e.sh` / `build-artifacts.sh` drivers, which CI does not run.

## Topology

| Container | Role |
| --- | --- |
| `mender-server` | the OSS Mender server stack (brought up by `ground-station/mender/server/up.sh`, joined to the test network as `docker.mender.io`) |
| `ota-controller` | the controller — runs colony ansible, `enroll-rig.sh`, `fleet.py` |
| `ota-central` | a Theia rig (systemd) — role `master`: the singleton services (com/per/sm/phm/…); **nm runs `run_on_start:false`** so it can't reconfigure the shared host net iface |
| `ota-compute` | a Theia rig (systemd) — role `zonal`: `shwa` |
| `ota-s3` | the artifact S3 (SeaweedFS) |

**LEGACY (`build-artifacts.sh`):** built from the **demo workspace** (`demo/manifest/split/rig.py`), so the OTA payload
is the full demo release (services + demo apps), and `nm` lands on central — which
exercises the `run_on_start:false` boot-skip (a HW node that would otherwise tear
down the SSH/management interface).

**LEGACY (`run-e2e.sh`):** **host networking** (not a bridge): so host-side `tdb` / `rtdb` / the artheia probe
reach the stack's nodes over raw TIPC, and the two boards share one host TIPC
namespace (disambiguated by `machine_instance` 0/1). Ansible reaches the boards via
the `community.docker.docker` connection (docker exec) — on host net two sshd's
can't both bind :22. etcd is treated as external (the runner's etcd on :2379).

Boards run **systemd as PID 1** (the real flow installs systemd units), so they
need `--privileged` + the cgroup mount — the compose file sets this.

## Mandatory com mutual TLS (the fleet PKI)

A rig started through `theia-run.sh` REQUIRES mutual TLS for com (theia
`THEIA_COM_TLS_REQUIRED=1`): no fleet certificate, no com. The test never sets
`com_insecure`. Instead the controller runs a **throwaway vault**:
`helpers/pki-signer.py` runs ground-station's own signer (`vault/gs_vault`) on the
controller's loopback with one station, which signs a run for each board. `run-full-story.sh`
passes `-e gs_pki_url=…` to colony provision and the board's run as its secrets file
(`COLONY_SECRETS_FILE`), so every rig gets `/etc/theia/pki/{device.crt,device.key,ca.crt}`
through the NORMAL path (`ansible/tasks/pki-enroll.yml`: the key is generated on the rig,
the certificate is given for the station's run, no key buys one, and it has no end). The test
operator certificate comes from the same signer for a request signed with an SSH key listed
for the fleet, as a person asks for theirs.

Regression checks (named in the log; `helpers/com-mtls-check.py` + the driver):

| check | asserts |
| --- | --- |
| `pki_rig_identity` | both rigs: cert chains to the e2e CA and matches the on-rig key |
| `com_insecure_absent` | no `THEIA_COM_INSECURE` in the unit, no `config/com-insecure` marker |
| `mtls_operator_list_machines` | operator cert, rig verified by name → `ListMachines` OK |
| `mtls_by_address_fleet_name` | by IP, verifying `rig.fleet.theia` → OK |
| `plaintext_refused` | plaintext gRPC → refused |
| `tls_without_client_cert_refused` | TLS without a client cert → refused |
| `foreign_ca_client_cert_refused` | self-signed `fleet-gs` client cert → refused |
| `wrong_rig_name_refused` | the client expects another rig's name → handshake fails |
| `com_log_mutual_tls` | com logs `gRPC: TLS on (cert=/etc/theia/pki/device.crt … MUTUAL` |
| `unsigned_artifact_refused` | an unsigned .mender: deployment fails, `current` unchanged |

The com checks run after provision (STEP 4b) and again after the app OTA (STEP 8).

The artifact S3 is **SeaweedFS** (`chrislusf/seaweedfs:4.48`, the ground station's
`gs-s3` image + `server -s3` command; config `seaweedfs-s3.json`) — `minio/minio` was
withdrawn. Every image is pinned by digest.

The CI driver is `run-full-story.sh`. Since theia retired `demo/` (5d0b3eda,
2026-07-10) the app plane is composed from the run's own runtime+services build plus
each machine's manifest (`.apps/`); `run-e2e.sh` / `build-artifacts.sh` (host-net,
demo, registry) are legacy and not run by CI.

## Run locally

Requires Docker (+ compose v2), the `theia`/`ground-station` repos checked out as
siblings of `colony`, and a Python venv at `theia/.venv` (for `theia`/`artheia`).

```sh
cd colony/test/ota-e2e
THEIA_DIR=… GROUND_STATION_DIR=… MENDER_SERVER_DIR=… ./run-full-story.sh [--keep]   # the CI story
# host kernel 6.19 … 7.0.13: the Mender server's mongo:8.0 refuses to start
# (SERVER-121912) — export MONGO_VERSION=8.0.15 (read by mender-server's compose)

# LEGACY host-net driver (needs theia/demo, retired; not run by CI):
./run-e2e.sh
./run-e2e.sh --keep          # leave the stack up for debugging
./run-e2e.sh --no-build      # reuse dist/ from a prior build (skip the bazel stage)
```

Exits non-zero on the first failed assertion; container logs are dumped to
`./logs/` on failure.

## What it builds (`build-artifacts.sh`, LEGACY)

LEGACY: the legacy driver's build, from the retired `theia/demo`; not run by CI.
From source, x86_64, **gzip** payloads (portable — boards may lack zstd):

- `theia/dist/manifest/{central,compute}/` + per-machine `.deb` (the colony bundle)
- `dist/roles/{central,compute}-0.2.1.mender` — first install
- `dist/roles/{central,compute}-0.2.2.mender` — the update (stamped with a marker)
- `dist/roles/central-0.2.3-broken.mender` — a corrupt payload (the rollback test)

## CI

`.github/workflows/ota-e2e.yml` — `workflow_dispatch` + nightly (03:00 UTC). It is
the heavy job (bazel build + the trimmed Mender server — ~12 containers / ~1.4GB,
mongo being the floor; the unused gui/deviceconfig/deviceconnect/iot-manager and the
1.3GB qemu client are not pulled); not run per-PR. Logs are
uploaded as an artifact on failure.

## Why this exists

The provisioning + OTA path had real bugs that only a full e2e run surfaces
(application.json slicing, central TIPC bearer, mender_artifacts_dir recursion,
theia_run_src path, the 4.x-client gap, zstd portability, the rollback-target
ordering). This test guards all of them without needing the lab hardware.
