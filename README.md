CADENCE

Smarter Coordination. Stronger Cadet Operations.

CADENCE is a role-based web platform that digitizes NCC (National Cadet Corps) operations at institute level. It replaces paper registers and chat groups with one secure workspace where every user sees only what their role allows.

Live demo: https://q.me-qr.com/fkiw1d1h

Project details
Group: G-17 | Team NEXUS
Institute: Acropolis Institute of Technology and Research
Department: Computer Science and Engineering (Cyber Security)
Session: 2026-2027
Guides: Dr. Vandana Kate, Prof. Anamika Joshi
Team: Ananya Sharma, Shambhavi Pandit, Anisha Bairagi
Features
Role-based dashboards for every role
Attendance with an approval chain, and a leave workflow
Cadet records and a digital twin (rules-based profile, filtered by viewer role)
Rank promotion and demotion by the ANO, with history
Training, camps with location, certificates and exams, events
Academics, achievements, community service, stores, welfare
Parent portal with granular visibility and consent control
Notices, reports (CSV), audit log, live updates, charts with drill-down

Not included: mobile apps, QR attendance, offline sync, PDF export, AI predictions, GPS tracking, biometrics, Aadhaar storage.

Roles

Chain of command: CO > ANO > JUO > Cadet Leader > Cadet

CO: whole battalion
ANO: own institute
JUO: own company
Cadet Leader: own squad
Cadet: own record
Parent: linked ward only
Guest: public pages

Permissions are checked on the server for every request.

Tech stack
Frontend: Jinja2, HTMX, Tailwind CSS, DaisyUI, Chart.js
Backend: Python, FastAPI
Database: PostgreSQL
Real-time: WebSockets
Auth: JWT cookies, MFA
Repository structure
Cadence/
  backend/    FastAPI app: auth, permissions, WebSockets, workflows
  frontend/   templates, static files, mock data, dev server, checks
  database/   models, migrations, seed data
  docs/       contracts between the three parts
Branches
main: merge only
backend: work in backend/
frontend: work in frontend/
database: work in database/

Commit to your own branch, then open a pull request into main. Never commit secrets.

Run the frontend locally

The frontend runs on its own with mock data.

python -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install fastapi "uvicorn[standard]" jinja2 python-multipart tzdata
python -m uvicorn frontend.dev_server:app --reload --port 8001

Open http://127.0.0.1:8001 and switch roles with ?role=CADET, CADET_LEADER, JUO, ANO, CO, PARENT or GUEST.

Run the automated checks:

python -m frontend.tools.check_all
Status
Documented: problem, solution, role model, test plan
Prototyped: web frontend on mock data, backend APIs, MFA, WebSockets
Pending: backend and frontend integration
Future scope
Multi-unit trials
Real-time streaming at scale
Multi-tier RBAC validation
Expanded analytics
Secure cloud deployment
