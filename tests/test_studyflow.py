import io
import os
import re
import tempfile
from datetime import date, timedelta
import pytest
from app import create_app
from app.extensions import db
from app.models import (
    Admin,
    Examination,
    StudyResource,
    StudyTask,
    Subject,
    Unit,
    UserSession,
)
from app.utils.security import clear_rate_limits


def _make_valid_pdf_bytes(text: str = "Water Technology Hardness EDTA Reverse Osmosis") -> bytes:
    """Builds a minimal valid PDF byte stream."""
    content = (
        "%PDF-1.4\n"
        "1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n"
        "2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n"
        "3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 300 144] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >> endobj\n"
        f"4 0 obj << /Length {len(text) + 33} >> stream\nBT /F1 12 Tf 20 100 Td ({text}) Tj ET\nendstream endobj\n"
        "5 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n"
        "xref\n0 6\n0000000000 65535 f \n"
        "trailer << /Size 6 /Root 1 0 R >>\nstartxref\n0\n%%EOF"
    )
    return content.encode("latin-1")


@pytest.fixture
def app_ctx():
    clear_rate_limits()
    with tempfile.TemporaryDirectory() as tmpdir:
        os.environ["UPLOAD_FOLDER"] = tmpdir
        os.environ["SUPER_ADMIN_USERNAME"] = "owner"
        os.environ["SUPER_ADMIN_EMAIL"] = "owner@griet.edu"
        os.environ["SUPER_ADMIN_PASSWORD"] = "OwnerStrongPass123!"
        app = create_app("testing")
        app.config["UPLOAD_FOLDER"] = tmpdir
        yield app
        with app.app_context():
            db.session.remove()
            db.drop_all()


def _login_super_admin(client):
    return client.post(
        "/auth/login",
        data={"identifier": "owner", "password": "OwnerStrongPass123!"},
        follow_redirects=True,
    )


def test_01_student_entry_and_persistence(app_ctx):
    client = app_ctx.test_client()
    resp = client.get("/")
    assert resp.status_code == 200
    assert b"Welcome to StudyFlow AI" in resp.data
    assert b"Enter your name to access your academic dashboard." in resp.data

    enter = client.post("/enter", data={"display_name": "Aarav Sharma"}, follow_redirects=True)
    assert enter.status_code == 200
    assert b"Aarav Sharma" in enter.data

    # Refreshing dashboard preserves student session
    refresh = client.get("/dashboard")
    assert refresh.status_code == 200
    assert b"Aarav Sharma" in refresh.data


def test_02_05_06_admin_security_and_student_restrictions(app_ctx):
    student_client = app_ctx.test_client()
    student_client.post("/enter", data={"display_name": "Riya"}, follow_redirects=True)

    # Workflow 6: Unauthorised user cannot access admin dashboard
    resp = student_client.get("/admin/", follow_redirects=False)
    assert resp.status_code in (302, 401, 403)

    # Workflow 5: Student cannot upload official notes
    with app_ctx.app_context():
        chem = Subject.query.filter_by(slug="chemistry").first()
    upload_attempt = student_client.post(
        "/admin/notes",
        data={
            "subject_id": chem.id,
            "category": "class_notes",
            "title": "Unauthorized Note",
            "pdf_file": (io.BytesIO(_make_valid_pdf_bytes()), "hack.pdf"),
        },
        follow_redirects=False,
    )
    assert upload_attempt.status_code in (302, 401, 403)
    with app_ctx.app_context():
        assert StudyResource.query.count() == 0

    # Workflow 2: Valid admin login works
    admin_client = app_ctx.test_client()
    login_resp = _login_super_admin(admin_client)
    assert login_resp.status_code == 200
    assert b"Admin Dashboard" in login_resp.data


