#!/usr/bin/env bash
set -euo pipefail

# Installs a desktop entry & instructions to bind Meta+Space in KDE Plasma 6 Global Shortcuts.
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
APP_DIR="$HOME/.local/share/applications"
mkdir -p "$APP_DIR"

cat > "$APP_DIR/woolly-notch-toggle.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Toggle Woolly Notch
Comment=Trigger Woolly Local AI Voice/Notch Assistant
Exec=/usr/bin/python3 $REPO_ROOT/segment2-notch-agent/woolly_ctl.py toggle
Icon=$REPO_ROOT/assets/logo.svg
NoDisplay=true
X-KDE-GlobalAccel-CommandShortcut=true
EOF

echo "Desktop shortcut entry written to: $APP_DIR/woolly-notch-toggle.desktop"
echo "To bind Meta+Space in KDE Plasma 6:"
echo "  1. Open System Settings -> Keyboard -> Shortcuts"
echo "  2. Click '+ Add New' -> 'Command or Script...'"
echo "  3. Command: /usr/bin/python3 $REPO_ROOT/segment2-notch-agent/woolly_ctl.py toggle"
echo "  4. Assign shortcut: Meta+Space"
