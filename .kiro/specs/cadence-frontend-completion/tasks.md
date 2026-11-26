# Tasks

## Task 1: CSRF Header Configuration
Add HTMX configRequest handler to send X-CSRF-Token header from meta tag.
**Files:** static/js/csrf-setup.js (new), templates/base.html (add script tag)
**Done when:** All HTMX POST requests include X-CSRF-Token header visible in browser DevTools Network tab

## Task 2: Data Table Component
Create reusable sortable table macro with empty/loading states.
**Files:** templates/components/data_table.html (new)
**Done when:** Component renders with column headers, sortable, pagination, empty state

## Task 3: Drill Breadcrumb Component
Create breadcrumb navigation for drill-down (Battalion → Contingent → Company → Squad → Cadet).
**Files:** templates/components/drill_breadcrumb.html (new)
**Done when:** Breadcrumb renders levels with back-navigation links

## Task 4: Attendance Marking Sheet Page
Leader marks PRESENT/ABSENT/LATE/LEAVE with submit button (only if 'SUBMIT' in allowed_actions).
**Files:** templates/attendance/marking_sheet.html (new), fixtures/mock_context/attendance/marking_sheet.json (new), pages/attendance.py (new), templates/fragments/attendance/sheet_body.html (new)
**Done when:** /attendance/sheet/test-123 renders table with status dropdowns, submit button appears only if allowed

## Task 5: Attendance Approval Page
JUO/ANO review sheet with timeline, approve/return buttons per allowed_actions.
**Files:** templates/attendance/approval.html (new), fixtures/mock_context/attendance/approval.json (new), pages/attendance.py (update)
**Done when:** /attendance/sheet/test-456?view=approval shows timeline, approve/return buttons conditional on allowed_actions

## Task 6: Attendance Review List + History
Review queue page + personal attendance history with percentage chart.
**Files:** templates/attendance/review_list.html (new), templates/attendance/history.html (new), fixtures for both (new), pages/attendance.py (update)
**Done when:** /attendance/review shows pending sheets, /attendance/history shows % chart and past records

## Task 7: Leave Application Form
Cadet applies for leave with date range, reason, submit button.
**Files:** templates/leave/apply.html (new), fixtures/mock_context/leave/apply.json (new), pages/leave.py (new)
**Done when:** /leave/apply renders form with date pickers, reason textarea, submits via HTMX

## Task 8: Leave Queue + Detail Pages
Queue of pending leaves, detail page with timeline + approve/reject/forward/cancel buttons per allowed_actions.
**Files:** templates/leave/queue.html (new), templates/leave/detail.html (new), fixtures for both (new), pages/leave.py (update), templates/fragments/leave/queue.html (new)
**Done when:** /leave shows queue, /leave/test-789 shows timeline with conditional action buttons

## Task 9: Notices Inbox + Create
Inbox with unread badge, create form with scope selector (ANO/CO only).
**Files:** templates/notices/inbox.html (new), templates/notices/create.html (new), fixtures for both (new), pages/notices.py (new), templates/fragments/notices/list.html (new)
**Done when:** /notices shows list with unread count, /notices/new shows scope dropdown (Battalion/Contingent/Company/Squad)

## Task 10: Exam Resources Page
Tabs for A/B/C certificates, ANO/CO see add/edit/delete buttons per can_manage flag.
**Files:** templates/exam_resources/list.html (new), fixtures/mock_context/exam_resources/list.json (new), pages/exam_resources.py (new)
**Done when:** /exam-resources shows 3 tabs, management buttons appear only if can_manage=true in mock

## Task 11: Guest Home Page
Public page with notices + exam resources, no auth required.
**Files:** templates/guest/home.html (new), fixtures/mock_context/guest/home.json (new), pages/guest.py (new)
**Done when:** / (root) renders public notices and exam links without login

## Task 12: Analytics Endpoints + Drill-Down
Chart data API, drill-table fragment, Chart.js click handler.
**Files:** pages/analytics.py (new), templates/fragments/analytics/drill_table.html (new), static/js/drill-charts.js (new)
**Done when:** /api/analytics/attendance returns JSON, clicking chart bar fetches drill-table, breadcrumb updates

## Task 13: Audit Log Viewer
Paginated audit log with date/actor/entity filters.
**Files:** templates/admin/audit_log.html (new), fixtures/mock_context/admin/audit_log.json (new), pages/audit_viewer.py (new)
**Done when:** /admin/audit shows paginated log with filter form, cursor-based next page

## Task 14: Reports Page
Filter form (date range, level, format), download links for CSV/JSON.
**Files:** templates/reports/index.html (new), fixtures/mock_context/reports/index.json (new), pages/reports.py (new)
**Done when:** /reports shows filters, download buttons trigger /api/reports/attendance?format=csv

## Task 15: Roster Management
Searchable cadet table with edit/move actions.
**Files:** templates/admin/roster.html (new), fixtures/mock_context/admin/roster.json (new), pages/roster.py (new)
**Done when:** /admin/roster shows data_table with search, edit/move buttons per allowed_actions

## Task 16: CSV Upload Page
Drag-drop CSV upload with error display table.
**Files:** templates/admin/csv_upload.html (new), fixtures/mock_context/admin/csv_upload.json (new), pages/roster.py (update)
**Done when:** /admin/import shows dropzone, upload result shows imported count + errors table

## Task 17: Squad Board Drag-Drop
Drag cadets between squads using SortableJS, dnd.js helper.
**Files:** templates/admin/squad_board.html (new), fixtures/mock_context/admin/squad_board.json (new), pages/roster.py (update), static/js/dnd.js (new)
**Done when:** /admin/squads shows columns per squad, cadets draggable, POST /api/cadets/{id}/move on drop

## Task 18: Scroll Cache Utility
Save/restore scroll position on back navigation.
**Files:** static/js/scroll-cache.js (new), templates/base.html (add script tag)
**Done when:** Navigate to /attendance/history, scroll down, click detail link, back button restores scroll position

## Task 19: Realistic Indian Mock Data
Replace placeholder names/ranks with Indian context in ALL fixtures.
**Files:** fixtures/mock_context/**/*.json (update all)
**Done when:** All fixtures use Indian names (Ravi Kumar, Priya Sharma), NCC ranks (Sgt, Cpl, LCpl), Alpha/Bravo/Charlie companies

## Task 20: Empty/Loading/Error States
Add to all pages using existing empty_state.html and loading.html components.
**Files:** templates/*/*.html (update all new pages)
**Done when:** Every list page shows empty state when no data, loading spinner on HTMX requests

## Task 21: Accessibility Labels
Add aria-label to all icon buttons, badges, charts.
**Files:** templates/components/*.html (update), templates/*/*.html (update new pages)
**Done when:** Screen reader announces button purpose on focus (test with Tab key)

## Task 22: Dark Mode + Responsive Verification
Verify CSS variables work in dark theme, test mobile breakpoints.
**Files:** static/css/app.css (verify), templates/*/*.html (verify breakpoints)
**Done when:** Toggle dark mode in browser, all pages readable; resize to 375px width, no horizontal scroll
