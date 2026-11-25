"""Visual inspection analyzer for CADENCE frontend."""
import re
from fastapi.testclient import TestClient
from frontend.dev_server import app

client = TestClient(app)

def analyze_html(html: str, route: str, role: str) -> list:
    """Analyze HTML for common visual/structural issues."""
    issues = []
    
    # Check 1: Unrendered Jinja
    if '{{' in html or '{%' in html:
        issues.append(f"❌ Unrendered Jinja template syntax visible")
    
    # Check 2: Missing base layout
    if '<nav' not in html and route not in ['/', '/login']:
        issues.append(f"⚠️  No navbar found (might be expected for some pages)")
    
    # Check 3: Empty main content
    if '<main' in html or 'main-content' in html:
        content_match = re.search(r'<main[^>]*>(.*?)</main>', html, re.DOTALL)
        if content_match and len(content_match.group(1).strip()) < 100:
            issues.append(f"⚠️  Main content area appears empty or very short")
    
    # Check 4: Broken links (href="#" or empty)
    empty_hrefs = html.count('href="#"') + html.count('href=""')
    if empty_hrefs > 5:
        issues.append(f"⚠️  Many placeholder links ({empty_hrefs} href='#' or empty)")
    
    # Check 5: Missing CSRF in forms
    if '<form' in html and 'method="post"' in html.lower():
        if 'csrf_token' not in html and 'X-CSRF-Token' not in html:
            issues.append(f"❌ POST form without CSRF token")
    
    # Check 6: Unclosed tags (basic check)
    open_divs = html.count('<div')
    close_divs = html.count('</div>')
    if abs(open_divs - close_divs) > 2:
        issues.append(f"❌ Mismatched div tags: {open_divs} open vs {close_divs} close")
    
    # Check 7: JavaScript errors visible in HTML
    if 'ReferenceError' in html or 'TypeError' in html or 'undefined is not' in html:
        issues.append(f"❌ JavaScript error visible in HTML")
    
    # Check 8: Empty tables
    if '<table' in html:
        tbody_match = re.search(r'<tbody[^>]*>(.*?)</tbody>', html, re.DOTALL)
        if tbody_match and '<tr' not in tbody_match.group(1):
            issues.append(f"⚠️  Table with empty tbody (might be intentional for empty state)")
    
    # Check 9: Missing titles or headings
    if '<title>' not in html:
        issues.append(f"❌ Missing page title")
    if not re.search(r'<h[123][^>]*>', html):
        issues.append(f"⚠️  No major headings (h1, h2, h3) found")
    
    # Check 10: Broken image references
    broken_imgs = re.findall(r'<img[^>]+src="([^"]*)"', html)
    for img in broken_imgs:
        if img and not img.startswith(('http', '/static', 'data:')):
            issues.append(f"⚠️  Suspicious image src: {img[:50]}")
    
    # Check 11: Inline styles (bad practice)
    inline_styles = html.count('style="')
    if inline_styles > 10:
        issues.append(f"⚠️  Many inline styles ({inline_styles}) - should use Tailwind classes")
    
    # Check 12: Check for stat cards on dashboards
    if '/dashboard/' in route and 'cadence-card' not in html:
        issues.append(f"⚠️  Dashboard missing stat cards")
    
    # Check 13: Check for empty states where expected
    if any(word in route for word in ['/history', '/queue', '/roster', '/audit']):
        if 'No records' not in html and 'No data' not in html and '<tbody' in html:
            # Check if tbody has content
            tbody_match = re.search(r'<tbody[^>]*>(.*?)</tbody>', html, re.DOTALL)
            if tbody_match and '<tr' not in tbody_match.group(1):
                issues.append(f"⚠️  Empty table without 'No records' message")
    
    # Check 14: Chart canvases
    if 'chart' in route.lower() or '/dashboard/' in route:
        if '<canvas' in html:
            canvas_count = html.count('<canvas')
            if 'data-cadence-chart' not in html:
                issues.append(f"⚠️  Canvas found but missing data-cadence-chart attribute")
        # Dashboards should have charts
        if '/dashboard/' in route and '<canvas' not in html:
            issues.append(f"⚠️  Dashboard missing chart canvases")
    
    # Check 15: Accessibility - buttons/links without labels
    button_no_text = len(re.findall(r'<button[^>]*>\s*</button>', html))
    if button_no_text > 0:
        issues.append(f"❌ {button_no_text} button(s) with no text/icon")
    
    return issues

