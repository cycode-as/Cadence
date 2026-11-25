"""Fix syntax errors introduced by add_role_guards.py"""
import re
from pathlib import Path

PAGES_DIR = Path('frontend/pages')

def fix_file(filepath):
    content = filepath.read_text(encoding='utf-8')
    original = content
    
    # Fix 1: Remove trailing comma in import before require_role
    content = re.sub(
        r'(from frontend\.pages\.common import \([^)]+),\s*\n\s*require_role\)',
        r'\1,\n    require_role)',
        content
    )
    
    # Fix 2: Fix broken function signatures where guard check was inserted before return type
    # Pattern: def func(request: Request)\n    guard = require_role(...\n -> RetType:
    content = re.sub(
        r'(def \w+\([^)]*\))\s*\n\s*(guard = require_role\([^)]+\))\s*\n\s*(if guard:)\s*\n\s*(return guard)\s*\n\s*(-> \w+:)',
        r'\1 \5\n    \2\n    \3\n        \4',
        content
    )
    
    if content != original:
        filepath.write_text(content, encoding='utf-8')
        return True
    return False

files = ['dashboards.py', 'attendance.py', 'leave.py', 'notices.py', 'reports.py', 'admin.py']
fixed = 0

for fname in files:
    fpath = PAGES_DIR / fname
    if fix_file(fpath):
        print(f'Fixed: {fname}')
        fixed += 1

print(f'\nTotal fixed: {fixed}/6')
