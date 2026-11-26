# CADENCE Frontend Expansion - CONTRACT ADDENDUM

## New Role
- **PARENT**: Guardian scope, can view linked children profiles with visibility controls

## New Routes

### Parent Portal
- GET /parent - Parent dashboard with children cards
- GET /parent/children - List of linked children
- GET /parent/child/{id} - Child digital twin (filtered by visibility)
- GET /parent/child/{id}/sharing - Granular visibility matrix
- GET /parent/child/{id}/consents - Consent requests and history
- GET /parent/notifications - Notification preferences

### Cadet Records & Digital Twin
- GET /cadets - Roster with filters (company, squad, rank, search)
- GET /cadets/{id} - Digital twin page (unified profile with sections)
- GET /me - Cadet own twin
- GET /cadets/{id}/academics - Academic status and history
- GET /cadets/{id}/achievements - Medals, commendations, certificates
- GET /cadets/{id}/rank - Rank history and promotion readiness

### Training & Camps
- GET /training - Training management
- GET /training/schedule - Weekly timetable
- GET /training/syllabus - Checklist per certificate level
- GET /camps - Camps list with filters
- GET /camps/{id} - Camp detail with location card and OpenStreetMap
- GET /camps/{id}/register - Registration with document checklist
- GET /camps/{id}/nominations - ANO nominations

### Exams & Certificates
- GET /exams - Exam management
- GET /exams/register - Register for A/B/C exams
- GET /exams/results - Results entry (ANO)
- GET /certificates - Certificate records
- GET /certificates/{id} - Printable certificate card

### Events & Service
- GET /events - Events list
- GET /events/{id} - Event detail
- GET /events/calendar - Month calendar view
- GET /service - Community service activities
- GET /service/{id} - Service activity detail

### Administration
- GET /stores - Uniform and equipment management
- GET /welfare - Welfare and discipline
- GET /promotions - Rank promotion proposals
- GET /promotions/{id} - Promotion detail with timeline

## New Context Keys

### Shared Context
- `contingent`: {name, unit_code, wing, institution}
- Navigation items now have `group` field for grouped sidebar

### Parent Context
- `children`: Array of linked cadets with attendance, consents
- `pending_consents`: Consent requests needing action

### Digital Twin Context
- `sections`: Array with {title, visibility: HIDDEN|SUMMARY|FULL, content, lock_reason}
- `promotion_readiness`: {met_count, total_count, rules: [{met, description}]}
- `viewing_as`: Role of current viewer

### Visibility Controls
- Per-section visibility: HIDDEN (locked card), SUMMARY (numbers only), FULL
- `ceiling`: Institute-set maximum visibility for parents
- `current`: Active setting
- `locked`: True for adult cadets (18+) who control own sharing

## Proposed for Backend (M1) & Contracts (M3)

### New Tables
- `guardian_link`: (parent_user_id, cadet_user_id, relationship, verified, created_at)
- `visibility_setting`: (cadet_id, section, level: HIDDEN|SUMMARY|FULL, set_by, ceiling, updated_at)
- `consent_record`: (id, cadet_id, parent_id, type, title, details, deadline, status, response_at)
- `academic_record`: (cadet_id, semester, year, cgpa, attendance_pct, backlogs, standing, remarks)
- `achievement`: (id, cadet_id, type, title, level, issuer, date, description)
- `camp`: (id, name, type, start_date, end_date, venue_name, address, lat, lng, eligibility, fee)
- `camp_registration`: (cadet_id, camp_id, status, documents, parent_consent_id)
- `training_session`: (id, title, type, instructor, date, company, squad)
- `exam_registration`: (cadet_id, level: A|B|C, year, status)
- `exam_result`: (cadet_id, level, marks, pass, date)
- `event`: (id, title, type, date, venue)
- `service_activity`: (id, title, type, date, hours)
- `service_participation`: (cadet_id, activity_id, hours, verified)
- `stock_item`: (id, item_type, size, quantity, unit_price)
- `stock_issue`: (cadet_id, item_id, issued_date, return_date, status)
- `promotion_proposal`: (id, cadet_id, from_rank, to_rank, proposed_by, reason_category, reason_text, status)
- `medical_record`: (cadet_id, check_date, fitness_status, notes) - restricted visibility
- `discipline_record`: (cadet_id, type, date, description, action_taken, resolved) - restricted visibility
- `grievance`: (id, raised_by, type, description, status, assigned_to)

### New Actions (allowed_actions)
- `rank.promote`, `rank.demote` - ANO executes rank changes
- `academics.edit` - ANO adds/edits academic records
- `visibility.set` - Parent or adult cadet sets sharing level
- `consent.respond` - Parent approves/declines consent
- `camp.nominate` - ANO nominates cadets for camps
- `exam.enter_results` - ANO enters exam results

### WebSocket Events
- `consent.requested` - New consent request for parent
- `visibility.changed` - Sharing setting changed
- `rank.changed` - Promotion/demotion executed

### Minimal API Endpoints
- POST /api/cadets/{id}/rank - Promote/demote with reason and confirmation
- POST /api/cadets/{id}/academics - Add/edit semester record
- POST /api/parent/child/{id}/visibility - Save visibility matrix
- POST /api/parent/consents/{id}/respond - Approve/decline consent
- POST /api/camps/{id}/register - Register for camp
- POST /api/camps/{id}/nominate - ANO nominates cadets
- POST /api/exams/register - Register for exam
- POST /api/exams/results - ANO enters results
- POST /api/promotions - JUO proposes promotion
- POST /api/promotions/{id}/approve - ANO approves

## Component Library
- `confirm_modal.html`: Reusable confirmation modal for all destructive actions
- Existing: `stat_card`, `chart_card`, `status_timeline`, `empty_state`, `loading`, `data_table`, `presence_badge`, `drill_breadcrumb`

## Notes
- All dates generated dynamically in IST from server context
- No literal 2024/2025 in fixtures
- All pages respect server-provided `visibility` and `allowed_actions`
- Parent controls are disabled for adult cadets (18+) unless cadet shares
- Digital twin assembles data from all modules into one unified view
- Promotion readiness shows rule-by-rule checklist with clear criteria
- Camp location uses OpenStreetMap embed, no GPS tracking of cadets
- No AI/ML, no biometrics, no Aadhaar in scope
