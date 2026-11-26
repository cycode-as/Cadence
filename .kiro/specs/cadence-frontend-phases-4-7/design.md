# Design Document

## Introduction

This document provides the technical design for completing the CADENCE (Cadet Accountability and Data ENgagement CEnter) frontend application Phases 4-7. The design builds upon the existing server-rendered architecture using FastAPI with Jinja2 templates, HTMX for progressive enhancement, Tailwind CSS with DaisyUI for styling, Chart.js for visualizations, and SortableJS for drag-and-drop.

The features covered include attendance workflow, leave management, notices system, exam resources, guest access, drill-down analytics, audit logging, reports generation, roster management, CSV import, squad board, and utility scripts.

All designs follow established patterns from Phases 1-3, emphasizing component reuse, RBAC-driven UI, progressive enhancement, and authentic Indian NCC context.

## System Architecture

### High-Level Architecture

```
┌─────────────────────────────────────────────────────────────┐
│                      Browser (Client)                        │
│  ┌────────────┐  ┌────────────┐  ┌──────────────────────┐  │
│  │  HTML/CSS  │  │   HTMX     │  │  JavaScript Utils    │  │
│  │  Jinja2    │  │  (AJAX)    │  │  ws.js, charts.js    │  │
│  │  DaisyUI   │  │            │  │  dnd.js, toast.js    │  │
│  └────────────┘  └────────────┘  └──────────────────────┘  │
│         │               │                     │              │
│         └───────────────┴─────────────────────┘              │
│                         │                                    │
│                   HTTP/WebSocket                             │
└─────────────────────────┼────────────────────────────────────┘
                          │
┌─────────────────────────┼────────────────────────────────────┐
│                   FastAPI Server                             │
│  ┌────────────────────────────────────────────────────────┐ │
│  │            Frontend Application                        │ │
│  │  pages/*.py (Routes) → Jinja2Templates →               │ │
│  │  templates/*.html → Mock Context (fixtures/*.json)     │ │
│  └────────────────────────────────────────────────────────┘ │
│  ┌────────────────────────────────────────────────────────┐ │
│  │            WebSocket Handler                           │ │
│  │  /ws endpoint → Event broadcast → Client refresh       │ │
│  └────────────────────────────────────────────────────────┘ │
└──────────────────────────────────────────────────────────────┘
```

### Request Flow Patterns

**1. Initial Page Load**
```
User → GET /attendance → pages/attendance.py → render_page()
  → Load fixtures/mock_context/attendance/marking.json
  → Render templates/attendance/marking.html
  → Inject base context (user, csrf_token, allowed_actions)
  → Return HTML with embedded data
```

**2. HTMX Fragment Refresh**
```
User action → hx-get="/fragments/attendance/table?date=..."
  → pages/attendance.py fragment route
  → Load filtered data from fixtures
  → Render templates/fragments/attendance/table.html
  → Return HTML fragment only (no layout)
  → HTMX swaps fragment into target element
```

**3. Form Submission**
```
User → Form submit → hx-post="/api/attendance/submit"
  → HTMX intercepts → Adds CSRF token from meta tag
  → pages/attendance.py POST handler
  → Validate data → Return success response
  → Trigger toast notification
  → Optional: Trigger WebSocket event for real-time updates
```

**4. WebSocket Real-Time Update**
```
Server event → WebSocket message {"event": "attendance.updated"}
  → ws.js receives message
  → Dispatches custom DOM event
  → HTMX hx-trigger="attendance.updated from:body"
  → Triggers fragment refresh automatically
```

## Component Architecture

### Component Hierarchy

```
base.html (Root Layout)
├── components/navbar.html (Top Navigation)
├── components/sidebar.html (Left Navigation)
├── main content area
│   ├── Feature Pages (attendance/, leave/, notices/, etc.)
│   │   ├── components/stat_card.html (Metrics Display)
│   │   ├── components/chart_card.html (Visualizations)
│   │   ├── components/data_table.html (Tabular Data) [NEW]
│   │   ├── components/status_timeline.html (Approval Chains)
│   │   ├── components/empty_state.html (No Data States)
│   │   ├── components/loading.html (Async Operations)
│   │   └── components/presence_badge.html (User Status)
│   └── Fragments (fragments/*)
│       └── HTMX-refreshable partials matching page sections
└── components/toast.html (Notifications)
```

### New Components to Develop

**1. Data Table Component (`templates/components/data_table.html`)**

Reusable sortable, paginated table for roster, audit logs, drill-down details.

```python
# Component Parameters
{
  "columns": [
    {"key": "name", "label": "Name", "sortable": True},
    {"key": "rank", "label": "Rank", "sortable": True}
  ],
  "data": [...],  # Array of row objects
  "total_pages": 5,
  "current_page": 1,
  "page_size": 50,
  "sort_column": "name",
  "sort_direction": "asc",
  "empty_message": "No records found",
  "enable_row_click": True,  # Navigate to detail on row click
  "row_click_url_template": "/roster/{id}"  # Template for row links
}
```