def test_03_04_11_admin_uploads_notes_student_downloads_and_chatgpt(app_ctx):
    admin_client = app_ctx.test_client()
    _login_super_admin(admin_client)

    with app_ctx.app_context():
        chem = Subject.query.filter_by(slug="chemistry").first()
        unit1 = Unit.query.filter_by(subject_id=chem.id, unit_number=1).first()

    # Workflow 3: Admin uploads Chemistry Unit 1 notes
    resp = admin_client.post(
        "/admin/notes",
        data={
            "subject_id": chem.id,
            "unit_id": unit1.id,
            "category": "class_notes",
            "title": "Class Notes - Water Technology",
            "description": "Hardness and RO",
            "is_published": "on",
            "pdf_file": (io.BytesIO(_make_valid_pdf_bytes()), "Water_Technology.pdf"),
        },
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert resp.status_code == 200
    assert b"Class Notes - Water Technology" in resp.data

    with app_ctx.app_context():
        res = StudyResource.query.first()
        assert res is not None
        assert "subjects/chemistry/unit_1" in res.stored_rel_path
        res_id = res.id

    # Reject non-PDF spoofed upload
    bad_upload = admin_client.post(
        "/admin/notes",
        data={
            "subject_id": chem.id,
            "unit_id": unit1.id,
            "category": "class_notes",
            "title": "Fake PDF",
            "pdf_file": (io.BytesIO(b"not a pdf"), "evil.pdf"),
        },
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert b"not a valid PDF" in bad_upload.data
    with app_ctx.app_context():
        assert StudyResource.query.count() == 1

    # Workflow 4: Another student can see and download those notes
    student2 = app_ctx.test_client()
    student2.post("/enter", data={"display_name": "Karthik"}, follow_redirects=True)
    notes_page = student2.get("/notes")
    assert b"Class Notes - Water Technology" in notes_page.data
    assert b"Upload Notes" not in notes_page.data  # Student must never see upload button
    assert b"/admin/notes" not in notes_page.data

    dl = student2.get(f"/resources/{res_id}/download")
    assert dl.status_code == 200
    assert dl.data.startswith(b"%PDF-")

    # Workflow 11: Student opens ChatGPT summary and revision options
    summary_api = student2.get(f"/api/resources/{res_id}/chatgpt/summary")
    assert summary_api.status_code == 200
    payload = summary_api.get_json()
    assert "Engineering Chemistry" in payload["prompt"]
    assert "Unit 1" in payload["prompt"]
    assert "chatgpt.com" in payload["chatgpt_url"]
    assert "cannot auto" in payload["limitation_notice"].lower() or "not private pdf" in payload["limitation_notice"].lower()

    rev_api = student2.get(f"/api/resources/{res_id}/chatgpt/revision")
    assert rev_api.status_code == 200
    assert "revision" in rev_api.get_json()["prompt"].lower()


def test_07_08_super_admin_invite_and_revoke(app_ctx):
    super_client = app_ctx.test_client()
    _login_super_admin(super_client)

    # Workflow 7: Super Admin invites another admin
    inv_resp = super_client.post(
        "/admin/administrators",
        data={
            "action": "create_invite",
            "label": "FWE Faculty",
            "invited_email": "fwe@griet.edu",
            "expires_hours": "24",
            "can_manage_notes": "on",
            "can_manage_practicals": "on",
        },
        follow_redirects=True,
    )
    assert inv_resp.status_code == 200
    match = re.search(r"/auth/invite/([A-Za-z0-9_-]+)", inv_resp.data.decode("utf-8"))
    assert match is not None
    token = match.group(1)

    # Invited admin accepts invite & creates credentials
    invited_client = app_ctx.test_client()
    accept_resp = invited_client.post(
        f"/auth/invite/{token}",
        data={
            "display_name": "Prof. Rao",
            "username": "profrao",
            "email": "fwe@griet.edu",
            "password": "FacultyPassword123!",
            "confirm_password": "FacultyPassword123!",
        },
        follow_redirects=True,
    )
    assert accept_resp.status_code == 200
    assert b"Admin Dashboard" in accept_resp.data

    # Single-use token cannot be reused
    reuse = app_ctx.test_client().get(f"/auth/invite/{token}")
    assert reuse.status_code == 400

    # Invited admin cannot access Manage Administrators (Super Admin only)
    assert invited_client.get("/admin/administrators").status_code == 403

    # Workflow 8: Super Admin revokes invited admin access
    with app_ctx.app_context():
        prof = Admin.query.filter_by(username="profrao").first()
        prof_id = prof.id

    rev_resp = super_client.post(
        "/admin/administrators",
        data={"action": "toggle_admin", "admin_id": prof_id},
        follow_redirects=True,
    )
    assert rev_resp.status_code == 200
    assert b"revoked" in rev_resp.data.lower()

    with app_ctx.app_context():
        prof = db.session.get(Admin, prof_id)
        assert prof.is_active is False

    # Revoked admin can no longer access admin dashboard
    assert invited_client.get("/admin/").status_code in (302, 401, 403)


def test_09_10_15_unit_progress_isolation_and_persistence(app_ctx):
    s1 = app_ctx.test_client()
    s1.post("/enter", data={"display_name": "Student One"}, follow_redirects=True)

    s2 = app_ctx.test_client()
    s2.post("/enter", data={"display_name": "Student Two"}, follow_redirects=True)

    with app_ctx.app_context():
        chem = Subject.query.filter_by(slug="chemistry").first()
        u1 = Unit.query.filter_by(subject_id=chem.id, unit_number=1).first()
        chem_slug = chem.slug
        u1_id = u1.id

    # Workflow 9 & 10: Student 1 marks Unit 1 completed
    toggle = s1.post(f"/api/progress/unit/{u1_id}/toggle")
    assert toggle.status_code == 200
    data = toggle.get_json()
    assert data["is_completed"] is True
    assert data["subject_done"] == 1

    # Workflow 15: Persists after page refresh for Student 1
    p1 = s1.get("/progress")
    assert b"1" in p1.data

    # Student 2's progress remains independent (0 completed)
    p2 = s2.get(f"/subjects/{chem_slug}")
    assert b"0 / 5 units completed" in p2.data


def test_12_13_14_timetable_planner_and_rescheduling(app_ctx):
    client = app_ctx.test_client()
    client.post("/enter", data={"display_name": "Planner Student"}, follow_redirects=True)

    # Workflow 12: Timetable renders semester & external practicals
    tt = client.get("/timetable")
    assert tt.status_code == 200
    assert b"Semester Examinations" in tt.data
    assert b"External Practical Examinations" in tt.data
    assert b"Engineering Chemistry Lab (ECL)" in tt.data

    # Workflow 13: AI Planner generates priority-based schedule
    gen = client.post(
        "/planner/generate",
        data={"daily_study_hours": "4.0", "days_horizon": "5", "preferred_start_time": "18:00"},
        follow_redirects=True,
    )
    assert gen.status_code == 200
    assert b"GRIET Credit-Based Subject Priority Ranking" in gen.data

    with app_ctx.app_context():
        student = UserSession.query.filter_by(display_name="Planner Student").first()
        tasks = StudyTask.query.filter_by(student_session_id=student.id).all()
        assert len(tasks) > 0

        # Workflow 14: Unfinished past task is automatically rescheduled while completed task stays completed
        completed_task = tasks[0]
        completed_task.is_completed = True
        completed_id = completed_task.id
        missed_task = tasks[1]
        missed_task.is_completed = False
        missed_task.scheduled_date = date.today() - timedelta(days=2)
        missed_id = missed_task.id
        db.session.commit()

    resched = client.post("/planner/reschedule", follow_redirects=True)
    assert resched.status_code == 200

    with app_ctx.app_context():
        missed_task = db.session.get(StudyTask, missed_id)
        completed_task = db.session.get(StudyTask, completed_id)
        assert missed_task.scheduled_date >= date.today()
        assert missed_task.was_rescheduled is True
        assert completed_task.is_completed is True


def test_16_cross_student_isolation_active_students_and_practicals(app_ctx):
    # Student 1 enters and gets a study plan
    s1 = app_ctx.test_client()
    s1.post("/enter", data={"display_name": "Meera"}, follow_redirects=True)
    s1.post("/planner/generate", data={"daily_study_hours": "3.0", "days_horizon": "3"}, follow_redirects=True)
    s1.post("/api/student/heartbeat", json={"page": "/practicals"})

    with app_ctx.app_context():
        meera = UserSession.query.filter_by(display_name="Meera").first()
        meera_task = StudyTask.query.filter_by(student_session_id=meera.id).first()
        meera_task_id = meera_task.id
        meera_token = meera.session_token
        ecl = Subject.query.filter_by(slug="ecl").first()
        ecl_id = ecl.id

    # Student 2 cannot toggle Student 1's task
    s2 = app_ctx.test_client()
    s2.post("/enter", data={"display_name": "Vikram"}, follow_redirects=True)
    forbid = s2.post(f"/api/tasks/{meera_task_id}/toggle")
    assert forbid.status_code == 403

    # Practical progress works independently & practicals page loads
    prac_resp = s1.post(
        f"/api/progress/practical/{ecl_id}",
        json={"record_ready": True, "observation_ready": False},
    )
    assert prac_resp.status_code == 200
    assert prac_resp.get_json()["status"] == "In Progress"
    assert b"Engineering Chemistry Lab (ECL)" in s1.get("/practicals").data

    # Admin sees Active Students without exposing session_token
    admin_client = app_ctx.test_client()
    _login_super_admin(admin_client)
    active_page = admin_client.get("/admin/students")
    assert active_page.status_code == 200
    assert b"Meera" in active_page.data
    assert meera_token.encode("utf-8") not in active_page.data


def test_17_vercel_db_blob_fallback_when_ephemeral_file_missing(app_ctx):
    app_ctx.config["STORE_PDF_IN_DB"] = True
    admin_client = app_ctx.test_client()
    _login_super_admin(admin_client)

    with app_ctx.app_context():
        chem = Subject.query.filter_by(slug="chemistry").first()
        unit1 = Unit.query.filter_by(subject_id=chem.id, unit_number=1).first()

    resp = admin_client.post(
        "/admin/notes",
        data={
            "subject_id": chem.id,
            "unit_id": unit1.id,
            "category": "class_notes",
            "title": "Vercel Persisted Notes",
            "is_published": "on",
            "pdf_file": (io.BytesIO(_make_valid_pdf_bytes("Vercel Blob Content")), "vercel.pdf"),
        },
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert resp.status_code == 200

    with app_ctx.app_context():
        res = StudyResource.query.filter_by(title="Vercel Persisted Notes").first()
        assert res is not None and res.blob is not None
        res_id = res.id
        # Simulate Vercel cold start wiping /tmp disk file
        from app.services.pdf_service import delete_pdf_file

        delete_pdf_file(res.stored_rel_path)

    student = app_ctx.test_client()
    student.post("/enter", data={"display_name": "Cloud Student"}, follow_redirects=True)
    dl = student.get(f"/resources/{res_id}/download")
    assert dl.status_code == 200
    assert b"Vercel Blob Content" in dl.data


def test_18_admin_row_forms_valid_html_and_favicon_no_404(app_ctx):
    client = app_ctx.test_client()
    assert client.get("/favicon.ico", follow_redirects=True).status_code == 200

    admin_client = app_ctx.test_client()
    _login_super_admin(admin_client)

    subj_page = admin_client.get("/admin/subjects")
    assert subj_page.status_code == 200
    assert b"<tr>\n            <form" not in subj_page.data
    assert b'form="update-subj-' in subj_page.data

    tt_page = admin_client.get("/admin/timetables")
    assert tt_page.status_code == 200
    assert b'form="update-exam-' in tt_page.data

    with app_ctx.app_context():
        chem = Subject.query.filter_by(slug="chemistry").first()
        chem_id = chem.id
    units_page = admin_client.get(f"/admin/subjects/{chem_id}/units")
    assert units_page.status_code == 200
    assert b'form="update-unit-' in units_page.data

    save_resp = admin_client.post(
        "/admin/subjects",
        data={
            "action": "update_credit",
            "subject_id": chem_id,
            "name": "Engineering Chemistry",
            "credits": "3.5",
            "category": "BSC",
            "difficulty": "3",
        },
        follow_redirects=True,
    )
    assert save_resp.status_code == 200
    assert b"Updated GRIET credit details" in save_resp.data


def test_19_vercel_config_and_cold_start_resilience(monkeypatch):
    import json
    import tomllib
    import config as cfg_mod
    import app as app_pkg

    with open("pyproject.toml", "rb") as fh:
        pyproject = tomllib.load(fh)
    assert pyproject["tool"]["vercel"]["entrypoint"] == "api.index:app"
    deps = pyproject["project"]["dependencies"]
    assert any(d.startswith("Flask==") for d in deps)
    assert any(d.startswith("psycopg2-binary") for d in deps)

    with open("vercel.json", "r", encoding="utf-8") as fh:
        vercel_cfg = json.load(fh)
    assert "api/index.py" in vercel_cfg["functions"]
    assert "config.py" in vercel_cfg["functions"]["api/index.py"]["includeFiles"]

    monkeypatch.setattr(cfg_mod, "IS_VERCEL", True)
    assert cfg_mod._normalize_database_url(' "postgres://u:p@host/db" ') == "postgresql+psycopg2://u:p@host/db"
    assert cfg_mod._normalize_database_url("   ") == "sqlite:////tmp/studyflow.db"
    assert "connect_args" in cfg_mod._build_engine_options("postgresql+psycopg2://u:p@host/db")
    assert "connect_args" not in cfg_mod._build_engine_options("sqlite:////tmp/studyflow.db")

    # Simulate Vercel cold start where DB initialization fails transiently
    monkeypatch.setattr(app_pkg, "IS_VERCEL", True)

    def _boom(_app):
        raise RuntimeError("DB unreachable during cold start")

    monkeypatch.setattr(app_pkg, "_ensure_db_ready", _boom)
    vercel_app = create_app("production")
    resp = vercel_app.test_client().get("/")
    assert resp.status_code == 503
    assert b"Database Temporarily Unavailable" in resp.data


def test_20_render_proxy_csrf_recovery_and_secret_key_stability(monkeypatch, tmp_path):
    import config as cfg_mod

    # Ensure placeholder secret key is ignored and atomic file key stays stable
    monkeypatch.setenv("SECRET_KEY", "change-this-to-a-long-random-secret-key")
    monkeypatch.setattr(cfg_mod, "IS_VERCEL", False)
    monkeypatch.setattr(cfg_mod, "BASE_DIR", str(tmp_path))
    key1, from_env1 = cfg_mod._resolve_secret_key()
    key2, from_env2 = cfg_mod._resolve_secret_key()
    assert from_env1 is False and from_env2 is False
    assert key1 == key2 and len(key1) == 64

    monkeypatch.setenv("SECRET_KEY", "a-real-persistent-render-secret-key-12345")
    key3, from_env3 = cfg_mod._resolve_secret_key()
    assert from_env3 is True
    assert key3 == "a-real-persistent-render-secret-key-12345"

    # Build a production-like app with CSRF enabled behind Render HTTPS ProxyFix
    monkeypatch.setenv("RENDER", "true")
    monkeypatch.setattr(cfg_mod, "IS_RENDER", True)
    import app as app_pkg
    monkeypatch.setattr(app_pkg, "IS_RENDER", True)

    prod_app = create_app("production")
    prod_app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///:memory:"
    prod_app.config["WTF_CSRF_ENABLED"] = True

    https_headers = {
        "X-Forwarded-Proto": "https",
        "X-Forwarded-Host": "studyflow-ai.onrender.com",
        "X-Forwarded-For": "203.0.113.10",
    }
    client = prod_app.test_client()

    # 1. Initial GET sets Secure/HttpOnly/SameSite cookies and CSRF token
    get_resp = client.get("/", headers=https_headers)
    assert get_resp.status_code == 200
    match = re.search(rb'name="csrf_token"\s+value="([^"]+)"', get_resp.data)
    assert match is not None
    token = match.group(1).decode("utf-8")

    # 2. Valid POST with CSRF token succeeds behind Render ProxyFix
    enter_resp = client.post(
        "/enter",
        data={"display_name": "Render Student", "csrf_token": token},
        headers={**https_headers, "Referer": "https://studyflow-ai.onrender.com/"},
        follow_redirects=False,
    )
    assert enter_resp.status_code == 302
    assert "/dashboard" in enter_resp.headers["Location"]
    set_cookies = enter_resp.headers.getlist("Set-Cookie")
    assert any("HttpOnly" in c and "Secure" in c and "SameSite=Lax" in c for c in set_cookies)

    # 3. Expired/invalid CSRF token on HTML form redirects cleanly instead of 400 dead-end
    bad_form_resp = client.post(
        "/enter",
        data={"display_name": "Render Student", "csrf_token": "expired-token"},
        headers={**https_headers, "Referer": "https://studyflow-ai.onrender.com/"},
        follow_redirects=True,
    )
    assert bad_form_resp.status_code == 200
    assert b"Welcome to StudyFlow AI" in bad_form_resp.data
    assert b"Your form session expired" in bad_form_resp.data

    # 4. Expired/invalid CSRF token on AJAX POST returns fresh token & retry succeeds
    bad_api = client.post(
        "/api/student/heartbeat",
        json={"page": "/dashboard"},
        headers={**https_headers, "X-CSRFToken": "stale-token"},
    )
    assert bad_api.status_code == 400
    err_json = bad_api.get_json()
    assert err_json["csrf_expired"] is True
    fresh_token = err_json["csrf_token"]

    retry_api = client.post(
        "/api/student/heartbeat",
        json={"page": "/dashboard"},
        headers={**https_headers, "X-CSRFToken": fresh_token},
    )
    assert retry_api.status_code == 200
    assert retry_api.get_json()["active"] is True

    # 4b. HTML POST without Referer header (e.g. strict browser privacy policy) still succeeds with valid token
    no_ref_resp = client.post(
        "/enter",
        data={"display_name": "Privacy Browser Student", "csrf_token": fresh_token},
        headers=https_headers,
        follow_redirects=False,
    )
    assert no_ref_resp.status_code == 302
    assert "/dashboard" in no_ref_resp.headers["Location"]

    # 5. /api/csrf-token endpoint returns fresh token with no-store
    tok_resp = client.get("/api/csrf-token", headers=https_headers)
    assert tok_resp.status_code == 200
    assert "no-store" in tok_resp.headers.get("Cache-Control", "")
    assert tok_resp.get_json()["csrf_token"]


