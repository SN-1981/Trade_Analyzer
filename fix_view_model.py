with open('c:\\Users\\sunil\\OneDrive\\trade-analysis\\latest\\report_view_model.py', 'r') as f:
    content = f.read()

# Add exchange_specs import after the dataclass import
old_import = 'from dataclasses import dataclass'
new_import = '''from dataclasses import dataclass

from exchange_specs import roll_threshold_nifty, roll_threshold_banknifty  # SA-43: thresholds from shared config'''

if old_import in content:
    content = content.replace(old_import, new_import, 1)
    with open('c:\\Users\\sunil\\OneDrive\\trade-analysis\\latest\\report_view_model.py', 'w') as f:
        f.write(content)
    print('Import added successfully')
else:
    print('Old import not found. Looking for alternative...')
    # Try finding the line number
    for i, line in enumerate(content.splitlines(), 1):
        if 'from dataclasses import dataclass' in line:
            print(f'Found at line {i}: {line[:60]}...')