**2. Drill Breadcrumb Component (`templates/components/drill_breadcrumb.html`)**

Hierarchical navigation for analytics drill-down.

```python
# Component Parameters
{
  "breadcrumbs": [
    {"label": "Analytics", "url": "/analytics"},
    {"label": "Attendance", "url": "/analytics/attendance"},
    {"label": "Alpha Company", "url": None}  # Current level, no link
  ]
}
```


## File Structure

### New Files to Create

```
frontend/
├── pages/
│   ├── attendance.py           # Attendance marking, approval, history routes
│   ├── leave.py                # Leave application and approval routes
│   ├── notices.py              # Notice inbox, detail, creation routes
│   ├── exam_resources.py       # Certificate tabs and resource management
│   ├── guest.py                # Public home page and resources
│   ├── analytics.py            # Drill-down analytics and fragments
│   ├── audit_viewer.py         # Audit log viewing (CO only)
│   ├── reports.py              # Report generation and export
│   └── roster.py               # Roster search, detail, edit, CSV import, squad board
├── templates/
│   ├── attendance/
│   │   ├── marking.html        # Daily attendance marking form
│   │   ├── approval.html       # Pending attendance approval list
│   │   └── history.html        # Attendance history with filters
│   ├── leave/
│   │   ├── application.html    # Leave application form
│   │   ├── queue.html          # User's leave request queue
│   │   ├── detail.html         # Leave request detail with approval chain
│   │   └── approval.html       # Leave approval dashboard
│   ├── notices/
│   │   ├── inbox.html          # Notice list filtered by scope
│   │   ├── detail.html         # Full notice with attachments
│   │   └── create.html         # Notice creation form with scope selector
│   ├── exam_resources/
│   │   ├── tabs.html           # Three certificate tabs
│   │   └── manage.html         # Resource upload/delete for managers
│   ├── guest/
│   │   ├── home.html           # Public landing page
│   │   └── resources.html      # Public exam resources
│   ├── analytics/
│   │   ├── summary.html        # Summary charts dashboard
│   │   └── drilldown.html      # Detail view with table and breadcrumb
│   ├── audit/
│   │   └── viewer.html         # Audit log table with filters
│   ├── reports/
│   │   └── generator.html      # Report type selector, filters, preview
│   ├── roster/
│   │   ├── list.html           # Searchable sortable roster table
│   │   ├── detail.html         # Cadet profile with edit/move actions
│   │   ├── csv_upload.html     # Drag-drop CSV import
│   │   └── squad_board.html    # Drag-drop squad assignment board
│   ├── components/
│   │   ├── data_table.html     # Reusable table with sorting/pagination
│   │   └── drill_breadcrumb.html  # Hierarchical navigation breadcrumb
│   └── fragments/
│       ├── attendance/
│       │   ├── table.html      # Filtered attendance records
│       │   └── approval_list.html  # Pending approvals
│       ├── leave/
│       │   ├── queue_list.html # User's leave requests
│       │   └── approval_list.html  # Pending approvals
│       ├── notices/
│       │   └── list.html       # Filtered notices
│       ├── exam_resources/
│       │   └── certificate_tab.html  # Resource list for one certificate
│       ├── analytics/
│       │   └── drill_table.html  # Filtered drill-down table
│       ├── audit/
│       │   └── log_table.html  # Filtered audit logs
│       ├── roster/
│       │   ├── table.html      # Filtered roster
│       │   └── squad_column.html  # Single squad's cadets
│       └── reports/
│           └── preview.html    # Generated report content
├── static/
│   └── js/
│       ├── scroll-cache.js     # Scroll position preservation utility
│       └── dnd.js              # Drag-and-drop initialization helper
└── fixtures/
    └── mock_context/
        ├── attendance/
        │   ├── marking.json    # Attendance marking page data
        │   ├── approval.json   # Pending attendance records
        │   └── history.json    # Historical attendance records
        ├── leave/
        │   ├── application.json  # Leave form data
        │   ├── queue.json      # User's leave requests
        │   ├── detail.json     # Leave request detail
        │   └── approval.json   # Pending approvals
        ├── notices/
        │   ├── inbox.json      # User's notices
        │   ├── detail.json     # Single notice
        │   └── create.json     # Form data for creation
        ├── exam_resources/
        │   ├── a_certificate.json
        │   ├── b_certificate.json
        │   └── c_certificate.json
        ├── guest/
        │   ├── home.json       # Public notices
        │   └── resources.json  # Public exam resources
        ├── analytics/
        │   ├── summary.json    # Summary chart data
        │   └── drilldown.json  # Drill-down data
        ├── audit/
        │   └── logs.json       # Audit log entries
        ├── reports/
        │   ├── attendance_summary.json
        │   ├── leave_summary.json
        │   ├── strength.json
        │   └── performance.json
        └── roster/
            ├── list.json       # All cadets
            ├── detail.json     # Single cadet profile
            └── squad_board.json  # Squad assignments
```

## Data Models

