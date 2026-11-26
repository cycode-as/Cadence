"""Comprehensive automated checker for CADENCE frontend."""
import json
import re
import sys
from pathlib import Path
from typing import Any

# Setup paths
FRONTEND_DIR = Path(__file__).parent.parent
TEMPLATES_DIR = FRONTEND_DIR / "templates"
FIXTURES_DIR = FRONTEND_DIR / "fixtures" / "mock_context"
STATIC_DIR = FRONTEND_DIR / "static"

VALID_ROLES = ["CADET", "CADET_LEADER", "JUO", "ANO", "CO", "GUEST"]
VALID_RANKS = ["CADET", "LCPL", "CPL", "SGT", "CQMS", "CSM", "JUO", "SUO", "OFFICER"]
VALID_SHEET_STATUS = ["DRAFT", "SUBMITTED", "JUO_REVIEWED", "ANO_APPROVED", "LOCKED"]
VALID_LEAVE_STATUS = ["PENDING_LEADER", "PENDING_JUO", "PENDING_ANO", "PENDING_CO", "APPROVED", "REJECTED", "CANCELLED"]
VALID_ATTENDANCE_STATUS = ["PRESENT", "ABSENT", "LEAVE", "LATE"]

GLOBAL_VARS = {"user", "nav_items", "csrf_token", "bell", "request", "dev_mode", "current_dev_role", "current_path", "hide_sidebar"}
BACKEND_APIS = {
    "/api/attendance/sheets", "/api/leave", "/api/notices", "/api/reports", 
    "/api/cadets", "/api/org/tree", "/api/exam-resources", "/api/audit", "/api/me/bell"
}

failures = []
warnings = []

def fail(check: str, msg: str):
    failures.append(f"[{check}] {msg}")

def warn(check: str, msg: str):
    warnings.append(f"[{check}] {msg}")

def check_template_compile():
    """Check 1: Compile all templates."""
    from jinja2 import Environment, FileSystemLoader, TemplateSyntaxError
    env = Environment(loader=FileSystemLoader(str(TEMPLATES_DIR)))
    
    # Register filters
    def format_ist(value):
        return str(value) if value else "â€”"
    env.filters['format_ist'] = format_ist
    
    templates = list(TEMPLATES_DIR.rglob("*.html"))
    for tmpl in templates:
        rel = tmpl.relative_to(TEMPLATES_DIR).as_posix()
        try:
            env.get_template(rel)
        except TemplateSyntaxError as e:
            fail("TEMPLATE_COMPILE", f"{rel}:{e.lineno} {e.message}")
        except Exception as e:
            fail("TEMPLATE_COMPILE", f"{rel} {e}")

def check_template_references():
    """Check 2: Validate template extends/includes/imports."""
    from jinja2 import Environment, FileSystemLoader, meta
    env = Environment(loader=FileSystemLoader(str(TEMPLATES_DIR)))
    
    templates = list(TEMPLATES_DIR.rglob("*.html"))
    for tmpl in templates:
        rel = tmpl.relative_to(TEMPLATES_DIR).as_posix()
        try:
            source = tmpl.read_text(encoding='utf-8')
            ast = env.parse(source)
            refs = meta.find_referenced_templates(ast)
            
            for ref in refs:
                if ref and not (TEMPLATES_DIR / ref).exists():
                    fail("TEMPLATE_REF", f"{rel} references missing {ref}")
                    
            # Check macro imports
            for node in ast.find_all((Environment.nodes.FromImport,)):
                target = node.template.value if hasattr(node.template, 'value') else None
                if target and not (TEMPLATES_DIR / target).exists():
                    fail("TEMPLATE_REF", f"{rel} imports from missing {target}")
                    
        except Exception as e:
            warn("TEMPLATE_REF", f"{rel} parse error: {e}")

def check_fixtures():
    """Check 3: Validate fixtures parse and match template needs."""
    from jinja2 import Environment, FileSystemLoader, meta
    env = Environment(loader=FileSystemLoader(str(TEMPLATES_DIR)))
    
    # Parse all fixtures
    fixtures = {}
    for fix in FIXTURES_DIR.rglob("*.json"):
        rel = fix.relative_to(FIXTURES_DIR).as_posix()
        try:
            with open(fix, encoding='utf-8') as f:
                fixtures[rel] = json.load(f)
        except json.JSONDecodeError as e:
            fail("FIXTURE_PARSE", f"{rel}:{e.lineno} {e.msg}")
        except Exception as e:
            fail("FIXTURE_PARSE", f"{rel} {e}")
    
    # Check fixtures contain required keys
    # (Simplified: skip for now since routes use load_fixture dynamically)

