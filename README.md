# SmartAttend — Smart Campus Attendance Management System

SmartAttend is a Django web application for campus attendance with
role-based dashboards (Student, Faculty, HOD, Admin), live-webcam face
registration, QR-code attendance sessions, face
recognition, eye-blink liveness, HOD correction approvals, and CSV
reporting.

**Attendance is marked PRESENT only when every check passes
server-side, in one atomic transaction:**

1. Student identified by USN (login optional) and account/profile active
2. QR token signature/hash valid and unexpired
3. Session is active (ONGOING)
4. Student is enrolled in the session's class
5. No existing record for that student + session
6. Live face matches the registered face (OpenCV SFace embeddings)
7. Blink/head-turn liveness challenge passes over consecutive live frames

When a faculty member closes a session, every enrolled student without
a successful record is finalized as ABSENT in the same transaction.

---

## Tech stack

| Layer | Technology |
|---|---|
| Backend | Python 3.10, Django 4.2.7 |
| Database | SQLite (development) |
| Frontend | HTML/CSS/JavaScript, Bootstrap 5.3, Chart.js |
| QR codes | `qrcode` (server-side PNG generation) |
| Face detection/recognition | OpenCV contrib (YuNet + SFace ONNX in `face_models/`, LBPH fallback, Haar cascades) |
| Liveness landmarks | MediaPipe Face Mesh (browser + Python 0.10.21) |
| QR scanning | html5-qrcode (browser), BarcodeDetector fallback |
| Geofencing | Browser Geolocation API + server-side Haversine |

## Project structure

```
smartattend/            Django project package (settings/urls)
├── accounts/           Custom User (STUDENT/FACULTY/HOD/ADMIN), 4 login portals, role decorators
├── students/           Registration (live face enrolment), face samples, profile, enrollments,
│                       recognition.py (SFace/LBPH recognition service)
├── faculty/            Faculty/HOD admin management, sessions, reports, CSV export, corrections
├── academics/          Departments, branches, semesters, sections, subjects, class assignments
├── attendance/         Sessions/records, QR tokens (services.py), atomic finalize,
│                       finalize.py (atomic marking), scanner endpoints, correction requests
├── dashboard/          Role dashboards + admin user management
├── core/               AuditLog, shared list helpers, seed command
├── templates/          Project templates (base, dashboards, scanner, management…)
├── static/             CSS/JS (scanner, charts, dashboards)
├── media/              Public uploads (profile photos only — never face samples)
└── manage.py
```

Face samples are stored as private database BLOBs — deliberately **not**
under `media/`, so biometric images are never web-accessible by URL.

## Installation

### Prerequisites
- Python 3.10+
- A webcam (for registration/scanner) — best tested on `http://localhost`
  or HTTPS (browsers require a secure context for camera access)
- Internet access on first run (pip packages + a few CDN JS libraries)

### Windows (PowerShell)

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
python manage.py migrate
python manage.py createsuperuser
python manage.py runserver
```

### Linux/macOS

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
python manage.py migrate
python manage.py createsuperuser
python manage.py runserver
```

Then open <http://127.0.0.1:8000/>.

> **Important:** `requirements.txt` pins `opencv-contrib-python` (the
> regular headless wheel lacks `cv2.face`) and `mediapipe==0.10.21`
> (1.x removed the `solutions.face_mesh` API this project uses).

### Configuration (required before real use)

1. **Security settings** — `smartattend/settings.py` ships with the
   development `SECRET_KEY` and `DEBUG = True`. Before any real
   deployment set a strong secret key, `DEBUG = False`, and
   `ALLOWED_HOSTS` for your domain. Secure cookies/HSTS enable
   automatically when `DEBUG = False` (serve over HTTPS).
2. **Create an admin** — `python manage.py createsuperuser` (role
   becomes ADMIN with staff/superuser flags), then sign in at
   `/accounts/admin/login/`.
3. **Academic structure** (Admin Dashboard → Management, in this order):
   Departments → Branches → Semesters → Sections → Subjects →
   Faculty Accounts (IDs auto-generated) → HOD Accounts → Subject
   Assignments (subject + section per faculty).
No environment-variable configuration layer exists yet — see
*Limitations* below.

## Workflows

### Student registration (`/students/register/`, linked from Student Login)
Full name, USN (unique), e-mail (unique), password (Django validators),
branch/semester/section (cascading, server-validated, capacity-checked),
consent, then **live webcam capture of 5 face samples** with guided
prompts. There is deliberately **no photo-upload path**; every frame is
re-validated server-side (JPEG, distinct, face detected). Success
redirects to Student Login (no auto-login).

### Faculty QR session
Faculty Dashboard → select subject/branch/semester/section (only their
real assignments) → method **QR Code** + expiry (5–30 min) → **Start
Session**. The QR (absolute scan URL with an HMAC-signed, expiring,
256-bit-nonce token; only its SHA-256 hash is stored) appears on the
dashboard and session page with a countdown. **Close Session**
finalizes absent students.