# Test routes
test_routes = [
    # Public & Auth
    ('/', None, 'Guest Home'),
    ('/login', 'GUEST', 'Login'),
    ('/mfa/verify', 'ANO', 'MFA Verify'),
    ('/change-password', 'CADET', 'Change Password'),
    
    # Dashboards
    ('/dashboard/cadet', 'CADET', 'Cadet Dashboard'),
    ('/dashboard/leader', 'CADET_LEADER', 'Leader Dashboard'),
    ('/dashboard/juo', 'JUO', 'JUO Dashboard'),
    ('/dashboard/ano', 'ANO', 'ANO Dashboard'),
    ('/dashboard/co', 'CO', 'CO Dashboard'),
    
    # Attendance
    ('/attendance/sheet/test-123', 'CADET_LEADER', 'Attendance Marking'),
    ('/attendance/sheet/test-456?view=approval', 'JUO', 'Attendance Approval'),
    ('/attendance/review', 'JUO', 'Attendance Review'),
    ('/attendance/history', 'CADET', 'Attendance History'),
    
    # Leave
    ('/leave/apply', 'CADET', 'Leave Application'),
    ('/leave', 'CADET_LEADER', 'Leave Queue'),
    ('/leave/leave-456', 'JUO', 'Leave Detail'),
    
    # Notices
    ('/notices', 'ANO', 'Notices Inbox'),
    ('/notices/new', 'ANO', 'Create Notice'),
    
    # Resources & Reports
    ('/exam-resources', 'GUEST', 'Exam Resources'),
    ('/reports', 'CO', 'Reports'),
    
    # Admin
    ('/admin/roster', 'ANO', 'Roster'),
    ('/admin/import', 'ANO', 'CSV Import'),
    ('/admin/squads', 'ANO', 'Squad Board'),
    ('/admin/audit', 'CO', 'Audit Log'),
    
    # Errors
    ('/errors/403', 'CADET', '403 Error'),
    ('/errors/404', 'CADET', '404 Error'),
]

print("=" * 80)
print("CADENCE FRONTEND VISUAL INSPECTION")
print("=" * 80)

all_issues = []
for route, role, name in test_routes:
    params = {'role': role} if role else {}
    try:
        resp = client.get(route, params=params, follow_redirects=False)
        
        if resp.status_code in [302, 303, 307]:
            print(f"\n📍 {name} ({route})")
            print(f"   ➜ Redirects to {resp.headers.get('location', 'unknown')}")
            continue
        
        if resp.status_code not in [200, 403, 404, 500]:
            print(f"\n❌ {name} ({route})")
            print(f"   Unexpected status: {resp.status_code}")
            all_issues.append(f"{name}: Unexpected status {resp.status_code}")
            continue
        
        html = resp.text
        issues = analyze_html(html, route, role or 'GUEST')
        
        print(f"\n📄 {name} ({route}) - Role: {role or 'None'}")
        print(f"   Status: {resp.status_code} | Size: {len(html)} bytes")
        
        if issues:
            for issue in issues:
                print(f"   {issue}")
            all_issues.extend([f"{name}: {issue}" for issue in issues])
        else:
            print(f"   ✅ No issues detected")
            
    except Exception as e:
        print(f"\n❌ {name} ({route})")
        print(f"   Exception: {str(e)[:100]}")
        all_issues.append(f"{name}: Exception - {str(e)[:60]}")

print("\n" + "=" * 80)
print(f"SUMMARY: {len(test_routes)} routes checked, {len(all_issues)} issues found")
if all_issues:
    print("\nISSUE CATEGORIES:")
    critical = [i for i in all_issues if '❌' in i]
    warnings = [i for i in all_issues if '⚠️' in i]
    print(f"  Critical (❌): {len(critical)}")
    print(f"  Warnings (⚠️): {len(warnings)}")
print("=" * 80)
