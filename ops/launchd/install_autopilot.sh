#!/usr/bin/env bash
# Install (or reinstall) the nightly autopilot as a macOS LaunchAgent.
#   ops/launchd/install_autopilot.sh [HOUR] [MINUTE]   (local time, default 18:30)
# Uninstall:
#   launchctl bootout gui/$(id -u)/com.quantagent.autopilot; rm ~/Library/LaunchAgents/com.quantagent.autopilot.plist
# DATABASE_URL must be set when you run this; it is written into the agent's
# environment (the plist in ~/Library/LaunchAgents, readable only by you).
set -euo pipefail
: "${DATABASE_URL:?Set DATABASE_URL (e.g. postgresql+asyncpg://user:pass@localhost:5434/quant_agent)}"
HOUR="${1:-18}"
MINUTE="${2:-30}"
HERE="$(cd "$(dirname "$0")" && pwd)"
BACKEND="$(cd "$HERE/../../backend" && pwd)"
DEST="$HOME/Library/LaunchAgents/com.quantagent.autopilot.plist"
mkdir -p "$BACKEND/exports/autopilot" "$HOME/Library/LaunchAgents"
sed -e "s#__BACKEND__#$BACKEND#g" -e "s#__DATABASE_URL__#$DATABASE_URL#g" -e "s#__HOUR__#$HOUR#g" -e "s#__MINUTE__#$MINUTE#g" \
  "$HERE/com.quantagent.autopilot.plist.template" > "$DEST"
chmod 600 "$DEST"
launchctl bootout "gui/$(id -u)/com.quantagent.autopilot" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$DEST"
echo "Installed: autopilot runs weekdays at $(printf '%02d:%02d' "$HOUR" "$MINUTE") local time."
echo "Digests: $BACKEND/exports/autopilot/"
WAKE_MIN=$(( (10#$HOUR * 60 + 10#$MINUTE + 1440 - 5) % 1440 ))
echo "To wake the Mac 5 minutes before each run (needs admin; keep it on power if the lid stays closed):"
printf '  sudo pmset repeat wakeorpoweron MTWRF %02d:%02d:00\n' $(( WAKE_MIN / 60 )) $(( WAKE_MIN % 60 ))