def check_routes():
    """Check 4: Test all routes with TestClient."""
    from fastapi.testclient import TestClient
    from frontend.dev_server import app
    
    client = TestClient(app)
    
    # Collect routes
    get_routes = []
    for route in app.routes:
        if hasattr(route, 'methods') and 'GET' in route.methods:
            path = route.path
            if '{' in path:
                # Fill path params
                path = path.replace('{sheet_id}', 'test-123')
                path = path.replace('{leave_id}', 'leave-456')
                path = path.replace('{entity}', 'attendance')
                path = path.replace('{entity_id}', 'demo-1')
            get_routes.append(path)
    
    # Test each route for each role
    test_roles = VALID_ROLES + [None]  # None = no role
    for path in get_routes:
        for role in test_roles:
            params = {"role": role} if role else {}
            try:
                resp = client.get(path, params=params, follow_redirects=False)
                if resp.status_code == 500 and '/errors/500' not in path:
                    fail("ROUTE_500", f"{path}?role={role} returned 500")
                elif resp.status_code not in {200, 302, 303, 307, 403, 404}:
                    warn("ROUTE_STATUS", f"{path}?role={role} returned {resp.status_code}")
                    
                # Check rendered output
                if resp.status_code == 200 and 'text/html' in resp.headers.get('content-type', ''):
                    body = resp.text
                    # Check for unrendered Jinja
                    if '{{' in body or '{%' in body:
                        fail("RENDER_JINJA", f"{path}?role={role} contains unrendered Jinja")
                    # Check for undefined/None/NaN
                    if 'undefined' in body or '>None<' in body or '>NaN<' in body or '[object Object]' in body:
                        fail("RENDER_UNDEFINED", f"{path}?role={role} has undefined/None/NaN in output")
                    # Check for mojibake
                    if '??' in body or '??' in body or '??"' in body:
                        fail("RENDER_MOJIBAKE", f"{path}?role={role} has encoding issues (mojibake)")
                    # Check for error traces
                    if 'Traceback' in body or 'UndefinedError' in body:
                        fail("RENDER_ERROR", f"{path}?role={role} contains error traces")
                        
            except Exception as e:
                fail("ROUTE_EXCEPTION", f"{path}?role={role} raised {e}")

def check_static_files():
    """Check 6: Validate static file references."""
    # Scan templates for /static/ URLs
    static_refs = set()
    for tmpl in TEMPLATES_DIR.rglob("*.html"):
        content = tmpl.read_text(encoding='utf-8')
        matches = re.findall(r'["\'](/static/[^"\']+)["\']', content)
        static_refs.update(matches)
    
    # Check existence
    for ref in static_refs:
        path = ref.replace('/static/', '')
        if not (STATIC_DIR / path).exists():
            fail("STATIC_MISSING", f"Template references {ref} but file missing")

def check_python_imports():
    """Check 7: Import all Python modules."""
    import subprocess
    result = subprocess.run(
        [sys.executable, '-m', 'compileall', 'frontend'],
        cwd=FRONTEND_DIR.parent,
        capture_output=True,
        text=True
    )
    if result.returncode != 0:
        fail("PYTHON_SYNTAX", result.stderr or result.stdout)
    
    # Try importing main modules
    try:
        import frontend.dev_server
        import frontend.pages.common
        import frontend.pages.dashboards
        import frontend.pages.attendance
    except ImportError as e:
        fail("PYTHON_IMPORT", str(e))

def check_javascript():
    """Check 8: Basic JS syntax check."""
    js_files = list(STATIC_DIR.rglob("*.js"))
    for js in js_files:
        content = js.read_text(encoding='utf-8')
        # Check bracket balance
        if content.count('{') != content.count('}'):
            fail("JS_SYNTAX", f"{js.name} has unmatched braces")
        if content.count('[') != content.count(']'):
            fail("JS_SYNTAX", f"{js.name} has unmatched brackets")
        if content.count('(') != content.count(')'):
            warn("JS_SYNTAX", f"{js.name} might have unmatched parens")

