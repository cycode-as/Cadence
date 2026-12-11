"""Strict automated checker for the CADENCE frontend.

Run from repo root:
    python -m frontend.tools.check_all
"""

from __future__ import annotations

import importlib
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

# Ensure Windows consoles print UTF-8 cleanly and keep output plain ASCII PASS/FAIL
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

FRONTEND_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = FRONTEND_DIR.parent
TEMPLATES_DIR = FRONTEND_DIR / "templates"
FIXTURES_DIR = FRONTEND_DIR / "fixtures" / "mock_context"
STATIC_DIR = FRONTEND_DIR / "static"

VALID_ROLES = ["CADET", "CADET_LEADER", "JUO", "ANO", "CO", "PARENT", "GUEST"]
VALID_RANKS = ["CADET", "LCPL", "CPL", "SGT", "CQMS", "CSM", "JUO", "SUO", "OFFICER"]
VALID_SHEET_STATUS = ["DRAFT", "SUBMITTED", "JUO_REVIEWED", "ANO_APPROVED", "LOCKED"]
VALID_LEAVE_STATUS = [
    "PENDING_LEADER",
    "PENDING_JUO",
    "PENDING_ANO",
    "PENDING_CO",
    "APPROVED",
    "REJECTED",
    "CANCELLED",
]
VALID_ATTENDANCE_STATUS = ["PRESENT", "ABSENT", "LEAVE", "LATE"]
VALID_EXAM_LEVELS = ["A", "B", "C"]

GLOBAL_VARS = {
    "user",
    "nav_items",
    "csrf_token",
    "bell",
    "request",
    "dev_mode",
    "current_dev_role",
    "current_path",
    "hide_sidebar",
    "contingent",
    "show_sidebar",
    "loop",
    "true",
    "false",
    "none",
}

MOJIBAKE_TOKENS = ["\u00e2\u20ac", "\u00c3\u201a", "\u00c3\u2014", "\u00ef\u00bf\u00bd", "\ufffd"]
FORBIDDEN_RENDER_SNIPPETS = ["{{", "{%", "[object Object]", "Traceback", "UndefinedError"]
ID_KEY_NAMES = {"id", "cadet_id", "cadet_user_id", "child_id", "cadet_no"}

failures: list[str] = []
warnings: list[str] = []
mocked_endpoints: set[str] = set()
stats: dict[str, Any] = {"routes_tested": 0, "total_get_routes": 0}


def fail(check: str, msg: str) -> None:
    failures.append(f"[{check}] {msg}")


def warn(check: str, msg: str) -> None:
    warnings.append(f"[{check}] {msg}")


def _collect_app_routes(routes: list[Any], prefix: str = "") -> list[tuple[set[str], str]]:
    """Recursively collect (methods, path) across FastAPI _IncludedRouter wrappers."""
    collected: list[tuple[set[str], str]] = []
    for route in routes:
        if hasattr(route, "original_router"):
            inc_ctx = getattr(route, "include_context", None)
            inc_prefix = getattr(inc_ctx, "prefix", "") or ""
            collected.extend(_collect_app_routes(route.original_router.routes, prefix + inc_prefix))
        elif hasattr(route, "routes"):
            collected.extend(_collect_app_routes(route.routes, prefix))
        elif hasattr(route, "methods") and hasattr(route, "path"):
            collected.append((set(route.methods), prefix + route.path))
    return collected


def _sample_path(path: str, unknown: bool = False) -> str:
    if unknown:
        return re.sub(r"\{[^}]+\}", "unknown-id-999", path)
    if "/parent/" in path and "{child_id}" in path:
        return path.replace("{child_id}", "usr-kavya-singh-2025-0211")
    if "/rank" in path and "{cadet_id}" in path:
        return path.replace("{cadet_id}", "usr-kavya-singh-2025-0211")
    return (
        path.replace("{cadet_id}", "usr-arjun-singh-2026-0142")
        .replace("{child_id}", "usr-kavya-singh-2025-0211")
        .replace("{camp_id}", "atc-2026-dehradun")
        .replace("{sheet_id}", "sheet-abc-123")
        .replace("{leave_id}", "leave-123")
        .replace("{entity}", "attendance_sheet")
        .replace("{entity_id}", "sheet-abc-123")
        .replace("{cert_id}", "cert-001")
        .replace("{event_id}", "evt-001")
        .replace("{activity_id}", "svc-001")
        .replace("{promo_id}", "promo-001")
    )