### Attendance Record
```python
{
  "id": "att_001",
  "cadet_id": "cdt_001",
  "cadet_name": "Ravi Kumar",
  "rank": "CPL",
  "company": "Alpha Company",
  "platoon": "1st Platoon",
  "squad": "Squad 1",
  "date": "2024-01-15",
  "status": "PRESENT" | "ABSENT" | "LEAVE" | "LATE",
  "marked_by": "JUO Priya Sharma",
  "marked_at": "2024-01-15T09:30:00Z",
  "notes": "Arrived 15 minutes late",
  "is_anomaly": False,
  "anomaly_reason": null
}
```

### Leave Request
```python
{
  "id": "leave_001",
  "applicant_id": "cdt_002",
  "applicant_name": "Arjun Singh",
  "applicant_rank": "LCPL",
  "company": "Bravo Company",
  "platoon": "2nd Platoon",
  "squad": "Squad 3",
  "leave_type": "MEDICAL" | "CASUAL" | "EMERGENCY",
  "start_date": "2024-01-20",
  "end_date": "2024-01-22",
  "duration_days": 3,
  "reason": "Medical consultation",
  "status": "PENDING" | "APPROVED" | "REJECTED" | "CANCELLED",
  "submitted_at": "2024-01-15T10:00:00Z",
  "approval_chain": [
    {
      "level": 1,
      "approver_role": "JUO",
      "approver_name": "JUO Anjali Patel",
      "status": "APPROVED",
      "approved_at": "2024-01-15T14:00:00Z",
      "comments": "Approved for medical reasons"
    },
    {
      "level": 2,
      "approver_role": "ANO",
      "approver_name": "ANO Suresh Reddy",
      "status": "PENDING",
      "approved_at": null,
      "comments": null
    }
  ]
}
```

### Notice
```python
{
  "id": "notice_001",
  "title": "Republic Day Parade Rehearsal",
  "content": "All cadets must attend the rehearsal on 20th January...",
  "sender_id": "ano_001",
  "sender_name": "ANO Kavita Menon",
  "priority": "HIGH" | "MEDIUM" | "LOW",
  "scope": "ALL" | "COMPANY" | "PLATOON" | "SQUAD",
  "scope_id": "alpha_company" | null,
  "created_at": "2024-01-15T08:00:00Z",
  "is_read": False,
  "attachments": [
    {
      "filename": "parade_schedule.pdf",
      "size_bytes": 102400,
      "url": "/api/notices/001/attachments/1"
    }
  ]
}
```

### Exam Resource
```python
{
  "id": "res_001",
  "certificate_level": "A" | "B" | "C",
  "category": "STUDY_MATERIAL" | "PAST_PAPERS" | "SYLLABUS" | "REFERENCE",
  "title": "NCC A Certificate Syllabus 2024",
  "description": "Complete syllabus for A Certificate examination",
  "filename": "a_cert_syllabus_2024.pdf",
  "file_type": "PDF",
  "size_bytes": 524288,
  "uploaded_by": "ANO Rajesh Kumar",
  "uploaded_at": "2024-01-10T12:00:00Z",
  "download_url": "/api/exam-resources/001/download"
}
```

### Analytics Chart Data
```python
{
  "chart_type": "bar" | "line" | "pie" | "doughnut",
  "title": "Attendance Summary by Company",
  "labels": ["Alpha Co", "Bravo Co", "Charlie Co"],
  "datasets": [
    {
      "label": "Present",
      "data": [45, 38, 42],
      "backgroundColor": "#4A5D23"
    },
    {
      "label": "Absent",
      "data": [3, 5, 2],
      "backgroundColor": "#DC2626"
    }
  ],
  "drill_down": {
    "enabled": True,
    "level": "company",
    "next_level": "platoon",
    "entity_ids": ["alpha", "bravo", "charlie"]
  }
}
```

### Audit Log Entry
```python
{
  "id": "audit_001",
  "timestamp": "2024-01-15T10:30:00Z",
  "user_id": "ano_001",
  "user_name": "ANO Suresh Reddy",
  "action": "LEAVE_APPROVED" | "CADET_MOVED" | "NOTICE_CREATED" | ...,
  "entity_type": "LEAVE_REQUEST" | "CADET" | "NOTICE" | ...,
  "entity_id": "leave_001",
  "details": {
    "leave_id": "leave_001",
    "applicant": "Arjun Singh",
    "approval_level": 2,
    "comments": "Medical emergency verified"
  },
  "ip_address": "192.168.1.100"
}
```

### Roster Entry
```python
{
  "id": "cdt_001",
  "name": "Ravi Kumar",
  "rank": "CPL",
  "company": "Alpha Company",
  "platoon": "1st Platoon",
  "squad": "Squad 1",
  "enrollment_date": "2023-07-01",
  "status": "ACTIVE" | "INACTIVE" | "GRADUATED",
  "contact_number": "+91-9876543210",
  "email": "ravi.kumar@example.com",
  "address": "123 Main Street, Delhi",
  "emergency_contact": "Mrs. Sharma +91-9876543211",
  "medical_category": "A",
  "version": 5  # For optimistic locking
}
```