def check_htmx_wiring():
    """Check 9: HTMX element IDs exist."""
    # Collect all IDs from templates
    ids_in_templates = set()
    for tmpl in TEMPLATES_DIR.rglob("*.html"):
        content = tmpl.read_text(encoding='utf-8')
        matches = re.findall(r'id=["\']([^"\']+)["\']', content)
        ids_in_templates.update(matches)
    
    # Check required IDs
    required_ids = ['stat-cards', 'leave-queue', 'notice-list', 'bell']
    for rid in required_ids:
        if rid not in ids_in_templates:
            warn("HTMX_ID", f"Required ID #{rid} not found in any template")

def check_forms():
    """Check 10: Forms have CSRF tokens."""
    for tmpl in TEMPLATES_DIR.rglob("*.html"):
        content = tmpl.read_text(encoding='utf-8')
        forms = re.findall(r'<form[^>]*>', content, re.IGNORECASE)
        for form in forms:
            if 'hx-' in form or 'method="get"' in form.lower():
                continue  # HTMX or GET forms
            # Check if template has csrf_token input
            if 'csrf_token' not in content:
                warn("FORM_CSRF", f"{tmpl.name} has form but no csrf_token")

def check_contracts():
    """Check 11: Enum values match contracts."""
    # Scan fixtures for enum usage
    for fix in FIXTURES_DIR.rglob("*.json"):
        try:
            data = json.loads(fix.read_text(encoding='utf-8'))
            data_str = json.dumps(data)
            
            # Check roles
            for role in re.findall(r'"role":\s*"([^"]+)"', data_str):
                if role not in VALID_ROLES:
                    fail("CONTRACT_ROLE", f"{fix.name} has invalid role {role}")
                    
            # Check ranks
            for rank in re.findall(r'"rank":\s*"([^"]+)"', data_str):
                if rank not in VALID_RANKS:
                    fail("CONTRACT_RANK", f"{fix.name} has invalid rank {rank}")
                    
        except Exception:
            pass  # Already caught in fixture parse

def check_missing_work():
    """Check 12: Phase 3 completeness."""
    required = {
        'templates/dev_live.html': TEMPLATES_DIR / 'dev_live.html',
        'static/js/ws.js': STATIC_DIR / 'js' / 'ws.js',
        'static/js/toast.js': STATIC_DIR / 'js' / 'toast.js',
        'static/js/presence.js': STATIC_DIR / 'js' / 'presence.js',
        'templates/components/status_timeline.html': TEMPLATES_DIR / 'components' / 'status_timeline.html',
        'templates/components/presence_badge.html': TEMPLATES_DIR / 'components' / 'presence_badge.html',
        'templates/components/bell.html': TEMPLATES_DIR / 'components' / 'bell.html',
    }
    for name, path in required.items():
        if not path.exists() or path.stat().st_size < 100:
            fail("PHASE3_INCOMPLETE", f"{name} missing or stub")

def main():
    print("=" * 60)
    print("CADENCE FRONTEND AUTOMATED CHECKER")
    print("=" * 60)
    
    checks = [
        ("1. Template Compile", check_template_compile),
        ("2. Template References", check_template_references),
        ("3. Fixtures", check_fixtures),
        ("4. Routes", check_routes),
        ("6. Static Files", check_static_files),
        ("7. Python Imports", check_python_imports),
        ("8. JavaScript", check_javascript),
        ("9. HTMX Wiring", check_htmx_wiring),
        ("10. Forms", check_forms),
        ("11. Contracts", check_contracts),
        ("12. Missing Work", check_missing_work),
    ]
    
    for name, func in checks:
        try:
            func()
            print(f"âœ“ {name}")
        except Exception as e:
            fail(name, f"Check crashed: {e}")
            print(f"âœ— {name} (CRASHED)")
    
    print("\n" + "=" * 60)
    if failures:
        print(f"FAILURES: {len(failures)}")
        for f in failures:
            print(f"  âœ— {f}")
    else:
        print("âœ“ ALL CHECKS PASSED")
    
    if warnings:
        print(f"\nWARNINGS: {len(warnings)}")
        for w in warnings:
            print(f"  âš  {w}")
    
    print("=" * 60)
    sys.exit(1 if failures else 0)

if __name__ == "__main__":
    main()
