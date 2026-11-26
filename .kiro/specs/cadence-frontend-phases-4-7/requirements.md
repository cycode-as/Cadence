# Requirements Document

## Introduction

This document specifies the requirements for completing the CADENCE (Cadet Accountability and Data ENgagement CEnter) frontend application Phases 4-7. CADENCE is a server-rendered web application for managing NCC cadet data, attendance, leave, examinations, and analytics across five role-based dashboards (Cadet, Cadet Leader, Junior Under Officer, Administrative and National Officer, Commanding Officer).

The system uses Python FastAPI with Jinja2 templates, HTMX for progressive enhancement, Tailwind CSS with DaisyUI for styling, Chart.js for data visualization, and SortableJS for drag-and-drop functionality. All features operate within a simplified validation model with realistic Indian military context (names, ranks, companies, squads).

## Glossary

- **Frontend_Application**: The client-side web interface served by the FastAPI application in the frontend folder
- **User**: Any authenticated person accessing the CADENCE system with an assigned role
- **Cadet**: An NCC trainee with basic data viewing permissions
- **Cadet_Leader**: A cadet with leadership responsibilities and limited management permissions
- **JUO**: Junior Under Officer, a cadet officer with squad-level management permissions
- **ANO**: Administrative and National Officer, a staff member with full management permissions except officer duties
- **CO**: Commanding Officer, the highest authority with all system permissions
- **Role**: A permission level assigned to a User determining their allowed actions
- **RBAC**: Role-Based Access Control system enforcing permissions via allowed_actions array
- **Mock_Context**: JSON fixture files in fixtures/mock_context/ providing test data for development
- **Dashboard**: A role-specific home page displaying relevant data and navigation
- **Attendance_Record**: A daily presence status (Present, Absent, Leave, Late) for a cadet
- **Leave_Request**: A formal application for authorized absence with approval workflow
- **Notice**: A broadcast message with defined scope (Company, Platoon, Squad, All)
- **Exam_Resource**: A certificate-related file (A, B, or C certificate) for exam preparation
- **Analytics**: Interactive data visualizations with drill-down capability via chart clicks
- **Drill_Down**: Navigation from summary chart to detailed view via click interaction
- **Breadcrumb**: Navigation component showing current location in drill-down hierarchy
- **Fragment**: An HTML partial rendered by HTMX for dynamic content updates
- **Component**: A reusable Jinja2 template in templates/components/
- **Stat_Card**: A component displaying a metric with label, value, optional icon and trend
- **Chart_Card**: A component wrapping a Chart.js visualization with title and description
- **Status_Timeline**: A component displaying chronological events with status indicators
- **Empty_State**: A component shown when no data exists with helpful messaging
- **Loading_State**: A component displayed during asynchronous operations
- **Presence_Badge**: A component showing real-time online/offline status
- **Audit_Log**: A timestamped record of system actions for accountability
- **Report**: An exportable data summary with configurable filters
- **Roster**: The complete list of cadets with their assignments and details
- **Squad_Board**: A drag-and-drop interface for managing cadet squad assignments
- **CSV_Upload**: A bulk data import feature accepting comma-separated value files
- **CSRF_Token**: Cross-Site Request Forgery protection token required for state-changing operations
- **WebSocket**: A persistent connection for real-time updates triggering fragment refreshes
- **HTMX**: A library enabling AJAX, CSS Transitions, WebSockets and Server Sent Events directly in HTML
- **Chart.js**: A JavaScript charting library for creating interactive data visualizations
- **SortableJS**: A JavaScript library enabling drag-and-drop reordering and moving
- **Tailwind_CSS**: A utility-first CSS framework for styling
- **DaisyUI**: A Tailwind CSS component library providing prebuilt UI patterns
- **Guest_User**: An unauthenticated visitor with read-only access to public content
- **Approval_Chain**: The sequence of approvers for a leave request based on organizational hierarchy
- **Validation**: Client-side form checking with simplified rules accepting varied input formats
- **Dark_Mode**: An alternative color scheme reducing eye strain in low-light conditions
- **Responsive_Design**: Layout adaptation ensuring usability across desktop, tablet, and mobile devices
- **Accessibility**: Conformance to WCAG standards ensuring usability for people with disabilities
- **Indian_Context**: Use of authentic Indian names, military ranks, company names, and squad structures

## Requirements

### Requirement 1: Attendance Workflow

**User Story:** As a JUO, ANO, or CO, I want to manage daily attendance marking, approval, and review, so that accurate presence records are maintained.

#### Acceptance Criteria

1. WHEN a User with attendance marking permissions navigates to the attendance page, THE Frontend_Application SHALL display a date selector defaulting to current date, a company/platoon/squad filter, and a cadet list with radio buttons for Present/Absent/Leave/Late status
2. WHEN a User marks attendance statuses and clicks submit, THE Frontend_Application SHALL send the form data with CSRF_Token and display a success toast notification
3. WHEN an ANO or CO navigates to attendance approval page, THE Frontend_Application SHALL display pending attendance records grouped by date with approve/reject actions
4. WHEN a User with review permissions navigates to attendance history, THE Frontend_Application SHALL display a date range filter, unit filter, and paginated attendance records with export option
5. WHERE no attendance records exist for selected filters, THE Frontend_Application SHALL display the Empty_State component with message "No attendance records found"
6. WHILE attendance data is loading, THE Frontend_Application SHALL display the Loading_State component
7. WHEN attendance data includes anomalies, THE Frontend_Application SHALL highlight records with visual indicators and explanatory tooltips
8. THE Frontend_Application SHALL validate date inputs accepting DD/MM/YYYY, DD-MM-YYYY, and YYYY-MM-DD formats
9. WHEN a User submits an attendance form without CSRF_Token, THE Frontend_Application SHALL add the token from meta tag to request headers

### Requirement 2: Leave Application Workflow

**User Story:** As a Cadet, I want to apply for leave and track its approval status, so that I can request authorized absences following proper procedures.

#### Acceptance Criteria

