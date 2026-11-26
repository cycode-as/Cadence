# CADENCE Frontend Completion

Complete remaining frontend pages and features for CADENCE NCC management platform (Phases 4-7).

## Scope
- Attendance workflow (marking, approval, review, history)
- Leave management (apply, queue, detail)
- Notices (inbox, create)
- Exam resources + Guest home
- Drill-down analytics with Chart.js
- Audit log viewer + Reports
- Roster management + CSV upload
- Squad board drag-drop
- Utilities: scroll-cache.js, dnd.js, data_table component, CSRF fix
- Quality: empty/error/loading states, aria-labels, realistic Indian mock data

## Technology
Python 3.12 + FastAPI + Jinja2, HTMX 2.0.4, Tailwind CSS + DaisyUI, Chart.js, SortableJS

## Constraints
- Work ONLY in frontend/ folder on frontend branch
- Reuse existing components (stat_card, chart_card, status_timeline, empty_state, loading, presence_badge)
- Server-rendered pages extending base.html
- Mock fixtures work alongside real backend
- RBAC via allowed_actions[] from server
