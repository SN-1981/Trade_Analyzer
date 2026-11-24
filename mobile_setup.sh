#!/usr/bin/env bash
# ==============================================================================
# UNIFIED MOBILE (TERMUX) & DESKTOP SETUP SCRIPT (V9 BUNDLE)
# ==============================================================================
set -e

echo "=== [1/4] Detecting Platform Runtime ==="
if [ -n "$ANDROID_ROOT" ]; then
    echo "Platform: Android (Termux Environment detected)"
    pkg update -y
    pkg install python git termux-api -y
else
    echo "Platform: Desktop (macOS / Linux / Windows WSL detected)"
fi

echo "=== [2/4] Verifying Python Environment ==="
python3 -m pip install --upgrade pip
pip3 install requests python-dotenv

# Optional broker libraries (will not fail if internet is offline)
pip3 install kiteconnect fastmcp || echo "Note: kiteconnect/fastmcp install skipped (offline or optional)."

echo "=== [3/4] Testing Core Engine & MCP Server ==="
python3 kite_mcp_server.py --test
python3 -c "import trading_automation_engine as tae; print('Trading Automation Engine Loaded Successfully!')"

echo "=== [4/4] Launching Local Dashboard Server (localhost:8080) ==="
echo "You can now run: python3 -m http.server 8080 &"
echo "Then open your mobile browser at: http://localhost:8080/webapp_dashboard.html"
echo "=== SETUP COMPLETE ==="