1. WHEN a Cadet navigates to the leave application page, THE Frontend_Application SHALL display a form with fields for start date, end date, leave type dropdown, and reason textarea
2. WHEN a Cadet submits a leave application, THE Frontend_Application SHALL validate date range, send form data with CSRF_Token, and display success confirmation
3. THE Frontend_Application SHALL validate leave dates accepting DD/MM/YYYY, DD-MM-YYYY, and YYYY-MM-DD formats with simplified range checking
4. WHEN a Cadet views their leave queue, THE Frontend_Application SHALL display submitted applications with status badges (Pending, Approved, Rejected) and submission timestamps
5. WHEN a User clicks a leave request in the queue, THE Frontend_Application SHALL navigate to a detail page showing full request information and Approval_Chain with status indicators
6. WHERE a leave request has multiple approvers, THE Frontend_Application SHALL display the Status_Timeline component showing each approval stage
7. WHEN an approver views pending leave requests, THE Frontend_Application SHALL display filterable list with approve/reject buttons based on RBAC allowed_actions
8. WHERE no leave requests exist, THE Frontend_Application SHALL display Empty_State component with message "No leave requests found"

### Requirement 3: Leave Management and Approval

**User Story:** As a JUO, ANO, or CO, I want to review and approve leave requests in my authority, so that leave is granted through proper chain of command.

#### Acceptance Criteria

1. WHEN a User with approval permissions navigates to leave approval page, THE Frontend_Application SHALL display pending requests filtered by their approval level
2. WHEN an approver clicks approve or reject, THE Frontend_Application SHALL submit the decision with CSRF_Token and optional comment
3. THE Frontend_Application SHALL display Approval_Chain status with visual indicators showing completed, current, and pending approval stages
4. WHEN a leave request is fully approved, THE Frontend_Application SHALL update status badge to "Approved" with green styling
5. WHEN a leave request is rejected at any stage, THE Frontend_Application SHALL update status badge to "Rejected" with red styling and display rejection reason
6. WHERE a User lacks approval permissions, THE Frontend_Application SHALL hide approve/reject buttons per RBAC allowed_actions array
7. WHEN viewing leave detail, THE Frontend_Application SHALL display applicant details, dates, reason, and complete Approval_Chain timeline
8. WHILE leave approval is processing, THE Frontend_Application SHALL display Loading_State component during submission

### Requirement 4: Notices System - Viewing and Inbox

**User Story:** As a User, I want to view notices relevant to my unit, so that I stay informed of important announcements.

#### Acceptance Criteria

1. WHEN a User navigates to their Dashboard, THE Frontend_Application SHALL display recent notices in a notices widget using Stat_Card or custom notice card
2. WHEN a User navigates to the notices inbox page, THE Frontend_Application SHALL display notices filtered by their assigned scope (Company, Platoon, Squad, All)
3. THE Frontend_Application SHALL display each notice with title, sender name, timestamp, priority badge, and read/unread indicator
4. WHEN a User clicks a notice, THE Frontend_Application SHALL navigate to notice detail page showing full content and attachments list
5. WHERE no notices match the User's scope, THE Frontend_Application SHALL display Empty_State component with message "No notices available"
6. THE Frontend_Application SHALL sort notices by priority (High, Medium, Low) then timestamp in descending order
7. WHEN a notice has not been viewed, THE Frontend_Application SHALL display a visual unread indicator (badge or bold text)
8. WHERE a notice includes attachments, THE Frontend_Application SHALL display download links with file names and sizes

### Requirement 5: Notices System - Creation and Management

**User Story:** As an ANO or CO, I want to create and send notices with defined scope, so that I can communicate effectively with specific units.

#### Acceptance Criteria

1. WHEN a User with notice creation permissions navigates to create notice page, THE Frontend_Application SHALL display a form with title, content textarea, priority dropdown, and scope selector
2. THE Frontend_Application SHALL populate scope selector with options: All, Company (with dropdown), Platoon (with dropdown), Squad (with dropdown)
3. WHEN scope Company is selected, THE Frontend_Application SHALL display company selection dropdown with realistic Indian company names
4. WHEN scope Platoon is selected, THE Frontend_Application SHALL display cascading company and platoon dropdowns
5. WHEN scope Squad is selected, THE Frontend_Application SHALL display cascading company, platoon, and squad dropdowns
6. WHEN a User submits a notice, THE Frontend_Application SHALL validate required fields, send form data with CSRF_Token, and display success confirmation
7. WHERE a User lacks notice creation permission, THE Frontend_Application SHALL hide the create notice navigation link per RBAC allowed_actions
8. WHEN a notice is successfully created, THE Frontend_Application SHALL redirect to notices inbox with success toast notification

### Requirement 6: Exam Resources - Certificate Tabs

**User Story:** As a Cadet, I want to access exam preparation materials organized by certificate level, so that I can study for my upcoming examinations.

#### Acceptance Criteria

1. WHEN a User navigates to exam resources page, THE Frontend_Application SHALL display three tabs labeled "A Certificate", "B Certificate", and "C Certificate"
2. WHEN a User clicks a certificate tab, THE Frontend_Application SHALL display resources for that certificate level without page reload using HTMX
3. THE Frontend_Application SHALL display each resource with title, description, file type icon, file size, and download button
4. WHERE no resources exist for a certificate level, THE Frontend_Application SHALL display Empty_State component with message "No resources available for this certificate"
5. WHILE resources are loading, THE Frontend_Application SHALL display Loading_State component in the tab content area
6. THE Frontend_Application SHALL organize resources by category (Study Material, Past Papers, Syllabus, Reference) with section headers
7. WHEN a User clicks a download button, THE Frontend_Application SHALL initiate file download with original filename preserved
8. THE Frontend_Application SHALL persist selected tab across page navigation using URL hash or query parameter

### Requirement 7: Exam Resources - Management

**User Story:** As an ANO or CO, I want to upload and manage exam resources, so that cadets have access to current preparation materials.

#### Acceptance Criteria

