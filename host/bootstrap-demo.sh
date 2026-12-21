#!/usr/bin/env bash
# Mail Sentinel: one-time demo-PC bootstrap (run TONIGHT, 2026-12-20). Idempotent: re-run until all ✓.
# Ubuntu 24.04 + RTX 4060 + DVD burner. Run as the operator (not root); it uses sudo per step.
#
# Steps: preflight -> NVIDIA driver (may ask to reboot) -> containerd+nerdctl (nerdctl-full) -> Kata 3.x
#        -> NVIDIA Container Toolkit (CDI) -> Ollama container -> models -> burner tools + Obsidian
#        -> $DATA skeleton -> dev deps (scripts/setup-dev.sh)
#
# Options: -y (no prompts)   --check (report only)
# Env:     NERDCTL_VERSION=2.x.y  KATA_VERSION=3.x.y  (default: latest GitHub release)
#          MODELS="qwen2.5:7b-instruct-q4_K_M aya-expanse:8b qwen3:8b"   PULL_DICTALM=1 (optional extra)
set -uo pipefail

YES=0; CHECK=0
for a in "$@"; do case "$a" in -y) YES=1 ;; --check) CHECK=1 ;; -h|--help) sed -n '2,12p' "$0"; exit 0 ;; esac; done
[[ $EUID -eq 0 ]] && { echo "Run as the operator user, not root (it calls sudo itself)."; exit 2; }

MODELS=${MODELS:-"aya-expanse:8b qwen2.5:7b-instruct-q4_K_M qwen3:8b"}   # aya-expanse = default (best Hebrew in the 2026-12-20 smoke test)
DICTALM="hf.co/dicta-il/dictalm2.0-instruct-GGUF:Q4_K_M"
DATA=/var/lib/mail-sentinel
REPO=$(cd "$(dirname "$0")/.." && pwd)
TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT
declare -a ROWS=()
ok()   { ROWS+=("✓ $1"); echo "✓ $1"; }
bad()  { ROWS+=("✗ $1  -> $2"); echo "✗ $1  -> $2"; }
warn() { ROWS+=("! $1  -> $2"); echo "! $1  -> $2"; }   # informational, does not block READY
ask()  { [[ $CHECK == 1 ]] && return 1; [[ $YES == 1 ]] && return 0; read -r -p "$1 [y/N] " r; [[ $r == y || $r == Y ]]; }
have() { command -v "$1" >/dev/null 2>&1; }
summary() { echo; echo "== bootstrap summary =="; printf '%s\n' "${ROWS[@]}"; }
gh_asset() {  # repo, regex -> download URL of the matching asset of the latest (or pinned) release
  local repo=$1 re=$2 tag=${3:-latest} api
  [[ $tag == latest ]] && api="https://api.github.com/repos/$repo/releases/latest" || api="https://api.github.com/repos/$repo/releases/tags/$tag"
  curl -fsSL "$api" | python3 -c 'import json,re,sys; d=json.load(sys.stdin); r=re.compile(sys.argv[1]); print(next(a["browser_download_url"] for a in d["assets"] if r.search(a["name"])))' "$re"
}

echo "== 1. preflight =="
. /etc/os-release; [[ ${VERSION_ID:-} == 24.04 ]] && ok "Ubuntu 24.04" || bad "Ubuntu 24.04" "found ${PRETTY_NAME:-?}; the PRD targets 24.04"
[[ -e /dev/kvm ]] && ok "/dev/kvm" || bad "/dev/kvm" "enable VT-x/AMD-V (SVM) in BIOS, then re-run"
free_gb=$(df -BG --output=avail /var/lib | tail -1 | tr -dc 0-9)
[[ $free_gb -ge 40 ]] && ok "disk free ${free_gb} GB" || bad "disk free ${free_gb} GB" "need >= 40 GB on /var/lib"
lspci 2>/dev/null | grep -qi nvidia && ok "NVIDIA GPU present" || bad "NVIDIA GPU present" "lspci shows no NVIDIA device"

echo "== 2. NVIDIA driver =="
if have nvidia-smi && nvidia-smi >/dev/null 2>&1; then ok "nvidia-smi ($(nvidia-smi --query-gpu=name,driver_version --format=csv,noheader | head -1))"
elif ask "Install the recommended NVIDIA driver (ubuntu-drivers install)?"; then
  sudo apt-get update && sudo apt-get install -y ubuntu-drivers-common && sudo ubuntu-drivers install
  bad "nvidia-smi" "driver installed: REBOOT now, then run this script again"; summary; exit 3