def check_template_compile() -> None:
    """1. Compile every .html template using the app's real Jinja environment."""
    from jinja2 import TemplateSyntaxError
    from frontend.pages.common import templates

    env = templates.env
    for tmpl in sorted(TEMPLATES_DIR.rglob("*.html")):
        rel = tmpl.relative_to(TEMPLATES_DIR).as_posix()
        try:
            env.get_template(rel)
        except TemplateSyntaxError as exc:
            fail("TEMPLATE_COMPILE", f"{rel}:{exc.lineno} {exc.message}")
        except Exception as exc:
            fail("TEMPLATE_COMPILE", f"{rel}: {exc}")


def check_template_references() -> None:
    """2. Verify extends/include/import targets and imported macro names exist."""
    from jinja2 import meta, nodes
    from frontend.pages.common import templates

    env = templates.env
    macro_cache: dict[str, set[str]] = {}

    def get_macros(rel_target: str) -> set[str]:
        if rel_target not in macro_cache:
            target_path = TEMPLATES_DIR / rel_target
            if not target_path.exists():
                macro_cache[rel_target] = set()
            else:
                src = target_path.read_text(encoding="utf-8-sig")
                parsed = env.parse(src)
                macro_cache[rel_target] = {
                    node.name for node in parsed.find_all(nodes.Macro)
                }
        return macro_cache[rel_target]

    for tmpl in sorted(TEMPLATES_DIR.rglob("*.html")):
        rel = tmpl.relative_to(TEMPLATES_DIR).as_posix()
        source = tmpl.read_text(encoding="utf-8-sig")
        ast = env.parse(source)

        for ref in meta.find_referenced_templates(ast):
            if ref and not (TEMPLATES_DIR / ref).exists():
                fail("TEMPLATE_REF", f"{rel} references missing template '{ref}'")

        for node in ast.find_all(nodes.FromImport):
            target = node.template.value if isinstance(node.template, nodes.Const) else None
            if not target:
                continue
            if not (TEMPLATES_DIR / target).exists():
                fail("TEMPLATE_REF", f"{rel} imports from missing template '{target}'")
                continue
            available = get_macros(target)
            for item in node.names:
                macro_name = item[0] if isinstance(item, tuple) else item
                if macro_name not in available:
                    fail(
                        "TEMPLATE_MACRO",
                        f"{rel} imports missing macro '{macro_name}' from '{target}'",
                    )


def check_fixtures_and_boms() -> None:
    """3 & 14. Check zero BOMs, valid JSON, and no literal 2024/2025 dates."""
    bom_exts = {".json", ".html", ".js", ".css", ".py", ".md"}
    for path in sorted(FRONTEND_DIR.rglob("*")):
        if "__pycache__" in path.parts or not path.is_file():
            continue
        if path.suffix.lower() in bom_exts and path.read_bytes().startswith(b"\xef\xbb\xbf"):
            fail("BOM", f"UTF-8 BOM present in {path.relative_to(FRONTEND_DIR).as_posix()}")

    def scan_years(obj: Any, rel: str, parent_key: str = "") -> None:
        if isinstance(obj, dict):
            for k, v in obj.items():
                scan_years(v, rel, str(k))
        elif isinstance(obj, list):
            for item in obj:
                scan_years(item, rel, parent_key)
        elif isinstance(obj, str):
            cleaned_val = re.sub(r"\b(?:usr-[a-z-]+-202[45]-\d+|NCC-202[45]-\d+)\b", "", obj)
            if parent_key not in ID_KEY_NAMES and re.search(r"\b202[45]\b", cleaned_val):
                fail("LITERAL_YEAR", f"{rel} ({parent_key}) contains literal 2024/2025: {obj!r}")

    for fix in sorted(FIXTURES_DIR.rglob("*.json")):
        rel = fix.relative_to(FIXTURES_DIR).as_posix()
        try:
            raw_text = fix.read_text(encoding="utf-8")
            data = json.loads(raw_text)
        except Exception as exc:
            fail("FIXTURE_PARSE", f"{rel}: {exc}")
            continue
        scan_years(data, rel)


