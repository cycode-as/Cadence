# CADENCE Frontend File Inventory (Baseline)

Generated during Step 1 baseline audit against commit `cf54838`.

Legend:
- **REAL**: Substantive implementation; works or only needs minor fixes
- **STUB**: Minimal placeholder (`< 400B` HTML or `{}` / minimal JSON)
- **BROKEN**: Crashes on import/render/parse (BOM, missing import, missing fixture/template, wrong macro args, syntax/mojibake)

## Root & Docs
- `frontend/__init__.py` — REAL
- `frontend/.gitignore` — REAL
- `frontend/README.md` — REAL
- `frontend/CONTRACTS_DRAFT.md` — REAL
- `frontend/CONTRACTS_ADDENDUM.md` — BROKEN (UTF-8 BOM)
- `frontend/dev_server.py` — BROKEN (duplicate `dashboards_router`, missing `/admin/parent-access` & sub-routes, `TemplateResponse` / error handling issues)

## Page Routers (`frontend/pages/`)
- `frontend/pages/__init__.py` — REAL
- `frontend/pages/common.py` — BROKEN (`load_fixture` lacks `utf-8-sig`, `ROUTE_ACCESS` incomplete for new routes)
- `frontend/pages/dashboards.py` — REAL
- `frontend/pages/admin.py` — BROKEN (UTF-8 BOM, missing `require_role` import -> 500 on all 4 routes)
- `frontend/pages/analytics.py` — BROKEN (UTF-8 BOM, missing `/api/analytics/leave`)
- `frontend/pages/attendance.py` — BROKEN (UTF-8 BOM, missing `require_role` import -> 500 on all 3 routes)
- `frontend/pages/cadets.py` — BROKEN (`cadets/{id}`, `academics`, `achievements`, `rank` crash with `FileNotFoundError` for valid/unknown IDs)
- `frontend/pages/camps.py` — BROKEN (`camps/{camp_id}` crashes for non-hardcoded template/fixture, missing `/register` & `/nominations` routes)
- `frontend/pages/guest.py` — BROKEN (UTF-8 BOM)
- `frontend/pages/leave.py` — BROKEN (UTF-8 BOM, missing `require_role` import -> 500 on all 3 routes)
- `frontend/pages/notices.py` — BROKEN (UTF-8 BOM, missing `require_role` import -> 500, excludes `PARENT` on `/notices`)
- `frontend/pages/parent.py` — BROKEN (`parent/child/{child_id}` & `sharing` crash with `FileNotFoundError`, missing `/admin/parent-access`)
- `frontend/pages/reports.py` — BROKEN (UTF-8 BOM, missing `require_role` import -> 500)
- `frontend/pages/achievements` (in `cadets.py`) — STUB
- `frontend/pages/certificates.py` — STUB
- `frontend/pages/events.py` — STUB
- `frontend/pages/exams.py` — STUB
- `frontend/pages/promotions.py` — STUB
- `frontend/pages/service.py` — STUB
- `frontend/pages/stores.py` — STUB
- `frontend/pages/training.py` — STUB (missing `/training/schedule` & `/training/syllabus`)
- `frontend/pages/welfare.py` — STUB