1. WHEN a User with resource management permissions views exam resources, THE Frontend_Application SHALL display an "Add Resource" button per RBAC allowed_actions
2. WHEN an ANO or CO clicks "Add Resource", THE Frontend_Application SHALL display a modal with certificate dropdown, category dropdown, title input, description textarea, and file upload field
3. WHEN a manager uploads a resource, THE Frontend_Application SHALL validate file type (PDF, DOC, DOCX, PPT, PPTX), send form data with CSRF_Token, and show success toast
4. THE Frontend_Application SHALL display delete button on each resource for users with management permissions
5. WHEN a manager clicks delete, THE Frontend_Application SHALL show confirmation dialog before sending delete request with CSRF_Token
6. WHERE a User lacks management permissions, THE Frontend_Application SHALL hide all add/edit/delete buttons per RBAC allowed_actions
7. THE Frontend_Application SHALL display file size limits (maximum 10MB) in the upload form
8. IF file upload exceeds size limit, THEN THE Frontend_Application SHALL display validation error message before form submission

### Requirement 8: Guest Home Page

**User Story:** As a Guest_User, I want to view public notices and exam links without authentication, so that I can access basic information.

#### Acceptance Criteria

1. WHEN a Guest_User navigates to the root URL, THE Frontend_Application SHALL display a public home page without requiring authentication
2. THE Frontend_Application SHALL display public notices (scope: All) with title, date, and content preview on the guest home page
3. THE Frontend_Application SHALL display navigation links to exam resources page on the guest home page
4. WHERE public notices exist, THE Frontend_Application SHALL display the most recent 5 notices in reverse chronological order
5. WHERE no public notices exist, THE Frontend_Application SHALL display Empty_State component with message "No public announcements at this time"
6. THE Frontend_Application SHALL display a "Login" button in the navigation bar for Guest_Users
7. WHEN a Guest_User clicks exam resources link, THE Frontend_Application SHALL navigate to a public exam resources page with download links
8. THE Frontend_Application SHALL apply responsive design to guest home page ensuring mobile usability

### Requirement 9: Drill-Down Analytics - Summary Charts

**User Story:** As a CO or ANO, I want to view high-level analytics charts that I can click to explore details, so that I can understand data patterns and investigate specifics.

#### Acceptance Criteria

1. WHEN a CO or ANO navigates to analytics page, THE Frontend_Application SHALL display summary charts using Chart_Card component with Chart.js visualizations
2. THE Frontend_Application SHALL display attendance summary chart showing Present/Absent/Leave/Late percentages across all units
3. THE Frontend_Application SHALL display leave requests trend chart showing request volume over the past 30 days
4. THE Frontend_Application SHALL display company comparison chart showing key metrics across all companies
5. WHEN a User clicks a chart segment or bar, THE Frontend_Application SHALL navigate to a drill-down view filtered to that data subset
6. THE Frontend_Application SHALL configure Chart.js with onClick handlers capturing clicked data point details (label, value, dataset)
7. WHERE chart data is unavailable, THE Frontend_Application SHALL display Empty_State component with message "No analytics data available"
8. WHILE chart data is loading, THE Frontend_Application SHALL display Loading_State component in each Chart_Card

### Requirement 10: Drill-Down Analytics - Detail Views and Navigation

**User Story:** As a CO or ANO, I want to drill down from summary charts to detailed tables and navigate back, so that I can explore data hierarchically.

#### Acceptance Criteria

1. WHEN a User clicks a chart element, THE Frontend_Application SHALL navigate to detail page with URL parameters encoding filter context (company, date, status)
2. THE Frontend_Application SHALL display Breadcrumb navigation showing path from analytics home to current drill-down level
3. WHEN a User views drill-down detail, THE Frontend_Application SHALL display a data table Fragment with filtered records matching clicked chart segment
4. THE Frontend_Application SHALL enable further drill-down by displaying clickable rows or secondary charts in detail view
5. WHEN a User clicks a Breadcrumb segment, THE Frontend_Application SHALL navigate to that hierarchy level preserving parent filters
6. THE Frontend_Application SHALL display drill-down data using reusable data_table.html component with sortable columns
7. WHERE drill-down data exceeds 50 rows, THE Frontend_Application SHALL implement pagination with page size selector (25, 50, 100)
8. THE Frontend_Application SHALL maintain drill-down state in URL parameters enabling bookmark and share of filtered views

### Requirement 11: Drill-Down Analytics - Interactive Features

**User Story:** As a CO or ANO, I want to interact with drill-down views using filters and exports, so that I can customize my analysis.

#### Acceptance Criteria

1. WHEN a User views a drill-down detail page, THE Frontend_Application SHALL display filter controls for date range, unit, and status
2. WHEN a User changes drill-down filters, THE Frontend_Application SHALL update the data table Fragment via HTMX without full page reload
3. THE Frontend_Application SHALL display export buttons for CSV and JSON formats on drill-down pages
4. WHEN a User clicks export, THE Frontend_Application SHALL generate a download with filtered data in selected format
5. THE Frontend_Application SHALL display record count badge showing total and filtered record counts
6. WHERE drill-down filters produce no results, THE Frontend_Application SHALL display Empty_State component with message "No data matches selected filters"
7. THE Frontend_Application SHALL preserve scroll position when navigating between drill-down levels using scroll-cache.js utility
8. THE Frontend_Application SHALL apply consistent Chart.js styling (colors, fonts, tooltips) across all analytics visualizations

### Requirement 12: Audit Log Viewer

**User Story:** As a CO, I want to view paginated audit logs with filters, so that I can track system actions for accountability.

#### Acceptance Criteria

1. WHEN a CO navigates to audit log page, THE Frontend_Application SHALL display a paginated table of Audit_Log entries with timestamp, user, action, and details columns
2. THE Frontend_Application SHALL display filter controls for date range, user dropdown, and action type dropdown
3. WHEN a CO applies filters, THE Frontend_Application SHALL update the audit log table Fragment via HTMX request
4. THE Frontend_Application SHALL implement pagination with previous/next buttons and page number display
5. WHERE audit logs exceed 50 entries, THE Frontend_Application SHALL display page size selector (25, 50, 100, 200)
6. WHEN a CO clicks an audit log entry, THE Frontend_Application SHALL expand row to show full action details in JSON format
7. WHERE no audit logs match filters, THE Frontend_Application SHALL display Empty_State component with message "No audit logs found"
8. WHERE a User lacks CO role, THE Frontend_Application SHALL return 403 error page when accessing audit log URL

