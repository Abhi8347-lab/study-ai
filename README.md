# STUDYFLOW AI – GRIET Student Academic Portal

A production-minded, AI-powered student study planner and academic resource management portal built around the **GRIET B.Tech Academic Credit System**.

## Key Features

- **Dual-Interface Architecture**:
  - **Student Portal (Public)**: Lightweight name-only entry, dashboard, subject-wise unit pages, class notes viewer/downloader, practice questions & previous mid papers, semester & external practical timetables (list + calendar), external practical labs (ECL, FWE, EWS), GRIET credit priority engine, AI study planner, automatic rescheduling, and personal progress tracker.
  - **Admin Portal (Protected)**: Server-side authenticated control center for uploading/replacing/deleting PDFs, managing subjects/units/GRIET credits, editing exam timetables, monitoring currently active students, and Super Admin invitation sharing & revocation.
- **Built-in PDF.js Viewer & ChatGPT Integration**: View PDFs inside the browser, extract text on the server, and launch prefilled ChatGPT Summary or Revision Material prompts with a copy-prompt fallback and honest file-attachment guidance.
- **GRIET Credit-Based Priority Engine & Auto-Rescheduler**: Ranks subjects using credits, exam proximity, remaining syllabus, difficulty, uploaded practice sets, and daily study hours, and automatically reschedules missed tasks into available future slots without overlapping completed work.

## Tech Stack

- **Backend**: Python, Flask, Flask-SQLAlchemy, Flask-Login, Flask-Migrate, Flask-WTF, Werkzeug
- **Database**: SQLite (local dev) / PostgreSQL (`DATABASE_URL` in production)
- **Frontend**: HTML5, CSS3 (Light + Dark mode), Vanilla JavaScript, PDF.js, Chart.js
- **AI & PDF**: OpenAI API (optional server-side `OPENAI_API_KEY`), `pypdf`

## Quick Start (Local)

1. Install dependencies:
   ```bash
   python -m pip install -r requirements.txt
   ```
2. Copy `.env.example` to `.env` and configure `SECRET_KEY` and optional `SUPER_ADMIN_PASSWORD` / `OPENAI_API_KEY`.
3. Run the application:
   ```bash
   python run.py
   ```
4. Open `http://localhost:5000` for the Student Portal, or `http://localhost:5000/auth/login` (`/auth/setup` on first run if `SUPER_ADMIN_PASSWORD` is not set).

## Deploying on Vercel

This repository includes [api/index.py](api/index.py) and [vercel.json](vercel.json) for Vercel Python serverless deployment.

1. Push this folder to a GitHub repository and import the repository in Vercel.
2. Provision an external **PostgreSQL** database (e.g. Neon, Supabase, or Vercel Postgres). Vercel's serverless filesystem is ephemeral, so local SQLite cannot persist across invocations.
3. Add these **Environment Variables** in Vercel Project Settings:
   - `FLASK_ENV=production`
   - `SECRET_KEY=<long-random-secret-key>`
   - `DATABASE_URL=postgresql+psycopg2://...`
   - `SUPER_ADMIN_USERNAME=superadmin`
   - `SUPER_ADMIN_EMAIL=your-email@example.com`
   - `SUPER_ADMIN_PASSWORD=<strong-password>`
   - `OPENAI_API_KEY=<optional-openai-key>`
4. **Serverless PDF Persistence**: On Vercel (`VERCEL` env var set), StudyFlow AI automatically sets `STORE_PDF_IN_DB=true` so uploaded PDFs are stored in PostgreSQL (`resource_blobs`) and served even across cold starts. Note that Vercel serverless functions enforce a **4.5 MB** request body limit per upload.

## Running Tests

```bash
python -m pytest -v
```
