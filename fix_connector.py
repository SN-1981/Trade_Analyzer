with open("kite_mcp_server.py", "r", encoding="utf-8") as f:
    content = f.read()

old = "connector = _get_connector()"
new = 'connector_ = globals()["connector"]  # module-level MultiMCPConnector singleton'

content = content.replace(old, new)

old2 = "if not connector.is_kite_connected():"
new2 = "if not connector_.is_kite_connected():"

content = content.replace(old2, new2)

old3 = "kite = connector.kite"
new3 = "kite = connector_.kite"

content = content.replace(old3, new3)

with open("kite_mcp_server.py", "w", encoding="utf-8") as f:
    f.write(content)

print("Fixed _get_connector in kite_mcp_server.py")