### Requirement 13: Reports Generation

**User Story:** As an ANO or CO, I want to generate reports with customizable filters and export options, so that I can produce formatted data summaries.

#### Acceptance Criteria

1. WHEN an ANO or CO navigates to reports page, THE Frontend_Application SHALL display report type selector with options: Attendance Summary, Leave Summary, Strength Report, Performance Report
2. WHEN a User selects a report type, THE Frontend_Application SHALL display relevant filter controls (date range, unit level, grouping options)
3. THE Frontend_Application SHALL validate date range inputs accepting DD/MM/YYYY, DD-MM-YYYY, and YYYY-MM-DD formats
4. WHEN a User clicks "Generate Report", THE Frontend_Application SHALL display report preview using reusable components (Stat_Card, data_table.html)
5. THE Frontend_Application SHALL display export buttons for CSV and JSON formats below report preview
6. WHEN a User clicks export, THE Frontend_Application SHALL generate download with report data in selected format with descriptive filename including timestamp
7. WHERE report generation fails, THE Frontend_Application SHALL display error message with retry option
8. WHILE report is generating, THE Frontend_Application SHALL display Loading_State component with progress indicator

### Requirement 14: Roster Management - Search and Display

**User Story:** As an ANO or CO, I want to search and view the complete cadet roster, so that I can access cadet information efficiently.

#### Acceptance Criteria

1. WHEN an ANO or CO navigates to roster page, THE Frontend_Application SHALL display a searchable, sortable table of all cadets using data_table.html component
2. THE Frontend_Application SHALL display cadet columns: Name, Rank, Company, Platoon, Squad, Enrollment Date, Status
3. THE Frontend_Application SHALL implement real-time search filtering by name, rank, company, platoon, or squad as User types
4. THE Frontend_Application SHALL enable column sorting by clicking column headers with ascending/descending indicators
5. WHERE roster exceeds 50 cadets, THE Frontend_Application SHALL implement pagination with page size selector
6. WHEN a User clicks a cadet row, THE Frontend_Application SHALL navigate to cadet detail page showing complete profile information
7. THE Frontend_Application SHALL display filter dropdowns for Company, Platoon, Squad, Rank, and Status with multi-select capability
8. WHERE no cadets match search or filters, THE Frontend_Application SHALL display Empty_State component with message "No cadets found"

### Requirement 15: Roster Management - Edit and Move

**User Story:** As an ANO or CO, I want to edit cadet details and move cadets between units, so that I can maintain accurate roster information.

#### Acceptance Criteria

1. WHEN an ANO or CO views cadet detail page, THE Frontend_Application SHALL display an "Edit" button per RBAC allowed_actions
2. WHEN a manager clicks "Edit", THE Frontend_Application SHALL display inline edit form or modal with cadet detail fields pre-populated
3. THE Frontend_Application SHALL validate required fields (Name, Rank, Company, Platoon, Squad) with simplified validation accepting varied formats
4. WHEN a manager submits edits, THE Frontend_Application SHALL send form data with CSRF_Token and display success toast
5. THE Frontend_Application SHALL include "Move Cadet" button displaying modal with target Company, Platoon, Squad dropdowns
6. WHEN a manager moves a cadet, THE Frontend_Application SHALL update cadet assignments, create Audit_Log entry, and refresh roster view
7. WHERE a User lacks roster management permissions, THE Frontend_Application SHALL hide edit and move buttons per RBAC allowed_actions
8. THE Frontend_Application SHALL display confirmation dialog before saving cadet moves to prevent accidental changes

### Requirement 16: CSV Upload for Bulk Data Import

**User Story:** As an ANO or CO, I want to upload CSV files to import bulk cadet data, so that I can efficiently update multiple records.

#### Acceptance Criteria

1. WHEN an ANO or CO navigates to CSV upload page, THE Frontend_Application SHALL display a drag-and-drop zone and file browser button
2. THE Frontend_Application SHALL accept CSV files with maximum size 5MB and display file size validation errors
3. WHEN a User drags a CSV file over the drop zone, THE Frontend_Application SHALL highlight the zone with visual feedback
4. WHEN a User drops or selects a CSV file, THE Frontend_Application SHALL display file name, size, and "Upload" button
5. WHEN a User clicks "Upload", THE Frontend_Application SHALL send file with CSRF_Token using multipart/form-data encoding
6. WHERE CSV contains validation errors, THE Frontend_Application SHALL display error list with row numbers and specific error messages
7. WHERE CSV upload succeeds, THE Frontend_Application SHALL display success message with count of imported records
8. THE Frontend_Application SHALL provide CSV template download link with example data showing expected format and Indian_Context names

### Requirement 17: Squad Board Drag-and-Drop Interface

**User Story:** As a JUO, ANO, or CO, I want to drag and drop cadets between squads visually, so that I can reorganize squad assignments intuitively.

#### Acceptance Criteria

1. WHEN a User with squad management permissions navigates to squad board, THE Frontend_Application SHALL display columns for each squad within selected platoon
2. THE Frontend_Application SHALL display cadet cards within each squad column showing name, rank, and Presence_Badge
3. THE Frontend_Application SHALL initialize SortableJS on squad columns enabling drag-and-drop of cadet cards between columns
4. WHEN a User drags a cadet card to different squad column, THE Frontend_Application SHALL visually move the card with animation
5. WHEN a User drops a cadet card in new squad, THE Frontend_Application SHALL send update request with CSRF_Token to persist change
6. THE Frontend_Application SHALL display confirmation toast after successful squad assignment update
7. WHERE squad move fails, THE Frontend_Application SHALL revert card to original position and display error toast
8. THE Frontend_Application SHALL display company and platoon selector above squad board to filter displayed squads

### Requirement 18: Squad Board Features and Quality

**User Story:** As a JUO, ANO, or CO, I want squad board to include filters, search, and responsive behavior, so that I can manage squads effectively on any device.

#### Acceptance Criteria

