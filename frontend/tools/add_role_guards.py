"""Add role guards to all page routers."""
import sys
from pathlib import Path
import re

FRONTEND_DIR = Path(__file__).parent.parent
PAGES_DIR = FRONTEND_DIR / "pages"

# Role requirements per route
ROUTE_GUARDS = {
    'dashboards.py': {
        '/dashboard/cadet': ['CADET'],
        '/dashboard/leader': ['CADET_LEADER'],
        '/dashboard/juo': ['JUO'],
        '/dashboard/ano': ['ANO'],
        '/dashboard/co': ['CO'],
    },
    'attendance.py': {
        '/attendance/sheet/{sheet_id}': ['CADET_LEADER', 'JUO', 'ANO'],
        '/attendance/review': ['CADET_LEADER', 'JUO', 'ANO'],
        '/attendance/history': ['CADET', 'CADET_LEADER', 'JUO', 'ANO', 'CO'],
    },
    'leave.py': {
        '/leave/apply': ['CADET'],
        '/leave/{leave_id}': ['CADET', 'CADET_LEADER', 'JUO', 'ANO', 'CO'],
        '/leave': ['CADET', 'CADET_LEADER', 'JUO', 'ANO', 'CO'],
    },
    'notices.py': {
        '/notices/new': ['JUO', 'ANO', 'CO'],
        '/notices': ['CADET', 'CADET_LEADER', 'JUO', 'ANO', 'CO'],
    },
    'reports.py': {
        '/reports': ['JUO', 'ANO', 'CO'],
    },
    'admin.py': {
        '/admin/roster': ['ANO', 'CO'],
        '/admin/import': ['ANO', 'CO'],
        '/admin/squads': ['ANO', 'CO'],
        '/admin/audit': ['ANO', 'CO'],
    },
}

def add_role_guard(content: str, router_name: str) -> str:
    """Add role guard checks to router functions."""
    
    # Ensure require_role is imported
    if 'require_role' not in content:
        content = re.sub(
            r'from frontend\.pages\.common import \((.*?)\)',
            r'from frontend.pages.common import (\1,\n    require_role)',
            content,
            flags=re.DOTALL
        )
    
    guards = ROUTE_GUARDS.get(router_name, {})
    
    for route, roles in guards.items():
        # Find function for this route
        route_pattern = route.replace('{', r'\{').replace('}', r'\}')
        func_pattern = rf'@router\.get\("{route_pattern}".*?\ndef (\w+)\(request: Request[^)]*\)'
        
        match = re.search(func_pattern, content, re.DOTALL)
        if match:
            func_name = match.group(1)
            func_start = match.end()
            
            # Check if guard already exists
            next_lines = content[func_start:func_start+200]
            if 'require_role' not in next_lines:
                # Insert guard check
                guard_code = f'\n    guard = require_role(request, {roles})\n    if guard:\n        return guard\n'
                content = content[:func_start] + guard_code + content[func_start:]
    
    return content

def main():
    fixed = 0
    
    for router_name in ROUTE_GUARDS.keys():
        router_path = PAGES_DIR / router_name
        if not router_path.exists():
            continue
        
        content = router_path.read_text(encoding='utf-8')
        new_content = add_role_guard(content, router_name)
        
        if new_content != content:
            router_path.write_text(new_content, encoding='utf-8')
            print(f"Added guards to: {router_name}")
            fixed += 1
    
    print(f"\nTotal routers updated: {fixed}")

if __name__ == "__main__":
    main()