### Student attendance (scanner)
Student Dashboard → **📷 Scan QR** (`/attendance/scanner/`) →
camera scans the faculty QR → server validates token → student enters
USN → live face capture vs registered samples → random blink/head-turn
challenge over consecutive frames →
**finalize endpoint re-verifies everything** and only then writes the
PRESENT record. Any single failure creates nothing.

### HOD corrections
Students request corrections from *Absent Class Dates* on their
dashboard. The department HOD reviews at `/faculty/hod/corrections/`:
approval updates the record (audited); rejection leaves it unchanged.
One pending request per record; other departments get 403.

### Reports
- Faculty: `/faculty/reports/` (filters, by-date chart) and
  `/faculty/export.csv` (same filters, no coordinates, own records only)
- Student/HOD dashboards: finalized-only percentages
  (attended = Present+Late; HOD/faculty subject % = attended ÷ total
  finalized records), shortage warnings, Chart.js visualizations

## URL map (main entry points)

| Path | Purpose |
|---|---|
| `/accounts/student|faculty|hod|admin/login/` | Role login portals |
| `/accounts/login/` | Portal selector; `/accounts/logout/` (POST) |
| `/students/register/` · `/students/profile/` | Registration · own-profile management |
| `/dashboard/faculty/` · `/dashboard/hod/` · `/dashboard/admin/` | Role dashboards |
| `/dashboard/admin/users/` | User accounts |
| `/faculty/manage/…`, `/faculty/hod/manage/…` | Admin faculty/HOD CRUD |
| `/academics/…` | Departments/branches/semesters/sections/subjects/assignments |
| `/students/manage/enrollments/` | Admin student→class assignments |
| `/faculty/sessions/…`, `/faculty/reports/`, `/faculty/export.csv`, `/faculty/students/` | Sessions, reports, CSV, enrolled lists |
| `/faculty/hod/corrections/` | HOD correction queue |
| `/attendance/scanner/` | Student QR scanner (validate → USN → face → liveness → finalize) |
| `/attendance/corrections/request/<id>/` | Student correction request |

## Testing

```bash
python manage.py check
python manage.py test -v 1
```

The suite (automated, self-contained test databases) covers, among
others: duplicate USN / Faculty ID rejection, invalid credentials and
wrong-portal logins, unauthorized cross-role access, QR expiration and
tampering,
genuine vs mismatched face recognition, blink vs no-blink vs
still-photo liveness, duplicate-attendance prevention, absent
finalization on session close, attendance-percentage formulas,
correction approval permissions, and CSV exports — including a full
end-to-end journey test (register → login → QR/USN/face/liveness
finalize → close/absent → HOD correction → percentages → CSV).

Note: camera/MediaPipe browser behaviour needs a manual device
test; automated tests stub only the *detector* for synthetic fixtures
(recognition, landmarks math, and all server logic run for real).

## Security model & limitations (read before production use)

**Implemented:** PBKDF2 password hashing; role-based login portals
with wrong-role rejection; POST-only CSRF-protected logout; HttpOnly/
SameSite cookies (Secure in production); login throttling; generic
auth error messages; HMAC-signed expiring QR tokens (raw token never
stored); server-side re-validation of every check at finalize;
database transactions + unique constraints (`(session, student)`,
pending-correction, USN, Faculty ID); strict faculty-own / HOD-own-
department scoping; audit logging without coordinates or images.

**Known limitations / incomplete integrations:**

1. **Face recognition limits:** SFace embeddings are far stronger than
   the LBPH fallback, but a photo/video of the student held to the
   camera can still fool a single-frame check (blink liveness was
   removed at the college's request). Tune
   `FACE_SIMILARITY_THRESHOLD` with real enrolment data.
3. **QR bearer risk:** anyone holding a valid, unexpired link can
   submit it from elsewhere (within the expiry window); the USN +
   face match still gates whose record is created. Short expiries
   mitigate, not eliminate.
4. **Biometric storage:** face samples are plaintext BLOBs in the DB.
   Protect the database/backups accordingly; encryption-at-rest is
   not implemented. Profile photos *are* public media files.
5. **Dev-default secrets:** `SECRET_KEY`/`DEBUG` are hardcoded for
   development — rotate before deployment (see Configuration).
6. **Single-process state:** login throttling and liveness challenges
   use the default cache (per-process). Use Redis/memcached and
   multiple workers only with a shared cache in production.
7. **No password reset, e-mail verification, MFA, or registration
   approval flow**; student accounts are self-created at registration.
8. **No faculty manual-marking UI** — PRESENT records come from the
   scanner finalize path (plus HOD corrections); faculty close creates
   absents. Timetable/auto-session generation and notifications are
   not implemented.
9. **CDN dependencies** (Bootstrap, Chart.js, MediaPipe, html5-qrcode)
    require internet; offline deployments must vendor them.
10. **SQLite** is for development; migrate to PostgreSQL for real
    multi-user load. No backup/monitoring tooling is included.