1. THE Frontend_Application SHALL implement search filter above squad board updating visible cadet cards in real-time as User types
2. THE Frontend_Application SHALL display cadet count badge on each squad column header
3. WHERE a squad has no assigned cadets, THE Frontend_Application SHALL display Empty_State component in column with message "No cadets in this squad"
4. THE Frontend_Application SHALL apply responsive design to squad board stacking columns vertically on mobile devices below 768px width
5. WHILE squad board is loading, THE Frontend_Application SHALL display Loading_State component with skeleton cards
6. THE Frontend_Application SHALL create Audit_Log entry for each squad assignment change recording user, timestamp, cadet, old squad, and new squad
7. WHERE a User lacks squad management permissions, THE Frontend_Application SHALL display read-only squad board with drag-and-drop disabled
8. THE Frontend_Application SHALL apply SortableJS ghost class during drag operation showing semi-transparent card preview

### Requirement 19: Utility Scripts - Scroll Cache

**User Story:** As a User, I want the application to remember my scroll position when navigating back, so that I can resume reading where I left off.

#### Acceptance Criteria

1. THE Frontend_Application SHALL include scroll-cache.js utility script in base.html template
2. WHEN a User scrolls on a page, THE Frontend_Application SHALL store scroll position in sessionStorage keyed by URL path
3. WHEN a User navigates back to a previously visited page, THE Frontend_Application SHALL restore scroll position from sessionStorage
4. THE Frontend_Application SHALL apply scroll restoration after page load and DOM ready to prevent scroll jump
5. WHERE no cached scroll position exists, THE Frontend_Application SHALL default to top of page (scroll position 0)
6. THE Frontend_Application SHALL clear scroll cache when User logs out to prevent cross-session leakage
7. THE Frontend_Application SHALL throttle scroll position updates to maximum once per 100 milliseconds for performance
8. THE Frontend_Application SHALL apply scroll cache to all dashboard, list, and detail pages excluding modals and popups

### Requirement 20: Utility Scripts - Drag and Drop Helper

**User Story:** As a developer maintaining the application, I want a reusable drag-and-drop initialization module, so that I can consistently enable DnD across features.

#### Acceptance Criteria

1. THE Frontend_Application SHALL include dnd.js utility script providing initializeSortable function
2. THE initializeSortable function SHALL accept configuration object with container selector, item selector, and onDrop callback
3. THE initializeSortable function SHALL initialize SortableJS with consistent animation settings (150ms duration, smooth easing)
4. THE initializeSortable function SHALL attach drag start, drag end, and drop event handlers calling provided callbacks
5. THE initializeSortable function SHALL apply consistent ghost class and chosen class styles during drag operations
6. THE Frontend_Application SHALL use dnd.js for squad board, roster reordering, and any future drag-and-drop features
7. THE dnd.js module SHALL validate required configuration parameters and log error if missing
8. THE dnd.js module SHALL prevent drag operations during Loading_State by checking for loading class on container

### Requirement 21: Reusable Data Table Component

**User Story:** As a developer, I want a reusable data table component, so that I can consistently display tabular data with sorting and pagination.

#### Acceptance Criteria

1. THE Frontend_Application SHALL create data_table.html component in templates/components/ accepting data array, columns configuration, and pagination settings
2. THE data_table.html component SHALL render table with column headers, sortable indicators, and data rows
3. THE data_table.html component SHALL implement HTMX-powered sorting sending sort column and direction to server endpoint
4. THE data_table.html component SHALL display pagination controls with previous, next, and page number buttons when total_pages exceeds 1
5. THE data_table.html component SHALL accept optional empty_message parameter displaying Empty_State component when data array is empty
6. THE data_table.html component SHALL apply alternating row colors (zebra striping) for readability using DaisyUI table-zebra class
7. THE data_table.html component SHALL include responsive design wrapping table in horizontal scroll container on mobile devices
8. THE Frontend_Application SHALL use data_table.html component for roster, audit logs, drill-down details, and report previews

### Requirement 22: CSRF Token Header Fix

**User Story:** As a User submitting forms, I want CSRF protection to work reliably, so that my form submissions are secure and successful.

#### Acceptance Criteria

1. THE Frontend_Application SHALL include CSRF_Token in meta tag within base.html head section
2. THE Frontend_Application SHALL configure HTMX to automatically include CSRF_Token in request headers for all POST, PUT, DELETE requests
3. THE Frontend_Application SHALL read CSRF_Token from meta tag and add X-CSRF-Token header to HTMX requests
4. WHEN CSRF_Token is missing from a state-changing request, THE Frontend_Application SHALL display error message prompting page refresh
5. THE Frontend_Application SHALL validate CSRF_Token on server side for all state-changing endpoints returning 403 on validation failure
6. THE Frontend_Application SHALL generate new CSRF_Token on each page render and login event
7. THE Frontend_Application SHALL apply CSRF protection to all forms including attendance, leave, notices, resources, roster edits, and CSV uploads
8. WHERE a form submission fails due to CSRF validation, THE Frontend_Application SHALL preserve form data and display error with retry option

### Requirement 23: Empty State Quality

**User Story:** As a User encountering empty lists, I want helpful messages and next actions, so that I understand why data is absent and what to do next.

#### Acceptance Criteria

1. THE Frontend_Application SHALL display Empty_State component whenever a data list or table contains zero records
2. THE Empty_State component SHALL display contextual message explaining why no data exists (no records found, no results match filters, etc.)
3. WHERE a User has permissions to create records, THE Empty_State component SHALL display a call-to-action button (e.g., "Create First Notice")
4. THE Empty_State component SHALL display appropriate icon illustrating the empty state (inbox icon for empty notices, calendar icon for no attendance)
5. THE Frontend_Application SHALL apply Empty_State component consistently to notices inbox, leave queue, exam resources tabs, analytics, audit logs, reports, roster, and squad board
6. THE Empty_State component SHALL use DaisyUI neutral colors maintaining consistency with application theme
7. WHERE filters are active and produce no results, THE Empty_State component SHALL display "Clear Filters" button resetting filters
8. THE Empty_State component SHALL include aria-live region announcing empty state to screen readers

### Requirement 24: Loading State Quality

**User Story:** As a User waiting for data to load, I want clear loading indicators, so that I know the application is working and when to expect content.