else bad "nvidia-smi" "sudo ubuntu-drivers install && reboot"; fi

echo "== 3. containerd + nerdctl (nerdctl-full) =="
if have nerdctl && have containerd && systemctl is-active --quiet containerd; then ok "nerdctl $(nerdctl --version | awk '{print $3}'), containerd running"
elif ask "Install nerdctl-full ${NERDCTL_VERSION:-latest} to /usr/local?"; then
  tag=latest; [[ -n ${NERDCTL_VERSION:-} ]] && tag="v$NERDCTL_VERSION"
  url=$(gh_asset containerd/nerdctl '^nerdctl-full-.*-linux-amd64\.tar\.gz$' "$tag") && echo "  $url" &&
  curl -fL "$url" -o "$TMP/nerdctl-full.tgz" && sudo tar -C /usr/local -xzf "$TMP/nerdctl-full.tgz" &&
  sudo systemctl daemon-reload && sudo systemctl enable --now containerd buildkit &&
  ok "nerdctl-full installed ($(basename "$url"))" || bad "nerdctl-full" "download/extract failed; set NERDCTL_VERSION"
else bad "nerdctl + containerd" "re-run without --check"; fi

echo "== 4. Kata Containers 3.x =="
host_kernel=$(uname -r)
kata_latest3() {  # newest non-prerelease 3.x tag (Kata 4.x has a different layout; the PRD/skill target 3.x)
  curl -fsSL "https://api.github.com/repos/kata-containers/kata-containers/releases?per_page=100" | python3 -c '
import json,re,sys
tags=[r["tag_name"] for r in json.load(sys.stdin) if not r["prerelease"] and re.fullmatch(r"3\.\d+\.\d+", r["tag_name"])]
print(max(tags, key=lambda t: tuple(map(int, t.split(".")))))'
}
kata_ok() { [[ -x /usr/local/bin/kata-runtime ]] && sudo /usr/local/bin/kata-runtime check >/dev/null 2>&1; }
if kata_ok; then ok "kata-runtime check ($(/usr/local/bin/kata-runtime --version 2>/dev/null | head -1))"
else
  want=${KATA_VERSION:-$(kata_latest3)}
  if [[ -z $want ]]; then bad "Kata" "could not find a 3.x release; set KATA_VERSION=3.x.y"
  elif ask "Install Kata static $want to /opt/kata (replaces any earlier /opt/kata, e.g. the 4.x from a previous run)?"; then
    sudo apt-get install -y zstd xz-utils >/dev/null
    url=$(gh_asset kata-containers/kata-containers '^kata-static-.*-amd64\.tar\.(xz|zst)$' "$want") && echo "  $url" &&
    curl -fL "$url" -o "$TMP/$(basename "$url")" &&
    sudo rm -rf /opt/kata /usr/local/bin/kata-runtime /usr/local/bin/containerd-shim-kata-v2 &&
    sudo tar -C / -xf "$TMP/$(basename "$url")"
    for b in containerd-shim-kata-v2 kata-runtime; do
      [[ -x /opt/kata/bin/$b ]] && sudo ln -sf "/opt/kata/bin/$b" "/usr/local/bin/$b" || echo "  missing /opt/kata/bin/$b in this release"
    done
    sudo systemctl restart containerd
    if kata_ok; then ok "kata-runtime check (Kata $want)"
    else bad "kata-runtime check" "output below; paste it to the coordinator / kata-ops agent"
      sudo /usr/local/bin/kata-runtime check 2>&1 | tail -15 | sed 's/^/    /'
    fi
  else bad "Kata" "re-run without --check"; fi
fi
if have nerdctl && [[ -x /usr/local/bin/containerd-shim-kata-v2 ]]; then
  vm_kernel=$(timeout 120 sudo nerdctl run --rm --runtime io.containerd.kata.v2 docker.io/library/alpine:3 uname -r 2>"$TMP/kata-boot.err")
  if [[ -n $vm_kernel && $vm_kernel != "$host_kernel" ]]; then ok "Kata test VM boots (guest kernel $vm_kernel)"
  else bad "Kata test VM boots" "guest kernel '${vm_kernel:-none}' vs host '$host_kernel'; error below"
    tail -10 "$TMP/kata-boot.err" | sed 's/^/    /'
  fi
