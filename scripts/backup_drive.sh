#!/usr/bin/env bash
# Whole-project backup to Google Drive: fresh DB dumps (tools/migrate_export.sh), one zip of nhat/ next to it,
# upload to gdrive:nhat-backup/, then check the uploaded size. Venv and node_modules are left out (reinstall
# from be/requirements.txt and fe/package-lock.json; a venv only works at its original path).
# Usage: scripts/backup_drive.sh        (run as a systemd unit: it takes a while)
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
zip="$(dirname "$root")/nhat_$(date +%Y%m%d_%H%M).zip"
"$root/tools/migrate_export.sh"
cd "$(dirname "$root")"
zip -q -1 -r "$zip" "$(basename "$root")" -x 'nhat/be/.venv/*' 'nhat/fe/node_modules/*' '*/__pycache__/*' '*.pyc'
echo "zip: $zip $(du -h "$zip" | cut -f1)"
rclone copy "$zip" gdrive:nhat-backup/ --transfers 1 --drive-chunk-size 128M --stats 1m --stats-one-line
local_size=$(stat -c %s "$zip")
remote_size=$(rclone size --json "gdrive:nhat-backup/$(basename "$zip")" | python3 -c "import json,sys; print(json.load(sys.stdin)['bytes'])")
[ "$local_size" = "$remote_size" ] && echo "uploaded OK: $(basename "$zip") $local_size bytes" || { echo "size mismatch: local $local_size remote $remote_size" >&2; exit 1; }