#### Acceptance Criteria

1. THE Frontend_Application SHALL display Loading_State component during all asynchronous data fetches including initial page loads and HTMX requests
2. THE Loading_State component SHALL display animated spinner or skeleton screen depending on context (spinner for actions, skeleton for content)
3. WHILE data is loading, THE Frontend_Application SHALL disable interactive elements preventing duplicate submissions
4. THE Loading_State component SHALL display on chart cards, tables, forms, and modals during data operations
5. WHERE loading exceeds 3 seconds, THE Loading_State component SHALL display progress message or percentage if available
6. THE Frontend_Application SHALL remove Loading_State component immediately when data loads or error occurs
7. THE Loading_State component SHALL use ARIA attributes (aria-busy, aria-live) to announce loading status to screen readers
8. THE Frontend_Application SHALL apply consistent Loading_State styling using DaisyUI loading spinner classes

### Requirement 25: Error State Quality

**User Story:** As a User encountering errors, I want clear error messages with recovery options, so that I can resolve problems and continue working.

#### Acceptance Criteria

1. WHEN a server error occurs, THE Frontend_Application SHALL display error message with specific problem description avoiding technical jargon
2. WHERE possible, THE Frontend_Application SHALL suggest corrective action (retry, refresh page, contact support)
3. THE Frontend_Application SHALL display toast notifications for temporary errors (network timeout, validation failure)
4. THE Frontend_Application SHALL navigate to error page template for critical errors (500, 403, 404)
5. THE error page template SHALL display error code, friendly message, and navigation links back to home or dashboard
6. WHEN form validation fails, THE Frontend_Application SHALL display inline error messages below relevant form fields
7. THE Frontend_Application SHALL log client-side errors to console for debugging while displaying user-friendly messages
8. WHERE an error is recoverable, THE Frontend_Application SHALL display "Retry" button re-attempting the failed operation

### Requirement 26: Accessibility Compliance

**User Story:** As a User with disabilities, I want the application to be accessible with assistive technologies, so that I can use all features independently.

#### Acceptance Criteria

1. THE Frontend_Application SHALL include aria-label attributes on all interactive elements without visible text labels
2. THE Frontend_Application SHALL implement keyboard navigation enabling all actions via keyboard without requiring mouse
3. THE Frontend_Application SHALL apply focus indicators visible on all interactive elements when navigating with keyboard (minimum 2px outline)
4. THE Frontend_Application SHALL include skip navigation link allowing keyboard users to jump to main content
5. THE Frontend_Application SHALL structure pages with semantic HTML using header, nav, main, article, aside, and footer elements
6. THE Frontend_Application SHALL provide text alternatives for all images, icons, and charts using alt attributes or aria-label
7. THE Frontend_Application SHALL ensure color contrast ratios meet WCAG AA standards (minimum 4.5:1 for normal text, 3:1 for large text)
8. THE Frontend_Application SHALL include aria-live regions announcing dynamic content changes to screen readers

### Requirement 27: Accessibility - Forms and Interactions

**User Story:** As a User with disabilities, I want forms and interactive elements to be fully accessible, so that I can submit data and trigger actions using assistive technologies.

#### Acceptance Criteria

1. THE Frontend_Application SHALL associate all form inputs with labels using for attribute or aria-labelledby
2. THE Frontend_Application SHALL include aria-required attribute on required form fields
3. THE Frontend_Application SHALL announce form validation errors to screen readers using aria-invalid and aria-describedby
4. THE Frontend_Application SHALL implement modal dialogs with focus trapping keeping keyboard focus within modal while open
5. WHEN a modal opens, THE Frontend_Application SHALL move focus to first focusable element within modal
6. WHEN a modal closes, THE Frontend_Application SHALL return focus to element that triggered modal
7. THE Frontend_Application SHALL provide accessible names for icon-only buttons using aria-label
8. THE Frontend_Application SHALL mark decorative icons with aria-hidden="true" excluding them from screen reader announcements

### Requirement 28: Dark Mode Support

**User Story:** As a User working in low-light environments, I want to toggle dark mode, so that I can reduce eye strain.

#### Acceptance Criteria

1. THE Frontend_Application SHALL display dark mode toggle button in navigation bar using moon/sun icon
2. WHEN a User clicks dark mode toggle, THE Frontend_Application SHALL apply dark theme to all pages and components
3. THE Frontend_Application SHALL store dark mode preference in localStorage persisting across sessions
4. WHEN a User visits the application, THE Frontend_Application SHALL apply dark mode if previously enabled in localStorage
5. THE Frontend_Application SHALL apply dark mode using DaisyUI theme classes (data-theme="dark") on html element
6. THE Frontend_Application SHALL ensure all custom components (Stat_Card, Chart_Card, Status_Timeline) adapt to dark theme colors
7. THE Frontend_Application SHALL maintain WCAG AA contrast ratios in dark mode (light text on dark backgrounds)
8. THE Frontend_Application SHALL apply smooth transition animation (200ms) when toggling between light and dark modes

### Requirement 29: Responsive Design - Mobile Layout

**User Story:** As a User accessing the application on mobile devices, I want layouts to adapt to small screens, so that I can use all features comfortably.

#### Acceptance Criteria

1. THE Frontend_Application SHALL apply responsive breakpoints using Tailwind CSS (mobile: <640px, tablet: 640-1024px, desktop: >1024px)
2. WHEN viewport width is below 768px, THE Frontend_Application SHALL collapse sidebar navigation to hamburger menu
3. THE Frontend_Application SHALL stack dashboard Stat_Cards vertically on mobile devices below 640px width
4. THE Frontend_Application SHALL make data tables horizontally scrollable on mobile devices with sticky first column
5. THE Frontend_Application SHALL enlarge touch targets to minimum 44x44 pixels on mobile devices for forms and buttons
6. THE Frontend_Application SHALL adapt Chart.js visualizations to mobile aspect ratios reducing height and adjusting legend placement
7. WHERE forms have multiple columns on desktop, THE Frontend_Application SHALL stack form fields vertically on mobile
8. THE Frontend_Application SHALL hide non-essential columns in tables on mobile displaying only key information