fi

echo "== 5. NVIDIA Container Toolkit (CDI) =="
if have nvidia-ctk && [[ -s /etc/cdi/nvidia.yaml ]]; then ok "nvidia-container-toolkit + CDI spec"
elif ask "Install nvidia-container-toolkit and generate the CDI spec?"; then
  curl -fsSL https://nvidia.github.io/libnvidia-container/gpgkey | sudo gpg --batch --yes --dearmor -o /usr/share/keyrings/nvidia-container-toolkit-keyring.gpg &&
  curl -fsSL https://nvidia.github.io/libnvidia-container/stable/deb/nvidia-container-toolkit.list |
    sed 's#deb https://#deb [signed-by=/usr/share/keyrings/nvidia-container-toolkit-keyring.gpg] https://#g' |
    sudo tee /etc/apt/sources.list.d/nvidia-container-toolkit.list >/dev/null &&
  sudo apt-get update && sudo apt-get install -y nvidia-container-toolkit &&
  sudo mkdir -p /etc/cdi && sudo nvidia-ctk cdi generate --output=/etc/cdi/nvidia.yaml &&
  ok "nvidia-container-toolkit + CDI spec" || bad "nvidia-container-toolkit" "see NVIDIA install guide"
else bad "nvidia-container-toolkit" "re-run without --check"; fi

echo "== 6. Ollama container (default network tonight; track A moves it to mailnet tomorrow) =="
ollama() { sudo nerdctl exec ollama ollama "$@"; }
if sudo nerdctl ps --format '{{.Names}}' 2>/dev/null | grep -qx ollama; then ok "ollama container running"
elif ask "Start the Ollama container with the GPU?"; then
  sudo nerdctl rm -f ollama >/dev/null 2>&1
  sudo nerdctl run -d --name ollama --restart always --gpus all -v ollama:/root/.ollama docker.io/ollama/ollama >/dev/null \
    || sudo nerdctl run -d --name ollama --restart always --device nvidia.com/gpu=all -v ollama:/root/.ollama docker.io/ollama/ollama >/dev/null
  for _ in $(seq 30); do ollama list >/dev/null 2>&1 && break; sleep 2; done
  ollama list >/dev/null 2>&1 && ok "ollama container running" || bad "ollama container" "sudo nerdctl logs ollama"
else bad "ollama container" "re-run without --check"; fi

echo "== 7. models =="
want="$MODELS"; [[ ${PULL_DICTALM:-0} == 1 ]] && want="$want $DICTALM"
for m in $want; do
  if ollama list 2>/dev/null | awk 'NR>1{print $1}' | grep -qx "$m"; then ok "model $m"
  elif [[ $CHECK == 0 ]] && ollama pull "$m"; then ok "model $m (pulled)"
  else bad "model $m" "sudo nerdctl exec ollama ollama pull $m (check the tag on ollama.com)"; fi
done
he_share() {  # share of Hebrew among all letters; 0 if any CJK appears (language drift)
  python3 -c '
import sys,unicodedata
t=sys.stdin.read()
if any("\u3000"<=c<="\u9fff" or "\uac00"<=c<="\ud7af" for c in t): print(0); sys.exit()
L=[c for c in t if c.isalpha()]; print(int(100*sum("\u05d0"<=c<="\u05ea" for c in L)/max(1,len(L))))'
}
for m in $MODELS; do
  ollama list 2>/dev/null | awk 'NR>1{print $1}' | grep -qx "$m" || continue
  think=(); [[ $m == qwen3* ]] && think=(--think=false)
  out=$(timeout 180 sudo nerdctl exec ollama ollama run "${think[@]}" "$m" "Translate to Hebrew. Answer with the Hebrew translation only, no other language: Good morning, be careful today." 2>/dev/null | tr '\n' ' ' | head -c 160)
  share=$(printf '%s' "$out" | he_share)
  [[ $share -ge 70 ]] && ok "smoke $m (${share}% Hebrew): $out" \
    || warn "smoke $m" "only ${share}% Hebrew / language drift (got: ${out:0:80}); note it for the eval"
done
ollama ps 2>/dev/null | sed 's/^/  /'   # PROCESSOR column should say GPU