## Templates (`frontend/templates/`)
- `base.html` — BROKEN (role switcher missing `PARENT`)
- `dev_hub.html` — REAL (needs new routes & `PARENT` links)
- `dev_live.html` — REAL
- `auth/login.html`, `mfa_setup.html`, `mfa_verify.html`, `change_password.html` — REAL
- `errors/403.html`, `404.html`, `500.html` — REAL
- `dashboards/cadet.html`, `ano.html`, `co.html` — REAL
- `dashboards/cadet_leader.html` — BROKEN (mojibake `â€”` in title)
- `dashboards/juo.html` — BROKEN (check `{{ company.name }}` in chart subtitle)
- `components/navbar.html` — BROKEN (duplicate `</header>`, prints `None` rank for `PARENT`, Guest links `/notices` which returns 403)
- `components/sidebar.html` — BROKEN (prints empty/None rank badge when `user.rank` is `None`)
- `components/confirm_modal.html` — BROKEN (UTF-8 BOM + PowerShell `@"`/`"@` wrapper text & `''`)
- `components/data_table.html`, `drill_breadcrumb.html` — BROKEN (UTF-8 BOM)
- `components/bell.html`, `chart_card.html`, `empty_state.html`, `loading.html`, `presence_badge.html`, `stat_card.html`, `status_timeline.html`, `toast.html` — REAL
- `attendance/approval.html` — BROKEN (UTF-8 BOM, calls `render_status_timeline` without `entity_id` & `refresh_url`)
- `attendance/marking_sheet.html`, `review_list.html` — BROKEN (UTF-8 BOM)
- `attendance/history.html` — REAL
- `leave/detail.html` — BROKEN (UTF-8 BOM, calls `render_status_timeline` without `entity_id` & `refresh_url`)
- `leave/apply.html`, `queue.html` — BROKEN (UTF-8 BOM)
- `notices/create.html`, `inbox.html` — BROKEN (UTF-8 BOM)
- `admin/audit_log.html`, `csv_upload.html`, `roster.html`, `squad_board.html` — BROKEN (UTF-8 BOM)
- `reports/index.html`, `exam_resources/list.html`, `guest/home.html` — BROKEN (UTF-8 BOM)
- `cadets/academics.html`, `rank.html`, `roster.html`, `twin.html` — BROKEN (UTF-8 BOM; `academics.html` has blank secondary canvases & duplicate Chart.js CDN)
- `camps/index.html`, `camps/atc-2026-dehradun.html` — BROKEN (UTF-8 BOM; detail template is hardcoded to camp ID instead of reusable)
- `parent/dashboard.html`, `sharing.html` — BROKEN (UTF-8 BOM)
- `parent/consents.html` — BROKEN (UTF-8 BOM, imports nonexistent `render_empty_state` from `empty_state.html`)
- `fragments/dashboard_cards.html`, `presence.html`, `timeline.html` — REAL
- `fragments/analytics/drill_table.html`, `fragments/attendance/sheet_body.html`, `fragments/leave/queue.html`, `fragments/notices/list.html` — BROKEN (UTF-8 BOM)
- `achievements/list.html`, `certificates/index.html`, `events/index.html`, `exams/index.html`, `promotions/index.html`, `service/index.html`, `stores/index.html`, `training/index.html`, `welfare/index.html` — STUB (minimal placeholder; `training/index.html` has `?` mojibake)

## Fixtures (`frontend/fixtures/mock_context/`)
- `_shared.json` — BROKEN (double apostrophe `St. Xavier''s`, literal `2024`/`2023`/`2022`/`2021`/`2018` dates)
- `cadets/me.json`, `cadets/roster.json`, `cadets/usr-arjun-singh-2026-0142_academics.json`, `cadets/usr-kavya-singh-2025-0211_rank.json` — BROKEN (UTF-8 BOM, missing sibling cadet IDs)
- `camps/index.json`, `camps/atc-2026-dehradun.json` — BROKEN (UTF-8 BOM)
- `exam_resources/list.json` — BROKEN (UTF-8 BOM)
- `parent/dashboard.json`, `parent/consents_all.json`, `parent/sharing_usr-kavya-singh-2025-0211.json` — BROKEN (UTF-8 BOM, missing `sharing_usr-arjun-singh-2026-0142.json`)
- `achievements/list.json`, `certificates/index.json`, `events/index.json`, `exams/index.json`, `promotions/index.json`, `service/index.json`, `stores/index.json`, `training/index.json`, `welfare/index.json` — STUB (37 bytes placeholder)
- `dashboards/*.json`, `attendance/*.json`, `leave/*.json`, `notices/*.json`, `admin/*.json`, `auth/*.json`, `errors/*.json`, `guest/home.json`, `reports/index.json`, `dev_live.json` — REAL (need relative/non-2024/2025 dates check)

## Static & Tools
- `static/css/app.css`, `static/js/charts.js`, `presence.js`, `toast.js`, `ws.js` — REAL
- `static/js/dnd.js`, `scroll-cache.js` — BROKEN (UTF-8 BOM)
- `tools/check_all.py` — BROKEN (skips `_IncludedRouter`, uses invalid `Environment.nodes`, rejects `PARENT`, mojibake output)
- `tools/add_role_guards.py`, `fix_broken_guards.py`, `fix_encoding.py`, `visual_check.py` — BROKEN (UTF-8 BOM / mojibake)
