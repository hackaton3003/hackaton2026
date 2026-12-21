#!/usr/bin/env bash
# Runs a command without the GTK/GIO variables that the VS Code snap leaks into its terminal
# (they make WebKitGTK crash on start). Usage: scripts/desnap.sh npm run tauri dev
for v in GSETTINGS_SCHEMA_DIR GTK_EXE_PREFIX GTK_PATH GTK_IM_MODULE_FILE GIO_MODULE_DIR LOCPATH GDK_BACKEND XDG_DATA_DIRS XDG_CONFIG_DIRS; do
  orig="${v}_VSCODE_SNAP_ORIG"
  if [[ -n "${!orig+x}" ]]; then
    if [[ -n "${!orig}" ]]; then export "$v=${!orig}"; else unset "$v"; fi
    unset "$orig"
  fi
done
exec "$@"
