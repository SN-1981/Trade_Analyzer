with open("mobile_desktop_runner.py", "r", encoding="utf-8") as f:
    content = f.read()

# Fix 1: line ~2631 - "if not is_trading_day:" -> "if not trading_day:"
content = content.replace('if not is_trading_day:', 'if not trading_day:')

# Fix 2: line ~2659 - "if is_trading_day and now_ist.hour * 60 + now_ist.minute <= 16 * 60 + 30:"
old2 = 'if is_trading_day and now_ist.hour * 60 + now_ist.minute <= 16 * 60 + 30:'
new2 = 'if trading_day and now_ist.hour * 60 + now_ist.minute <= 16 * 60 + 30:'
content = content.replace(old2, new2)

# Fix 3: line ~2680 - "if is_trading_day and bridge_refreshed_for != next_dt:"
old3 = 'if is_trading_day and bridge_refreshed_for != next_dt:'
new3 = 'if trading_day and bridge_refreshed_for != next_dt:'
content = content.replace(old3, new3)

with open("mobile_desktop_runner.py", "w", encoding="utf-8") as f:
    f.write(content)

print("Fixed is_trading_day -> trading_day in mobile_desktop_runner.py")