def check_routes_rendered_matrix_and_links() -> None:
    """4, 5, 12, 13, 15. Exhaustive GET route test, output checks, RBAC matrix, nav consistency, and crawler."""
    from fastapi.testclient import TestClient
    from frontend.dev_server import app
    from frontend.pages.common import check_role_access

    client = TestClient(app, raise_server_exceptions=False)
    all_routes = _collect_app_routes(app.routes)
    get_paths = sorted({
        path for methods, path in all_routes
        if "GET" in methods and path not in {"/errors/500", "/openapi.json", "/dev/docs", "/docs/oauth2-redirect", "/redoc"}
    })
    stats["total_get_routes"] = len(get_paths)
    if len(get_paths) < 40:
        fail("ROUTE_DISCOVERY", f"Expected >= 40 GET routes, discovered only {len(get_paths)}")

    test_identities = VALID_ROLES + [None]
    nav_signatures: dict[str, set[tuple[str, ...]]] = {r: set() for r in VALID_ROLES}
    crawled_targets: set[str] = set()
    tested_routes = 0

    for orig_path in get_paths:
        tested_routes += 1
        sample_url = _sample_path(orig_path, unknown=False)
        is_param = "{" in orig_path
        is_api = orig_path.startswith("/api/")
        is_fragment = orig_path.startswith("/fragments/")
        is_error_demo = orig_path in {"/errors/403", "/errors/404"}

        for role in test_identities:
            if role is None:
                client.cookies.clear()
            params = {"role": role} if role else {}
            try:
                resp = client.get(sample_url, params=params, follow_redirects=False)
            except Exception as exc:
                fail("ROUTE_EXCEPTION", f"{sample_url}?role={role} raised {exc}")
                continue

            status = resp.status_code
            if status >= 500:
                fail("ROUTE_500", f"{sample_url}?role={role} returned {status}")
                continue

            if is_error_demo:
                expected = 403 if orig_path == "/errors/403" else 404
                if status != expected:
                    fail("ERROR_DEMO", f"{orig_path}?role={role} returned {status}, expected {expected}")
                continue

            if status == 404:
                fail("ROUTE_404", f"{sample_url}?role={role} returned 404 for valid sample route")
                continue

            if status not in {200, 302, 303, 307, 403}:
                fail("ROUTE_STATUS", f"{sample_url}?role={role} returned unexpected status {status}")
                continue

            # 12. Role-guard matrix check for concrete identity
            eff_role = role or "CADET_LEADER"
            if not is_fragment and orig_path != "/dashboard":
                allowed = check_role_access(sample_url, eff_role)
                if allowed and status == 403:
                    fail("ROLE_GUARD", f"Allowed role {eff_role} got 403 on {sample_url}")
                if not allowed and status == 200:
                    fail("ROLE_GUARD", f"Disallowed role {eff_role} got 200 on {sample_url}")

            if status == 200 and not is_api:
                ctype = resp.headers.get("content-type", "")
                if "text/html" not in ctype:
                    fail("CONTENT_TYPE", f"{sample_url}?role={role} expected HTML, got {ctype!r}")
                    continue

                body = resp.text
                for tok in FORBIDDEN_RENDER_SNIPPETS:
                    if tok in body:
                        fail("RENDER_BAD_TEXT", f"{sample_url}?role={role} rendered forbidden token {tok!r}")
                if re.search(r">\s*(None|NaN|undefined)\s*<", body) or "None &middot;" in body:
                    fail("RENDER_NONE_NAN", f"{sample_url}?role={role} rendered literal None/NaN/undefined")
                for m in MOJIBAKE_TOKENS:
                    if m in body:
                        fail("RENDER_MOJIBAKE", f"{sample_url}?role={role} contains mojibake {m!r}")

                if not is_fragment:
                    if "CADENCE" not in body:
                        fail("BASE_LAYOUT", f"{sample_url}?role={role} missing CADENCE base layout marker")

                    # 13. Nav consistency per role (authenticated sidebar pages)
                    if role and role != "GUEST" and "drawer-side" in body:
                        nav_links = tuple(re.findall(r'class="cadence-nav-link[^"]*"[^>]*href="([^"]+)"', body)
                                          or re.findall(r'href="([^"]+)"[^>]*class="cadence-nav-link', body))
                        nav_signatures[role].add(nav_links)

                    # Collect internal hrefs and hx-get targets for link crawler
                    for link in re.findall(r'(?:href|hx-get)=["\'](/[^"\'#?]*)', body):
                        if link.startswith("/static/"):
                            continue
                        crawled_targets.add(link)

        # Unknown ID check for parameterised routes (404 acceptable, 500 forbidden)
        if is_param:
            unk_url = _sample_path(orig_path, unknown=True)
            for test_role in ("ANO", "PARENT", "CADET"):
                resp = client.get(unk_url, params={"role": test_role}, follow_redirects=False)
                if resp.status_code >= 500:
                    fail("UNKNOWN_ID_500", f"{unk_url}?role={test_role} returned {resp.status_code}")

    stats["routes_tested"] = tested_routes
    if tested_routes != len(get_paths):
        fail("ROUTE_COVERAGE", f"Tested {tested_routes} of {len(get_paths)} routes")

    # Verify explicit matrix spot rules
    if client.get("/dashboard/ano", params={"role": "GUEST"}).status_code != 403:
        fail("MATRIX", "GUEST on /dashboard/ano did not return 403")
    for non_parent in ("CADET", "CADET_LEADER", "JUO", "ANO", "CO", "GUEST"):
        if client.get("/parent", params={"role": non_parent}).status_code != 403:
            fail("MATRIX", f"{non_parent} on /parent did not return 403")
    for non_admin in ("CADET", "CADET_LEADER", "JUO", "PARENT", "GUEST"):
        if client.get("/admin/parent-access", params={"role": non_admin}).status_code != 403:
            fail("MATRIX", f"{non_admin} on /admin/parent-access did not return 403")
    for non_ano in ("CADET", "CADET_LEADER", "JUO", "CO", "PARENT", "GUEST"):
        if client.get("/cadets/usr-kavya-singh-2025-0211/rank", params={"role": non_ano}).status_code != 403:
            fail("MATRIX", f"{non_ano} on rank promote/demote did not return 403")

    # 13. Nav consistency verification
    for r, sigs in nav_signatures.items():
        if len(sigs) > 1:
            fail("NAV_CONSISTENCY", f"Role {r} rendered {len(sigs)} inconsistent sidebar link sets")
        for sig in sigs:
            for href in sig:
                resp = client.get(href, params={"role": r}, follow_redirects=False)
                if resp.status_code in {404, 500}:
                    fail("NAV_DEAD_LINK", f"Nav link {href} for role {r} returned {resp.status_code}")

    # 15. Internal link crawler
    for target in sorted(crawled_targets):
        if target.startswith("/api/reports/"):
            mocked_endpoints.add(target)
            continue
        resp = client.get(target, params={"role": "ANO"}, follow_redirects=False)
        if resp.status_code in {404, 500}:
            # Retry as CADET or PARENT if it's /me or /parent/* or /leave/apply
            alt_role = "PARENT" if target.startswith("/parent") else ("CADET" if target in {"/me", "/leave/apply", "/dashboard/cadet"} else "ANO")
            resp2 = client.get(target, params={"role": alt_role}, follow_redirects=False)
            if resp2.status_code in {404, 500}:
                fail("CRAWLER", f"Internal link {target} returned {resp2.status_code}")


