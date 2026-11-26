# Design

## Architecture
- Pages: Thin FastAPI routers in pages/*.py
- Templates: Jinja2 in templates/{feature}/*.html extending base.html
- Fragments: HTMX partials in templates/fragments/{feature}/*.html
- Components: Reusable macros in templates/components/*.html
- Fixtures: Mock JSON in fixtures/mock_context/{feature}/*.json
- Static: JS utilities in static/js/*.js

## Component Reuse
All pages use: stat_card, chart_card, status_timeline, empty_state, loading, presence_badge, new data_table

## HTMX Pattern
WebSocket events trigger fragment refresh via hx-trigger="wsEventName from:body" hx-get="/fragments/..."

## Analytics
Chart.js click → update breadcrumb → fetch drill-table → render new chart for next level (Battalion → Contingent → Company → Squad → Cadet)
