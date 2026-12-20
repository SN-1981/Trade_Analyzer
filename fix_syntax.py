import re

with open("mobile_desktop_runner.py", "r", encoding="utf-8") as f:
    content = f.read()

# Remove ALL leftover import blocks from the SA-34 extraction.
# There are three at the top (lines 5-6, 9-10, 13-14) and three after main() (near line 3033).
# Pattern matches: "from mdr_phases.xxx import (\n)" followed by ")" on next line.
pattern = r'from mdr_phases\.(\w+) import \(\s*\)\n\)'

# Remove all such occurrences
new_content = re.sub(pattern, '', content)

# Verify: check if any remain
if re.search(r'from mdr_phases', new_content):
    print("WARNING: Some mdr_phases imports remain")
    # Try more specific removal
    lines = new_content.split('\n')
    cleaned = []
    i = 0
    while i < len(lines):
        line = lines[i]
        # Check if this line starts a leftover import block
        if line.startswith('from mdr_phases.') and 'import (' in line:
            # Skip this line and the closing ) line
            i += 2  # skip the import line and the ) line
            # Also skip any blank lines after
            while i < len(lines) and lines[i].strip() == '':
                i += 1
            continue
        cleaned.append(line)
        i += 1
    new_content = '\n'.join(cleaned)

with open("mobile_desktop_runner.py", "w", encoding="utf-8") as f:
    f.write(new_content)

# Verify parse
try:
    import ast
    ast.parse(open("mobile_desktop_runner.py").read())
    print("Fixed SyntaxError: removed all leftover import blocks")
    print("File parses successfully")
except SyntaxError as e:
    print(f"Still has syntax error: {e}")