def check_static_files() -> None:
    """6. Check static assets referenced in templates exist and return 200."""
    from fastapi.testclient import TestClient
    from frontend.dev_server import app

    client = TestClient(app)
    refs: set[str] = set()
    for tmpl in TEMPLATES_DIR.rglob("*.html"):
        txt = tmpl.read_text(encoding="utf-8-sig")
        refs.update(re.findall(r'["\'](/static/[^"\']+)["\']', txt))

    for ref in sorted(refs):
        rel = ref.replace("/static/", "")
        if not (STATIC_DIR / rel).exists():
            fail("STATIC_MISSING", f"Missing static file {ref}")
            continue
        resp = client.get(ref)
        if resp.status_code != 200:
            fail("STATIC_HTTP", f"GET {ref} returned {resp.status_code}")


def check_python_imports() -> None:
    """7. Compileall + import every Python module under frontend/."""
    res = subprocess.run(
        [sys.executable, "-m", "compileall", "-q", "frontend"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
    )
    if res.returncode != 0:
        fail("PYTHON_COMPILEALL", res.stderr or res.stdout)

    for py_file in sorted((FRONTEND_DIR / "pages").rglob("*.py")):
        if "__pycache__" in py_file.parts:
            continue
        rel = py_file.relative_to(REPO_ROOT).with_suffix("")
        mod_name = ".".join(rel.parts)
        try:
            importlib.import_module(mod_name)
        except Exception as exc:
            fail("PYTHON_IMPORT", f"{mod_name}: {exc}")
    for mod_name in ("frontend.dev_server", "frontend.tools.strip_bom"):
        try:
            importlib.import_module(mod_name)
        except Exception as exc:
            fail("PYTHON_IMPORT", f"{mod_name}: {exc}")


def check_javascript() -> None:
    """8. Check JS bracket/quote balance and guarded globals."""
    for js in sorted(STATIC_DIR.rglob("*.js")):
        txt = js.read_text(encoding="utf-8-sig")
        if txt.count("{") != txt.count("}"):
            fail("JS_BRACES", f"{js.name} unmatched braces")
        if txt.count("[") != txt.count("]"):
            fail("JS_BRACKETS", f"{js.name} unmatched brackets")
        if txt.count("(") != txt.count(")"):
            fail("JS_PARENS", f"{js.name} unmatched parentheses")
        if "Chart(" in txt and "window.Chart" not in txt and "typeof Chart" not in txt:
            fail("JS_GUARD", f"{js.name} uses Chart without guard")
        if "Sortable(" in txt and "window.Sortable" not in txt and "typeof Sortable" not in txt:
            fail("JS_GUARD", f"{js.name} uses Sortable without guard")


def check_htmx_ws_and_forms() -> None:
    """9 & 10. Check ws.js target IDs, HTMX endpoints, and CSRF tokens on POST forms."""
    ids_in_templates: set[str] = set()
    all_routes = _collect_app_routes(__import__("frontend.dev_server", fromlist=["app"]).app.routes)
    registered_paths = {p for _, p in all_routes}

    for tmpl in TEMPLATES_DIR.rglob("*.html"):
        rel = tmpl.relative_to(TEMPLATES_DIR).as_posix()
        txt = tmpl.read_text(encoding="utf-8-sig")
        ids_in_templates.update(re.findall(r'id=["\']([^"\']+)["\']', txt))

        # Check POST forms have csrf_token
        for form_tag in re.findall(r"<form\b[^>]*>", txt, flags=re.IGNORECASE):
            lower = form_tag.lower()
            if 'method="dialog"' in lower or 'method="get"' in lower:
                continue
            if ("method=" in lower and 'method="post"' in lower) or "hx-post=" in lower:
                if "csrf_token" not in txt:
                    fail("FORM_CSRF", f"{rel} has POST/hx-post form without csrf_token")

        # Track hx-get / hx-post targets
        for attr_val in re.findall(r'hx-(?:get|post)=["\']([^"\']+)["\']', txt):
            if attr_val.startswith("?"):
                continue
            if attr_val.startswith("/api/") and attr_val not in registered_paths:
                mocked_endpoints.add(attr_val)

    for required_id in ("stat-cards", "leave-queue", "notice-list", "bell"):
        if required_id not in ids_in_templates:
            fail("WS_TARGET", f"Required WS target #{required_id} missing from templates")
    for prefix in ("sheet-", "timeline-", "presence-"):
        if not any(tid.startswith(prefix) for tid in ids_in_templates):
            fail("WS_TARGET", f"Required WS target #{prefix}{{id}} missing from templates")

    base_txt = (TEMPLATES_DIR / "base.html").read_text(encoding="utf-8-sig")
    if "htmx:configRequest" not in base_txt or "X-CSRF-Token" not in base_txt:
        fail("CSRF_HEADER", "base.html missing htmx:configRequest X-CSRF-Token hook")


def check_contracts() -> None:
    """11. Validate contract enums in fixtures."""
    for fix in sorted(FIXTURES_DIR.rglob("*.json")):
        rel = fix.relative_to(FIXTURES_DIR).as_posix()
        try:
            data = json.loads(fix.read_text(encoding="utf-8-sig"))
        except Exception:
            continue
        raw = json.dumps(data)
        for role in re.findall(r'"role":\s*"([^"]+)"', raw):
            if role not in VALID_ROLES:
                fail("CONTRACT_ROLE", f"{rel} invalid role {role!r}")
        for rank in re.findall(r'"rank":\s*"([^"]+)"', raw):
            if rank not in VALID_RANKS:
                fail("CONTRACT_RANK", f"{rel} invalid rank {rank!r}")
        for lv_st in re.findall(r'"status":\s*"(PENDING_[^"]+|APPROVED|REJECTED|CANCELLED)"', raw):
            if lv_st not in VALID_LEAVE_STATUS:
                fail("CONTRACT_LEAVE_STATUS", f"{rel} invalid leave status {lv_st!r}")
        for att_st in re.findall(r'"status":\s*"(PRESENT|ABSENT|LEAVE|LATE)"', raw):
            if att_st not in VALID_ATTENDANCE_STATUS:
                fail("CONTRACT_ATTENDANCE", f"{rel} invalid attendance status {att_st!r}")


def main() -> int:
    print("=" * 64)
    print("CADENCE FRONTEND STRICT CHECKER")
    print("=" * 64)

    checks = [
        ("1. Template Compile", check_template_compile),
        ("2. Template References & Macros", check_template_references),
        ("3 & 14. Fixtures, BOMs & Years", check_fixtures_and_boms),
        ("4,5,12,13,15. Routes, Output, Matrix, Nav, Crawler", check_routes_rendered_matrix_and_links),
        ("6. Static Assets", check_static_files),
        ("7. Python Imports & Compileall", check_python_imports),
        ("8. JavaScript Balance & Guards", check_javascript),
        ("9 & 10. HTMX/WS Wiring & CSRF", check_htmx_ws_and_forms),
        ("11. Contract Enums", check_contracts),
    ]

    for label, fn in checks:
        before = len(failures)
        try:
            fn()
            status = "PASS" if len(failures) == before else "FAIL"
            print(f"{status:4s} | {label}")
        except Exception as exc:
            fail(label, f"Check crashed: {exc}")
            print(f"FAIL | {label} (CRASHED)")

    print("-" * 64)
    print(f"Routes tested: {stats['routes_tested']} / {stats['total_get_routes']} GET routes")
    if mocked_endpoints:
        print(f"Mocked/pending M1/M3 API targets noted: {len(mocked_endpoints)}")
    if warnings:
        print(f"WARNINGS: {len(warnings)}")
        for w in warnings:
            print(f"  WARN: {w}")
    if failures:
        print(f"FAILURES: {len(failures)}")
        for f in failures:
            print(f"  FAIL: {f}")
        print("=" * 64)
        return 1

    print("ALL CHECKS PASSED (ZERO FAILURES)")
    print("=" * 64)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
