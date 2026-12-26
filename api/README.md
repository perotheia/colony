# colony-api

A thin REST service over the colony deploy adapter, **shaped like the Mender
Management API** so the Ground Station drives **base** (runtime+services)
deployments the same way it drives **app** (user-software) deployments through
Mender. One operator surface, two authorities — see
[ground-station `docs/design/gs-ux-design.md` §6](https://github.com/perotheia/ground-station/blob/main/docs/design/gs-ux-design.md)
(the design record).

## Endpoints (Mender-shaped)

| Method | Path | ≈ Mender | Action |
|---|---|---|---|
| `GET` | `/health` | — | `{status, service, version}`; the only route that needs no key |
| `GET` | `/rigs` | `GET /devices` | the rigs of a registry directory (`deploy/registry/*.yml` under `$THEIA_WORKSPACE`, or `$COLONY_REGISTRY`); empty when there is none |
| `GET` | `/rigs/{name}` | — | one rig's public knobs |
| `GET` | `/deployments` | `GET /deployments` | the run journal |
| `POST` | `/deployments` | `POST /deployments` | `{rig, kind, host?, extra?, secrets?, schedule?, name?}` → enqueue a play; `409 {detail, id, status}` while the rig has one pending/in progress |
| `DELETE` | `/deployments` | — | `?rig=&finished_only=` → prune journal entries (default: the finished ones); `{pruned, rig}` |
| `GET` | `/deployments/{id}` | same | status + statistics + `progress`/`log_tail` (live while the play runs) + `vpn_ip`, `pki`, `rig_class`, `skipped_by_design` |
| `GET` | `/deployments/{id}/log` | — | the Ansible output (tail) |
| `POST` | `/deployments/{id}/abort` | abort | abort a pending/scheduled run |
| `POST` | `/normalize-key` | — | `{key}` (an openssh line or any PEM public key) → `{pem}`, the PEM SubjectPublicKeyInfo Mender wants |
| `POST` | `/set-identity` | — | `{host, controller_id}` → over SSH, write the rig's Mender identity script (`device_id=<controller_id>`) and restart `mender-auth` |
| `GET` | `/pubkey` | — | the public half of the mounted fleet SSH key |
| `GET` | `/probe` | — | `?host=&user=` → over SSH: `{host, hostname, mac, sudo, controller_id}` (`controller_id` is a newly minted UUID) |

Fields of `POST /deployments`: `host` is the device's address, `IP[:PORT]`; with it
the rig needs no registry entry (without it, a rig that is not in the registry is a
`404`). `extra` holds extra Ansible variables (`role`, `runtime_version`,
`machine_instance`, the cleanup scope `clean_app` / `clean_runtime` / `clean_mender`,
…); `role` is passed on as `--role`. `secrets` holds secret Ansible variables (e.g.
`vpn_authkey`): they reach the play as a mode-600 vars file and are never journaled,
logged or returned. `schedule` is a unix timestamp (omit to run now); `name` labels
the run. An unknown field, or a `rig` / `host` / `extra` / `secrets` value outside
the accepted character set, is a `422`.

`kind` ∈ `provision | orchestrate | cleanup`. **Status vocabulary is aligned to
Mender** — `pending | scheduled | inprogress | finished` + a
`statistics.status` `{success, failure, pending, …}` dict parsed from the Ansible
PLAY RECAP — so gs-api's `RolloutBar`/`StatusBadge` render colony rows unchanged.

Live progress: the play runs under Popen and every output line is folded into the record:
`progress {tasks_done, current_task, failed_task, failed_msg, tasks: [{name, result: ok|changed|skipped|failed}]}`
and `log_tail` (last 4 KB, secrets scrubbed). Tests: `python3 -m pytest tests/` (a fake `bin/colony` via
`$COLONY_BIN` prints a recorded play).

## How it runs the play

`POST /deployments` enqueues a record; a single worker thread shells
`python3 /colony/bin/colony <kind> <rig> [--host <host>] [--role <role>] [-e '<extra as one JSON object>']`
(the same CLI a human runs) with `$THEIA_WORKSPACE` pointing at the mounted workspace. Scheduled runs wait for their
timestamp. The PLAY RECAP for the rig host → a 1-hot Mender statistics dict
(`failed/unreachable>0 → failure:1`, else `success:1`). History spills to a JSONL
journal so a restart keeps it.

## Container mounts (compose)

The image is `python:3.12-slim` + `ansible-core` + `openssh-client`. It runs the
plays **inside the container**, so it mounts:

- `/colony` — the colony repo (playbooks + `bin/colony`), read-only.
- `/workspace` — the workspace (`deploy/config/*` overrides; a registry or a local `dist/manifest/*`, if any), `$THEIA_WORKSPACE`, read-only.
- `/home/colony/.ssh/id_rsa`: the dedicated fleet key authorized on the rigs (agentless SSH push), read-only.
  The service runs as the user `colony` (10503, build argument `COLONY_API_UID`), not as root: the key file on
  the host belongs to that number with mode 0400, and so does the journal's volume.
- `colony-journal:/var/lib/colony` — deployment history.

Wired in `ground-station/docker-compose.yml` as `colony-api` on the `mender`
network. Override the host paths with `COLONY_DIR`, `THEIA_WS_DIR`, `SSH_KEY` in
`.env`. `COLONY_API_KEY` is required: colony-api refuses to start without it, and
every route except `GET /health` answers `401` unless the `X-Colony-Key` header
carries it. `THEIA_S3_ENDPOINT` must be set too (the plays' inventory needs it).

## Local dev

```sh
python3 -m venv .venv && .venv/bin/pip install -e .
COLONY_API_KEY=<key> THEIA_WORKSPACE=../../theia COLONY_ANSIBLE=../ansible \
  .venv/bin/uvicorn colony_api.app:app --port 8081
curl -H "X-Colony-Key: <key>" localhost:8081/rigs
```
