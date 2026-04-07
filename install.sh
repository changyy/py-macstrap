#!/bin/bash
# macstrap installer
# Usage: curl -fsSL https://raw.githubusercontent.com/changyy/py-macstrap/main/install.sh | bash
set -e

MACSTRAP_HOME="$HOME/.macstrap"
VENV_DIR="$MACSTRAP_HOME/venv"
BIN_DIR="$VENV_DIR/bin"
PATH_LINE='export PATH="$HOME/.macstrap/venv/bin:$PATH"'

echo ""
echo "  macstrap installer"
echo "  ==================="
echo ""

# ── Check python3 ────────────────────────────────────────────────────────
if ! command -v python3 &>/dev/null; then
    echo "  ✗  python3 not found."
    echo ""
    echo "     On a fresh Mac, install Xcode from the App Store first,"
    echo "     then run:"
    echo "       sudo xcodebuild -license accept"
    echo ""
    exit 1
fi

PY_VERSION=$(python3 -c 'import sys; print(f"{sys.version_info[0]}.{sys.version_info[1]}")')
echo "  Found Python $PY_VERSION"

# ── Create venv ──────────────────────────────────────────────────────────
if [ -d "$VENV_DIR" ]; then
    echo "  Existing venv found at $VENV_DIR"
else
    echo "  Creating venv at $VENV_DIR ..."
    mkdir -p "$MACSTRAP_HOME"
    python3 -m venv "$VENV_DIR"
fi

# ── Upgrade pip ──────────────────────────────────────────────────────────
echo "  Upgrading pip ..."
"$BIN_DIR/pip" install --upgrade pip --quiet

# ── Install macstrap ─────────────────────────────────────────────────────
echo "  Installing macstrap ..."
"$BIN_DIR/pip" install macstrap --quiet

# ── Add to PATH ──────────────────────────────────────────────────────────
SHELL_RC="$HOME/.zshenv"
if [ -f "$SHELL_RC" ] && grep -qF '.macstrap/venv/bin' "$SHELL_RC"; then
    echo "  PATH already configured in $SHELL_RC"
else
    echo "" >> "$SHELL_RC"
    echo "$PATH_LINE" >> "$SHELL_RC"
    echo "  Added to PATH in $SHELL_RC"
fi

# ── Verify ───────────────────────────────────────────────────────────────
export PATH="$BIN_DIR:$PATH"
VERSION=$("$BIN_DIR/macstrap" --version 2>/dev/null || echo "unknown")

echo ""
echo "  ✓  $VERSION"
echo ""
echo "  Next steps:"
echo "    1. Open a new terminal (or run: source ~/.zshenv)"
echo "    2. macstrap local upgrade-python    # get Python 3.10+ for remote features"
echo "    3. macstrap local enable-ssh        # enable SSH on this Mac"
echo "    4. macstrap local setup-server-mode # configure always-on server settings"
echo ""
