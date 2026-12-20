#!/usr/bin/env bash
# Mail Sentinel: dev-PC setup for build day (docs/ROADMAP.md, 09:30).
# Installs only what is missing: claude CLI, gh, Rust, Node 22, Python tools, Tauri build deps.
# Usage: scripts/setup-dev.sh [--check] [-y] [--demo]
#   --check  only report, install nothing
#   -y       don't ask before each install step
#   --demo   also check the demo-PC items (Kata, GPU, burner, cdrom group, Obsidian); installs for
#            those are done by host/bootstrap-demo.sh
set -uo pipefail

CHECK=0; YES=0; DEMO=0
for a in "$@"; do
  case "$a" in
    --check) CHECK=1 ;; -y) YES=1 ;; --demo) DEMO=1 ;;
    -h|--help) sed -n '2,9p' "$0"; exit 0 ;;
    *) echo "unknown option: $a" >&2; exit 2 ;;
  esac
done

declare -a ROWS=()
ok()   { ROWS+=("✓ $1"); }
bad()  { ROWS+=("✗ $1  -> $2"); }
ask()  { [[ $YES == 1 ]] && return 0; read -r -p "$1 [y/N] " r; [[ $r == y || $r == Y ]]; }
have() { command -v "$1" >/dev/null 2>&1; }
install_step() {  # name, check-cmd, install-cmd, hint
  local name=$1 check=$2 inst=$3 hint=$4
  if eval "$check" >/dev/null 2>&1; then ok "$name"; return; fi
  if [[ $CHECK == 0 ]] && ask "Install $name?"; then
    if eval "$inst" && eval "$check" >/dev/null 2>&1; then ok "$name (installed)"; return; fi
  fi
  bad "$name" "$hint"
}

# shellcheck disable=SC1091
. /etc/os-release 2>/dev/null && echo "OS: ${PRETTY_NAME:-unknown}"

APT_PKGS="git curl wget file build-essential pkg-config libssl-dev libxdo-dev \
libwebkit2gtk-4.1-dev libayatana-appindicator3-dev librsvg2-dev libasound2-dev \
python3 python3-venv python3-pip pipx sqlite3 gh"
apt_missing() { for p in $APT_PKGS; do dpkg -s "$p" >/dev/null 2>&1 || echo "$p"; done; }
install_step "apt packages (Tauri deps, ALSA for sound, Python, gh)" \
  '[[ -z "$(apt_missing)" ]]' \
  'sudo apt-get update && sudo apt-get install -y $(apt_missing)' \
  "sudo apt-get install -y \$(missing packages)"

install_step "claude CLI" 'have claude' \
  'curl -fsSL https://claude.ai/install.sh | bash && export PATH="$HOME/.local/bin:$PATH"' \
  "curl -fsSL https://claude.ai/install.sh | bash"

install_step "Rust (rustup, stable)" '[[ -x $HOME/.cargo/bin/cargo ]] || have cargo' \
  'curl --proto =https --tlsv1.2 -sSf https://sh.rustup.rs | sh -s -- -y --default-toolchain stable && . "$HOME/.cargo/env"' \
  "https://rustup.rs"

node_ok() { have node && [[ $(node -p 'process.versions.node.split(".")[0]') -ge 20 ]]; }
install_step "Node.js >= 20 (installs 22)" node_ok \
  'curl -fsSL https://deb.nodesource.com/setup_22.x | sudo -E bash - && sudo apt-get install -y nodejs' \
  "NodeSource setup_22.x"

install_step "ruff" 'have ruff || [[ -x $HOME/.local/bin/ruff ]]' \
  'pipx install ruff && pipx ensurepath' "pipx install ruff"

if have gh && gh auth status >/dev/null 2>&1; then ok "gh logged in"
else bad "gh logged in" "run: gh auth login  (needed to open PRs)"; fi

if git -C "$(dirname "$0")/.." rev-parse >/dev/null 2>&1; then
  if [[ $CHECK == 0 ]]; then git -C "$(dirname "$0")/.." pull --ff-only >/dev/null 2>&1 && ok "repo up to date" || bad "repo up to date" "git pull failed (local changes?)"
  else ok "repo present"; fi
else bad "repo" "git clone https://github.com/hackaton3003/hackaton2026.git"; fi

if [[ $DEMO == 1 ]]; then
  [[ -e /dev/kvm ]] && ok "/dev/kvm" || bad "/dev/kvm" "enable VT-x/AMD-V in BIOS"
  have kata-runtime && kata-runtime check >/dev/null 2>&1 && ok "kata-runtime check" || bad "kata-runtime check" "run host/bootstrap-demo.sh"
  have nvidia-smi && nvidia-smi >/dev/null 2>&1 && ok "nvidia-smi" || bad "nvidia-smi" "run host/bootstrap-demo.sh (driver + reboot)"
  [[ -e /dev/sr0 ]] && ok "/dev/sr0 burner" || bad "/dev/sr0 burner" "connect the DVD burner"
  id -nG | tr ' ' '\n' | grep -qx cdrom && ok "user in cdrom group" || bad "user in cdrom group" "sudo usermod -aG cdrom $USER, then log out/in"
  have obsidian || dpkg -s obsidian >/dev/null 2>&1 && ok "Obsidian" || bad "Obsidian" "run host/bootstrap-demo.sh"
fi

echo; echo "== setup-dev summary =="; printf '%s\n' "${ROWS[@]}"
if printf '%s\n' "${ROWS[@]}" | grep -q '^✗'; then echo "NOT READY"; exit 1; else echo "READY"; fi