### Requirement 30: Responsive Design - Touch Interactions

**User Story:** As a User on a touch device, I want touch-optimized interactions, so that I can navigate and interact naturally.

#### Acceptance Criteria

1. THE Frontend_Application SHALL enable swipe gestures on carousel components and image galleries
2. THE Frontend_Application SHALL implement pull-to-refresh on list pages (roster, notices, leave queue) for mobile browsers supporting the gesture
3. THE Frontend_Application SHALL apply touch-friendly spacing between interactive elements (minimum 8px gap)
4. THE Frontend_Application SHALL display touch feedback on buttons showing pressed state via active: classes
5. THE Frontend_Application SHALL prevent zoom on double-tap for form inputs while allowing pinch-to-zoom on content
6. THE Frontend_Application SHALL implement long-press context menu on mobile for actions like delete, edit, share on list items
7. WHERE drag-and-drop features exist, THE Frontend_Application SHALL enable touch-based dragging with visual feedback
8. THE Frontend_Application SHALL optimize scroll performance using CSS will-change and transform properties for smooth touch scrolling

### Requirement 31: Real-Time Updates via WebSocket

**User Story:** As a User viewing live data, I want automatic updates when data changes, so that I see current information without manual refresh.

#### Acceptance Criteria

1. WHEN a User views a Dashboard, THE Frontend_Application SHALL establish WebSocket connection to server
2. WHEN server sends WebSocket message indicating data change, THE Frontend_Application SHALL trigger HTMX request refreshing relevant Fragment
3. THE Frontend_Application SHALL display Presence_Badge component showing real-time online/offline status of users
4. WHEN a User's connection status changes, THE Frontend_Application SHALL update Presence_Badge color and tooltip (green for online, gray for offline)
5. THE Frontend_Application SHALL reconnect WebSocket automatically when connection drops with exponential backoff (1s, 2s, 4s, 8s, max 30s)
6. WHERE WebSocket connection fails permanently, THE Frontend_Application SHALL display warning banner with manual refresh button
7. THE Frontend_Application SHALL never push complete HTML via WebSocket only triggering Fragment refresh requests
8. THE Frontend_Application SHALL apply WebSocket updates to notices widget, attendance dashboard, leave approval queue, and presence indicators

### Requirement 32: Performance - Initial Load Optimization

**User Story:** As a User accessing the application, I want fast initial page loads, so that I can start working quickly.

#### Acceptance Criteria

1. THE Frontend_Application SHALL load critical CSS inline in base.html head for above-the-fold content
2. THE Frontend_Application SHALL defer non-critical JavaScript loading using defer attribute on script tags
3. THE Frontend_Application SHALL load Tailwind CSS and DaisyUI from CDN with integrity hashes and crossorigin attributes
4. THE Frontend_Application SHALL implement lazy loading for images below the fold using loading="lazy" attribute
5. THE Frontend_Application SHALL minimize render-blocking resources keeping external stylesheet links to essential libraries only
6. THE Frontend_Application SHALL compress responses using gzip or brotli on FastAPI server
7. WHERE large data tables exist, THE Frontend_Application SHALL implement virtual scrolling or pagination limiting initial render to 50 rows
8. THE Frontend_Application SHALL preconnect to CDN domains in base.html using link rel="preconnect" for faster resource loading

### Requirement 33: Performance - Runtime Optimization

**User Story:** As a User interacting with the application, I want smooth, responsive interactions, so that the interface feels fast and fluid.

#### Acceptance Criteria

1. THE Frontend_Application SHALL debounce search input handlers delaying filter execution until 300ms after User stops typing
2. THE Frontend_Application SHALL throttle scroll event listeners executing scroll position save maximum once per 100ms
3. THE Frontend_Application SHALL cache HTMX responses where appropriate using hx-push-url and browser history
4. WHERE large lists exist, THE Frontend_Application SHALL implement infinite scroll or pagination preventing render of more than 100 DOM elements
5. THE Frontend_Application SHALL use CSS transforms for animations instead of position properties for GPU acceleration
6. THE Frontend_Application SHALL minimize DOM manipulation batching updates and using DocumentFragment for multiple element insertions
7. THE Frontend_Application SHALL lazy-load Chart.js charts initializing only when chart container is visible in viewport
8. THE Frontend_Application SHALL implement request coalescing preventing duplicate simultaneous requests to same endpoint

### Requirement 34: Component Reuse Strategy

**User Story:** As a developer maintaining the application, I want to maximize component reuse, so that I can build features consistently and efficiently.

#### Acceptance Criteria

1. THE Frontend_Application SHALL use Stat_Card component for all metric displays including dashboard stats, report summaries, and analytics KPIs
2. THE Frontend_Application SHALL use Chart_Card component for all Chart.js visualizations ensuring consistent styling and loading states
3. THE Frontend_Application SHALL use Status_Timeline component for approval chains, audit log details, and activity histories
4. THE Frontend_Application SHALL use Empty_State component for all empty lists, filtered results with no matches, and uninitialized states
5. THE Frontend_Application SHALL use Loading_State component for all asynchronous operations including page loads, form submissions, and HTMX requests
6. THE Frontend_Application SHALL use Presence_Badge component for user online status in rosters, squad boards, and presence lists
7. THE Frontend_Application SHALL use data_table.html component for all tabular data including roster, audit logs, drill-down details, reports, and search results
8. THE Frontend_Application SHALL document component usage patterns in component docstrings specifying required and optional parameters

### Requirement 35: Indian Context Realism

**User Story:** As a User in an Indian NCC context, I want authentic Indian names, ranks, and organizational structures, so that the application reflects my real environment.

#### Acceptance Criteria

