#!/bin/bash
# ReadAlong installer for macOS. Run with (replace OWNER with your GitHub username):
#   curl -fsSL https://raw.githubusercontent.com/OWNER/readalong/main/mac/install.sh | RA_REPO=OWNER/readalong RA_ID=... RA_SECRET=... bash
# RA_ID / RA_SECRET are your own Google "Desktop app" OAuth client. They are never stored in the repo.
# Rerunning it updates the converter and keeps your settings and Google sign-in.
set -euo pipefail
REPO="${RA_REPO:-omeedia/readalong}"
RAW="https://raw.githubusercontent.com/$REPO/main"
BASE="$RAW/mac"
ACCESS="$(curl -fsSL "$RAW/config.js" | sed -n "s/.*driveAccess: *'\([a-z-]*\)'.*/\1/p" | head -1)"
ACCESS="${ACCESS:-full}"
DIR="$HOME/ReadAlong"
PLIST="$HOME/Library/LaunchAgents/com.readalong.worker.plist"

echo "==> Setting up ReadAlong in $DIR"
mkdir -p "$DIR" "$HOME/Library/LaunchAgents"

if ! command -v uv >/dev/null 2>&1 && [ ! -x "$HOME/.local/bin/uv" ]; then
  echo "==> Installing uv (Python tool runner)"
  curl -LsSf https://astral.sh/uv/install.sh | sh
fi
UV="$(command -v uv || echo "$HOME/.local/bin/uv")"

echo "==> Downloading converter"
curl -fsSL "$BASE/readalong.py" -o "$DIR/readalong.py"
curl -fsSL "$BASE/worker.py" -o "$DIR/worker.py"
if [ ! -f "$DIR/config.json" ]; then
  if [ -z "${RA_ID:-}" ] || [ -z "${RA_SECRET:-}" ]; then
    echo "Missing RA_ID / RA_SECRET. Use the full install command you were given."; exit 1
  fi
  umask 077
  printf '{"client_id": "%s", "client_secret": "%s", "voice": "af_heart", "speed": 1.0, "drive_access": "%s"}\n' "$RA_ID" "$RA_SECRET" "$ACCESS" > "$DIR/config.json"
  umask 022
fi

echo "==> Signing in to Google Drive (a browser window will open - click Allow)"
"$UV" run --quiet "$DIR/worker.py" --auth --warm

echo "==> Installing background service (checks the Inbox every 5 minutes)"
cat > "$PLIST" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>com.readalong.worker</string>
  <key>ProgramArguments</key><array>
    <string>$UV</string><string>run</string><string>--quiet</string><string>$DIR/worker.py</string>
  </array>
  <key>StartInterval</key><integer>300</integer>
  <key>RunAtLoad</key><true/>
  <key>ProcessType</key><string>Standard</string>
  <key>StandardOutPath</key><string>$DIR/worker.log</string>
  <key>StandardErrorPath</key><string>$DIR/worker.log</string>
  <key>EnvironmentVariables</key><dict><key>PATH</key><string>$HOME/.local/bin:/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin</string></dict>
</dict></plist>
PL
# Stop the old service and wait until launchd has fully unloaded it, otherwise bootstrap fails with error 5
launchctl bootout "gui/$(id -u)/com.readalong.worker" 2>/dev/null || true
for i in $(seq 1 30); do launchctl print "gui/$(id -u)/com.readalong.worker" >/dev/null 2>&1 || break; sleep 1; done
launchctl bootstrap "gui/$(id -u)" "$PLIST" 2>/dev/null || { sleep 3; launchctl bootstrap "gui/$(id -u)" "$PLIST"; }

echo
echo "Done. Drop EPUBs into Google Drive > My Drive > ReadAlong > Inbox."
echo "Finished books appear in ReadAlong > Library and in the ReadAlong app."
echo "Log: $DIR/worker.log"
