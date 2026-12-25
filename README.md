# Study Planner

A clean, minimal student exam study planner web app.

## Stack
- **Frontend:** HTML, CSS, vanilla JavaScript (Jinja2 templates)
- **Backend:** Python Flask
- **Database:** SQLite via SQLAlchemy

## Features
- **Home dashboard:** Semester exam timetable and external (lab) exam cards with dates, subject, venue, and live countdowns.
- **Today's Study Plan:** A daily task card generated from your priorities.
- **Priority planner:** Ranks subjects by a weighted score of exam closeness, remaining (incomplete) work, and credit weight; generates a day-by-day plan.
- **External/lab exam pages:** Record/observation work, lab manual PDF link, and a per-experiment checklist.
- **Semester subject pages:** Units 1–5 with notes PDF links, "Mark completed" toggle (saved), practice questions, and previous-year mid papers.
- **Progress tracking:** Per-subject and overall progress bars.
- **Roles:** Students can browse and track progress; only admin (login required) can edit exam dates/details and upload PDFs.
- **Seed data:** Database is seeded from `data/seed.json` on first run. PDFs are served from `static/resources/`.

## Project structure
```text
study tool/
├── app.py                  # Flask app, models, routes, API, seeding
├── requirements.txt
├── README.md
├── data/
│   └── seed.json           # Seed subjects, exams, units, experiments, resources
├── instance/
│   └── study_planner.db    # SQLite DB (created on first run)
├── static/
│   ├── css/
│   │   └── style.css       # Styles (light/dark theme, responsive)
│   ├── js/
│   │   └── app.js          # Theme toggle, menu, progress toggles
│   └── resources/          # PDF files (lab manuals, notes, papers)
│       └── .gitkeep
└── templates/
    ├── base.html           # Shared layout (sidebar, topbar)
    ├── index.html          # Home dashboard
    ├── planner.html        # Priority planner
    ├── subject.html        # Semester subject detail
    ├── external.html       # External/lab exam detail
    ├── login.html
    ├── register.html
    └── admin.html          # Admin management page
```

## Setup & run (Windows / PowerShell)

1. **Create and activate a virtual environment (recommended):**
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   ```

2. **Install dependencies:**
   ```powershell
   pip install -r requirements.txt
   ```

3. **Run the app:**
   ```powershell
   python app.py
   ```

4. Open http://127.0.0.1:5000 in your browser.

## Default admin account
- **Username:** `admin`
- **Password:** `admin123`

You can override these with environment variables before first run:
```powershell
$env:ADMIN_PASSWORD = "your-strong-password"
$env:SECRET_KEY = "a-random-secret"
python app.py
```

## How progress works
- Progress (unit/experiment completion) is saved to the database.
- For convenience, guests use a local `guest` student account automatically, so you can track progress without signing up. To keep progress under your own name, register a student account.
- Admins can edit exam details and upload PDFs from the **Admin** page.

## Adding/updating content
- **Seed data:** edit `data/seed.json` (used only when the database is first created).
- **PDFs:** place files in `static/resources/` and reference them by path like `/static/resources/yourfile.pdf`, or upload them via the Admin page.
- **To reseed from scratch:** stop the app, delete `instance/study_planner.db`, then run `python app.py` again.

## API routes (used by the frontend)
- `GET /api/subjects` — list subjects with progress and countdown
- `GET /api/plan` — priority-ranked subjects + day-by-day plan
- `POST /api/progress/unit/<id>` — toggle a unit's completion
- `POST /api/progress/experiment/<id>` — toggle an experiment's completion
- `GET /api/progress/overall` — overall and per-subject progress summary

## Notes
- The included PDF links point to `static/resources/*.pdf`. Add your real PDFs there (or upload via Admin) to make the links work.
- This is a local/dev-friendly app. For production, set a strong `SECRET_KEY`, change the admin password, and run behind a proper WSGI server.
