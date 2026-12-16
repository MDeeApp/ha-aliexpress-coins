#!/bin/sh
# Installs the AliExpress Coins worker on this macOS or Linux computer and starts it.
# Run from this folder as the user that should own the worker:  ./install.sh
# It asks for sudo once: for the boot service and for a sudoers rule that lets the
# worker run shutdown (and cancel it) without a password. Running it again updates both.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
user=$(id -un)
label=aliexpress-coins-worker

if [ ! -f "$here/config.json" ]; then
    cp "$here/config.example.json" "$here/config.json"
    echo "Created config.json: fill in mqtt and setup_code, then run ./install.sh again."
    exit 1
fi

command -v git >/dev/null || { echo "git not found: the worker needs it to keep itself up to date. Install git and run ./install.sh again."; exit 1; }

python=$(command -v python3)
venv="$here/.venv"
"$python" -m venv "$venv"
"$venv/bin/pip" install --upgrade -r "$here/requirements.txt"
"$venv/bin/python" -m playwright install chromium
if [ "$(uname)" = Linux ]; then
    # Chromium's system libraries (apt/dnf); skip if this distribution has no installer for them.
    sudo "$venv/bin/python" -m playwright install-deps chromium || true
fi

echo; echo "Testing MQTT and the add-on..."
"$venv/bin/python" "$here/worker.py" check

shutdown_bin=$(command -v shutdown || echo /sbin/shutdown)
rule="$user ALL=(root) NOPASSWD: $shutdown_bin -h *, $shutdown_bin -c"
[ "$(uname)" = Darwin ] && rule="$rule, /usr/bin/killall shutdown"
tmp=$(mktemp)
echo "$rule" > "$tmp"
sudo visudo -cf "$tmp" >/dev/null
sudo install -m 0440 -o root "$tmp" "/etc/sudoers.d/$label"
rm -f "$tmp"

if [ "$(uname)" = Darwin ]; then
    # A LaunchDaemon starts at boot, before anyone logs in, and runs as this user.
    plist="/Library/LaunchDaemons/$label.plist"
    sudo tee "$plist" >/dev/null <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$label</string>
  <key>UserName</key><string>$user</string>
  <key>ProgramArguments</key><array><string>$venv/bin/python</string><string>$here/worker.py</string></array>
  <key>WorkingDirectory</key><string>$here</string>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
</dict></plist>
PLIST
    sudo launchctl bootout system "$plist" 2>/dev/null || true
    sudo launchctl bootstrap system "$plist"
    log="$HOME/Library/Application Support/aliexpress_coins/worker.log"
else
    unit="/etc/systemd/system/$label.service"
    sudo tee "$unit" >/dev/null <<UNIT
[Unit]
Description=AliExpress Coins worker
Wants=network-online.target
After=network-online.target

[Service]
User=$user
WorkingDirectory=$here
ExecStart=$venv/bin/python $here/worker.py
Restart=always
RestartSec=30

[Install]
WantedBy=multi-user.target
UNIT
    sudo systemctl daemon-reload
    sudo systemctl enable --now "$label"
    sudo systemctl restart "$label"
    log="${XDG_DATA_HOME:-$HOME/.local/share}/aliexpress_coins/worker.log"
fi
echo; echo "Worker installed and started. Log: $log"
