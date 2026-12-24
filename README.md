# colony — Theia device fleet & deployment

[![OTA e2e](https://github.com/perotheia/colony/actions/workflows/ota-e2e.yml/badge.svg)](https://github.com/perotheia/colony/actions/workflows/ota-e2e.yml)

The **deployment adapter** for a Theia fleet: agentless (Ansible SSH-push)
provisioning + orchestration of rigs from a per-rig bundle the `theia` build emits.

Split out of `theia` by design: deployment tooling is a **swappable adapter**, not
part of the on-device product. `theia`'s responsibility ends at producing the
bundle at a known place; **colony picks it up and drives the rig.** A different
shop can swap colony for Puppet/Salt/Flux behind the SAME bundle contract — the
core never changes.

## The contract (theia emits → colony consumes)

colony reads the **S3 runtime plane** that `theia release <target> --s3 <url>`
pushes (bucket `theia-runtime`), and is told which host to drive: on the command line
(`--host IP[:PORT] --role master|zonal`), or by a rig's name, for which `bin/colony` reads
`deploy/registry/<rig>.yml` under `$THEIA_WORKSPACE` (or `$COLONY_REGISTRY`) and passes its
fields on. The playbooks read no registry themselves: every play stops without `ansible_host`.

```
<s3 endpoint>/theia-runtime/<runtime_version>/     one runtime version (<version>-<abi>)
  ├── manifest.tar.gz              the deploy manifest in one tarball:
  │     <role>/machine.json          OS packages of the role
  │     <role>/executor.json         supervisor tree
  │     <role>/config/<fc>.json      per-FC config (the gen-params default — NO override baked in)
  │     theia-run.sh, ota/           the launcher, the Mender update modules + state-scripts
  ├── index.json                   the runtime + services .debs of this version, each with its sha256
  └── *.deb                        theia-runtime, theia-services
deploy/config/<role>/              machine-shared config overrides, deep-merged at DEPLOY time
deploy/config/<rig>/               per-rig config overrides, deep-merged on top (rig wins)
```

The plays fetch `manifest.tar.gz` to the controller and the rig pulls the
`.deb`s that `index.json` lists, checked against its sha256. The two
`deploy/config/` layers are on the controller, under `$THEIA_WORKSPACE`.

The seam is this S3 plane — **not** a code dependency on theia. colony
never imports or builds theia.

## Verbs

```bash
colony provision   <rig> --host IP[:PORT] --role master|zonal [ansible-args]   # OS packages + etcd + mender client
colony orchestrate <rig> --host IP[:PORT] --role master|zonal [ansible-args]   # runtime + services .debs + executor.json + config
colony cleanup     <rig> --host IP[:PORT] --role master|zonal [ansible-args]   # uninstall (inverse); -e wipe_etcd=true / clean_mender=true
```

`<rig>` is the deploy identity (it also keys `deploy/config/<rig>/`), `--host`
is where SSH goes, `--role` picks the manifest slice (`<role>/` in the tarball).
`THEIA_S3_ENDPOINT` must be set (the inventory has no default for it); the
version is passed as `-e runtime_version=<version>-<abi>`. `$THEIA_WORKSPACE`
roots the config overrides (defaults to CWD); `$COLONY_ANSIBLE` overrides the
playbook dir (defaults to `ansible/`). In a fleet the Ground Station runs these
verbs through `api/` (colony-api), with the device's address from Mender. The
on-device deploy artifacts colony installs (the Mender update modules + the
Mender→UCM state-scripts) come in the manifest tarball's `ota/` — colony places
them, it does not contain them.

## Layout

| Path | What |
| --- | --- |
| `bin/colony` | the CLI (relocated from theia.py's provision/orchestrate/cleanup verbs) |
| `api/` | colony-api: the three verbs as a REST service for the Ground Station ([api/README.md](api/README.md)) |
| `ansible/provision.yml` | phase 1 — OS pkgs + etcd + mender client (from machine.json) |
| `ansible/orchestrate.yml` | phase 2 — push the bundle (.deb + executor.json + per-FC config) |
| `ansible/cleanup.yml` | uninstall any prior Theia from a rig |
| `ansible/tasks/` | the shared includes (install-bundle, setcap, seed-config, config-override, etcd, mender, tailscale, supervisor-unit) |
| `docs/mender-opkg.md` | the Mender client on opkg (TI Arago) rigs: the cross-built tarball in the S3 plane, `tools/publish-mender-client.sh`, the board-free test `test/opkg-mender/run.sh` |
| `docs/fleet-vpn.md` | the fleet tailnet: tags (`tag:fleet-gs`, `tag:fleet-rig`), the policy file, the API token, rig enrollment (apt + static/Arago) |
| `ansible/templates/theia-supervisor.service.j2` | the systemd unit (ExecStart=theia-run, OTA-correct) |
| `ansible/inventory/hosts` | the fleet-wide constants (the S3 plane from `THEIA_S3_ENDPOINT`, the Mender server, the opkg Mender client pin); resolves manifest_dir/config_override_dir from `$THEIA_WORKSPACE` |
| `tests/` | unit tests of colony-api and of the plays (`python3 -m pytest tests/`) |

The fleet **operations & monitoring** side (Mender GW + operator UX + enrollment)
lives in the sibling **`ground-station`** repo.

## Testing

`test/ota-e2e/` is the **nightly OTA integration gate** — it reproduces the real
field workflow (build platform → S3 → provision the `master` and `zonal` roles from S3 → deliver user
apps over Mender OTA) in containers on a bridge network (the real rpi4↔jetson TIPC
model), green on a stock GitHub-hosted runner. Setup, the 9-step flow, the strategy
motivation, and the container-TIPC model are documented in
**[docs/ci/ota-e2e.md](docs/ci/ota-e2e.md)**.
