---
name: kata-nerdctl
description: Run, configure and debug Kata Containers VMs with containerd and nerdctl, including the ephemeral every-10-minutes mail-fetch VM, its mounts under /var/lib/mail-sentinel, its egress allowlist and its systemd timer. Use when working on anything under host/, starting or debugging a Kata VM, or when a container "won't start with kata". Spec: docs/PRD.md sections 2, 3 (IN-3) and 9.
---

# Kata VMs with nerdctl

Each run of the mail fetcher is one short-lived Kata VM: boot, fetch, analyze, write results, exit, destroyed.

## Check the host first
```
kata-runtime check            # CPU virtualization, KVM, kernel modules
kata-runtime kata-env         # versions and config paths
ls -l /dev/kvm                # must exist
nerdctl run --rm --runtime io.containerd.kata.v2 alpine uname -r
```
The last command must print a **different** kernel version than `uname -r` on the host; if it's the same, you are not in a VM.

## The run contract (PRD section 9)
`$DATA` is **`/var/lib/mail-sentinel`**, owned by a dedicated service user (for example `mailsentinel`) that runs the timer. The operator's account can read it and write `app/` and `config/`. The target is Ubuntu 24.04, and runs get 2 GB RAM, 2 CPUs and a 9-minute timeout (IN-3).

The VM gets exactly these mounts and nothing else:

| Host path | In VM | Mode | Contents |
|---|---|---|---|
| `$DATA/config/` | `/config` | ro | `keywords.json`, `settings.json` (written by the app) |
| `$DATA/secrets/gmail-token.json` | `/secrets/gmail-token.json` | ro | OAuth token (host file mode 0600) |
| `$DATA/state/` | `/state` | ro | last `historyId`, known message ids |
| `$DATA/runs/<run-id>/` | `/out` | rw | everything this run produces |

The VM never writes outside `/out`. The host promotes `/out/state.json` to `$DATA/state/` after a successful run (see `host/run-once.sh`). The desktop app ingests `runs/<run-id>/` once `DONE` exists. Don't let the VM and the app open the same SQLite file at the same time across virtio-fs: the VM writes its own per-run database and closes it before writing `DONE`.

## Run once (sketch of host/run-once.sh)
```bash
set -euo pipefail
run_id="$(date -u +%Y%m%dT%H%M%SZ)"; out="$DATA/runs/$run_id"; mkdir -p "$out"
nerdctl run --rm --name "mailvm-$run_id" \
  --runtime io.containerd.kata.v2 \
  --network mailnet \
  --memory 2g --cpus 2 \
  --read-only --tmpfs /tmp:size=512m \
  -v "$DATA/config:/config:ro" \
  -v "$DATA/secrets/gmail-token.json:/secrets/gmail-token.json:ro" \
  -v "$DATA/state:/state:ro" \
  -v "$out:/out:rw" \
  -e OLLAMA_URL=http://ollama:11434 \
  mailvm:latest
test -f "$out/DONE" && cp "$out/state.json" "$DATA/state/state.json"
```
Add `timeout 540` in front of `nerdctl` so a hung run can't overlap the next one. Use `flock` on a lock file for the same reason.

## Network: egress allowlist
- Create a dedicated bridge: `nerdctl network create mailnet --subnet 10.89.0.0/24`.
- On the host, use nftables on that bridge to allow only DNS, `oauth2.googleapis.com`, `gmail.googleapis.com` (443) and the Ollama container's IP on 11434, and to drop everything else. Google IPs change, so resolve and refresh the set before each run, or route through a small allowlisting HTTPS proxy.
- Test it from inside the VM: `curl https://example.com` must fail, and the Gmail API must work.

## Scheduling: systemd
`host/systemd/mailvm.service` (Type=oneshot, ExecStart=`host/run-once.sh`) and `mailvm.timer`:
```
[Timer]
OnBootSec=2min
OnUnitActiveSec=10min
Persistent=true
```
Install with `systemctl enable --now mailvm.timer`. Check with `systemctl list-timers mailvm.timer` and `journalctl -u mailvm.service`.

## Debugging
- `nerdctl ps -a`, `nerdctl logs <name>` (drop `--rm` while debugging).
- Enable `enable_debug = true` in the Kata `configuration.toml` (path from `kata-runtime kata-env`), then `journalctl -t kata`.
- If it boots slowly, check the guest memory size and image size; keep the image slim (`python:3.12-slim`).
- If a mount is empty in the VM, check the shared-fs setting (`virtio-fs`) in the Kata config.
- For the GPU, don't pass it into the Kata VM. Ollama runs in a normal runc container with `--gpus all` (see [[local-llm-agent]]).