echo "== 8. burner tools + Obsidian =="
pk="xorriso growisofs dvd+rw-tools"
miss=$(for p in $pk; do dpkg -s "$p" >/dev/null 2>&1 || echo "$p"; done)
if [[ -z $miss ]]; then ok "xorriso + growisofs"
elif ask "apt install $miss?"; then sudo apt-get install -y $miss && ok "xorriso + growisofs" || bad "burner tools" "apt failed"
else bad "burner tools" "sudo apt-get install -y $miss"; fi
[[ -e /dev/sr0 ]] && ok "/dev/sr0 burner" || bad "/dev/sr0 burner" "connect the burner; check dmesg"
if id -nG | tr ' ' '\n' | grep -qx cdrom; then ok "$USER in cdrom group"
elif ask "Add $USER to the cdrom group (BRN-9)?"; then sudo usermod -aG cdrom "$USER" && bad "$USER in cdrom group" "added: log out and back in"
else bad "cdrom group" "sudo usermod -aG cdrom $USER"; fi
if dpkg -s obsidian >/dev/null 2>&1; then ok "Obsidian"
elif ask "Install Obsidian (official .deb from GitHub)?"; then
  url=$(gh_asset obsidianmd/obsidian-releases '^obsidian_.*_amd64\.deb$') && curl -fL "$url" -o "$TMP/obsidian.deb" &&
  sudo apt-get install -y "$TMP/obsidian.deb" && ok "Obsidian installed" || bad "Obsidian" "download from obsidian.md"
else bad "Obsidian" "re-run without --check"; fi

echo "== 9. \$DATA skeleton (track A's host/setup-host.sh completes it tomorrow) =="
if id mailsentinel >/dev/null 2>&1 && [[ -d $DATA/secrets ]]; then ok "user mailsentinel + $DATA/secrets"
elif ask "Create service user mailsentinel and $DATA/{config,secrets,state,runs,app,vault}?"; then
  id mailsentinel >/dev/null 2>&1 || sudo useradd --system --home-dir "$DATA" --shell /usr/sbin/nologin mailsentinel
  sudo install -d -o mailsentinel -g mailsentinel -m 0755 "$DATA" "$DATA/state" "$DATA/runs"
  sudo install -d -o mailsentinel -g mailsentinel -m 0700 "$DATA/secrets"
  # Same modes as host/setup-host.sh (CONTRACT §2): the service group may read config/, but write nothing.
  sudo install -d -o "$USER" -g mailsentinel -m 2750 "$DATA/config"
  sudo install -d -o "$USER" -g mailsentinel -m 0750 "$DATA/app"
  # The vault is app-only (CONTRACT §8) and must not be group-writable, or vault crash recovery is skipped.
  sudo install -d -o "$USER" -g mailsentinel -m 0750 "$DATA/vault"
  sudo usermod -aG mailsentinel "$USER"
  ok "user mailsentinel + $DATA (log out/in for group)"
else bad "\$DATA skeleton" "re-run without --check"; fi
# An earlier version of this script created the vault 0775; tighten it.
if [[ -d $DATA/vault ]] && [[ $(stat -c %a "$DATA/vault") != 750 ]]; then
  if [[ $CHECK == 1 ]]; then bad "\$DATA/vault mode" "re-run without --check (want 0750)"
  else chmod 0750 "$DATA/vault" 2>/dev/null || sudo chmod 0750 "$DATA/vault"; ok "\$DATA/vault set to 0750"; fi
fi
# Name only, never contents: never print or copy the secret here.
sudo test -s "$DATA/secrets/client_secret.json" && ok "client_secret.json in place" \
  || bad "client_secret.json" "see docs/TONIGHT.md step 2: sudo install -o mailsentinel -m 0600 <download> $DATA/secrets/client_secret.json"

echo "== 10. dev deps (Rust, Node, Tauri libs) =="
flags=(--demo); [[ $YES == 1 ]] && flags+=(-y); [[ $CHECK == 1 ]] && flags+=(--check)
if [[ -x $REPO/scripts/setup-dev.sh ]]; then
  "$REPO/scripts/setup-dev.sh" "${flags[@]}" | sed -n '/== setup-dev summary ==/,$p' | sed 's/^/  /'
else bad "dev deps" "run this script from a git clone of the repo (host/bootstrap-demo.sh), not a lone copy"; fi

summary
if printf '%s\n' "${ROWS[@]}" | grep -q '^✗'; then echo "NOT READY: fix the ✗ lines and re-run"; exit 1; fi
echo "DEMO PC READY"