1. THE Frontend_Application SHALL use realistic Indian names in Mock_Context fixtures including diverse regional names (Hindi, Tamil, Bengali, Punjabi, Malayalam)
2. THE Frontend_Application SHALL use authentic NCC ranks in correct hierarchy: CDT, L/CPL, CPL, SGT, C/SGT, JUO, SUO, CUO, senior division officer ranks
3. THE Frontend_Application SHALL use realistic company names with proper NCC naming conventions (e.g., Alpha Company, Bravo Company, Charlie Company)
4. THE Frontend_Application SHALL organize squads within platoons within companies matching standard NCC structure
5. THE Frontend_Application SHALL use Indian date format DD/MM/YYYY as primary display format throughout application
6. THE Frontend_Application SHALL reference Indian holidays, cultural events, and NCC-specific events (Republic Day, Independence Day, NCC Day) in example data
7. THE Frontend_Application SHALL use Indian English spelling and terminology (e.g., "enrolment" not "enrollment", "colour" not "color" in content text)
8. THE Frontend_Application SHALL display Indian military time formats and terminology where appropriate in operational contexts

### Requirement 36: Mock Context Fixtures Quality

**User Story:** As a developer testing features, I want comprehensive mock fixtures matching backend contracts, so that I can develop frontend independently.

#### Acceptance Criteria

1. THE Frontend_Application SHALL maintain Mock_Context fixtures in fixtures/mock_context/ organized by feature domain
2. THE Mock_Context fixtures SHALL match backend API contracts exactly including all required fields, data types, and optional fields
3. THE Mock_Context fixtures SHALL include realistic data volumes (minimum 50 cadets, 10 companies, 30 leave requests, 20 notices, 100 attendance records)
4. THE Mock_Context fixtures SHALL include edge cases (empty lists, maximum values, special characters in names, concurrent approvals)
5. THE Mock_Context fixtures SHALL provide RBAC test data with allowed_actions arrays matching each role's permissions
6. THE Mock_Context fixtures SHALL include complete drill-down data supporting analytics navigation from summary to detail
7. WHERE new features are added, THE Frontend_Application SHALL create corresponding Mock_Context fixtures before implementation
8. THE Mock_Context fixtures SHALL use Indian_Context data throughout including realistic names, ranks, units, and dates

### Requirement 37: Testing Standards

**User Story:** As a developer ensuring quality, I want clear testing standards for frontend features, so that I can verify correctness and prevent regressions.

#### Acceptance Criteria

1. WHERE a feature includes form submission, THE developer SHALL test with valid data, invalid data, missing required fields, and boundary values
2. WHERE a feature includes RBAC restrictions, THE developer SHALL test with each role verifying correct visibility of actions and data
3. WHERE a feature includes pagination, THE developer SHALL test with zero records, one page, multiple pages, and page size changes
4. WHERE a feature includes filtering or search, THE developer SHALL test with no matches, partial matches, exact matches, and special characters
5. WHERE a feature includes drag-and-drop, THE developer SHALL test drag within column, drag between columns, drag cancellation, and touch gestures
6. WHERE a feature includes charts, THE developer SHALL test with zero data, minimal data, typical data, and maximum data volumes
7. WHERE a feature includes real-time updates, THE developer SHALL test WebSocket connection, disconnection, reconnection, and message handling
8. WHERE a feature includes accessibility features, THE developer SHALL test keyboard navigation, screen reader announcements, and focus management

### Requirement 38: Code Organization Standards

**User Story:** As a developer maintaining the codebase, I want consistent code organization, so that I can find and modify code efficiently.

#### Acceptance Criteria

1. THE Frontend_Application SHALL organize templates in templates/ with subdirectories: auth/, dashboards/, errors/, components/, fragments/
2. THE Frontend_Application SHALL place reusable Jinja2 macros and components in templates/components/ as separate files
3. THE Frontend_Application SHALL organize static assets in static/ with subdirectories: css/, js/, images/ (if needed)
4. THE Frontend_Application SHALL name JavaScript files descriptively after their primary function (charts.js, presence.js, toast.js, ws.js, scroll-cache.js, dnd.js)
5. THE Frontend_Application SHALL organize page routes in pages/ module grouping related routes in same file (dashboards.py, common.py)
6. THE Frontend_Application SHALL use consistent naming conventions: kebab-case for URLs, snake_case for Python functions, camelCase for JavaScript functions
7. THE Frontend_Application SHALL document complex components and utilities with inline comments explaining purpose and usage
8. THE Frontend_Application SHALL maintain Mock_Context fixtures in fixtures/mock_context/ with subdirectories matching feature domains

### Requirement 39: Git Workflow Standards

**User Story:** As a developer contributing to the codebase, I want clear Git workflow standards, so that I can collaborate effectively.

#### Acceptance Criteria

1. THE developer SHALL create all frontend features on the frontend branch never committing directly to main
2. THE developer SHALL write descriptive commit messages in imperative mood describing what the commit does (e.g., "Add attendance marking form")
3. THE developer SHALL commit logically related changes together avoiding mixing unrelated features in single commit
4. WHERE a commit introduces new components, THE developer SHALL include both component file and usage example in same commit
5. WHERE a commit modifies Mock_Context fixtures, THE developer SHALL include corresponding template changes in same commit
6. THE developer SHALL test features locally before committing ensuring no console errors or broken functionality
7. THE developer SHALL avoid committing commented-out code, debug console.log statements, or temporary test files
8. WHERE merge conflicts occur, THE developer SHALL resolve carefully preserving both changes and testing merged result

### Requirement 40: Documentation Standards

**User Story:** As a developer onboarding or maintaining features, I want clear documentation, so that I can understand and modify the codebase.

#### Acceptance Criteria

1. THE Frontend_Application SHALL maintain README.md documenting setup instructions, development server commands, and project structure
2. THE Frontend_Application SHALL document component parameters in Jinja2 templates using comments describing required and optional parameters
3. THE Frontend_Application SHALL document JavaScript utility functions with JSDoc comments describing parameters, return values, and usage examples
4. WHERE non-obvious patterns are used, THE Frontend_Application SHALL include inline comments explaining the approach and rationale
5. THE Frontend_Application SHALL document Mock_Context fixture structure in fixtures/mock_context/README.md if pattern is not obvious
6. WHERE HTMX attributes use advanced features, THE Frontend_Application SHALL include comments explaining the interaction pattern
7. THE Frontend_Application SHALL document RBAC permission model listing allowed_actions for each role
8. WHERE accessibility features are implemented, THE Frontend_Application SHALL document ARIA attribute usage and testing approach
