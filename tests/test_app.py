import io
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


@pytest.fixture()
def test_env(tmp_path, monkeypatch):
    """Create an isolated app instance with its own temp DB and upload dir."""
    persist_dir = tmp_path / "persist"
    persist_dir.mkdir()
    monkeypatch.setenv("DATA_DIR_PATH", str(persist_dir))
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("VERCEL", raising=False)
    monkeypatch.delenv("BLOB_READ_WRITE_TOKEN", raising=False)
    monkeypatch.delenv("BLOB_STORE_ID", raising=False)
    monkeypatch.setenv("ADMIN_PASSWORD", "admin123")
    monkeypatch.setenv("SECRET_KEY", "test-secret-key")

    # Reload app module cleanly for isolated config
    if "app" in sys.modules:
        del sys.modules["app"]
    import app as study_app

    study_app.app.config["TESTING"] = True
    return study_app, persist_dir


def login_admin(client):
    return client.post(
        "/login",
        data={"username": "admin", "password": "admin123"},
        follow_redirects=True,
    )


def test_admin_auth_and_student_access(test_env):
    study_app, _ = test_env
    client = study_app.app.test_client()

    # Unauthenticated /admin redirects to login
    resp = client.get("/admin", follow_redirects=False)
    assert resp.status_code == 302
    assert "/login" in resp.headers["Location"]

    # Student cannot access /admin
    client.post("/enter", data={"display_name": "Alice"})
    resp = client.get("/admin", follow_redirects=False)
    assert resp.status_code == 302
    assert "/login" in resp.headers["Location"]

    # Registered student user gets redirected away from /admin
    client.post("/register", data={"username": "alice_stu", "password": "pw1234"})
    resp_stu = client.get("/admin", follow_redirects=False)
    assert resp_stu.status_code == 302
    assert "/index" in resp_stu.headers["Location"]

    # Open redirect protection on /login and /enter
    r_open = client.post(
        "/enter",
        data={"display_name": "Alice", "next_url": "//evil.example.com"},
        follow_redirects=False,
    )
    assert r_open.headers["Location"].endswith("/dashboard")

    # Admin login succeeds
    r_admin = login_admin(client)
    assert r_admin.status_code == 200
    r_page = client.get("/admin")
    assert r_page.status_code == 200
    assert b"Admin Panel" in r_page.data


def test_student_views_and_edit_subject(test_env):
    study_app, _ = test_env
    client = study_app.app.test_client()
    login_admin(client)

    with study_app.app.app_context():
        ma301 = study_app.Subject.query.filter_by(code="MA301").first()
        ma_id = ma301.id
        unit_id = ma301.units[0].id

    # Edit subject with empty optional fields (previously crashed on None.strip())
    r_edit = client.post(
        f"/admin/subject/{ma_id}/edit",
        data={"name": "Engg Math III", "credits": "4", "exam_date": "", "exam_time": "", "venue": ""},
        follow_redirects=True,
    )
    assert r_edit.status_code == 200
    assert b"Updated MA301" in r_edit.data

    # Upload notes & verify student subject page shows Open + Download links
    client.post(
        "/admin/upload",
        data={
            "subject_id": str(ma_id),
            "kind": "unit_notes",
            "unit_id": str(unit_id),
            "file": (io.BytesIO(b"%PDF-1.4 notes"), "notes.pdf"),
        },
        content_type="multipart/form-data",
        follow_redirects=True,
    )

    # Normal student views subject, external lab, planner, and APIs
    client.get("/logout")
    client.post("/enter", data={"display_name": "StudentOne"})
    r_sub = client.get("/subject/MA301")
    assert r_sub.status_code == 200
    assert b"Open Notes" in r_sub.data
    assert b"?download=1" in r_sub.data
    assert client.get("/external/ECL").status_code == 200
    assert client.get("/planner").status_code == 200
    assert client.get("/api/subjects").status_code == 200
    assert client.get("/api/plan").status_code == 200
    assert client.get("/api/progress/overall").status_code == 200


def test_upload_open_download_and_formats(test_env):
    study_app, persist_dir = test_env
    client = study_app.app.test_client()
    login_admin(client)

    with study_app.app.app_context():
        sem_subj = study_app.Subject.query.filter_by(type="semester").first()
        ext_subj = study_app.Subject.query.filter_by(type="external").first()
        unit = sem_subj.units[0]
        sem_id, ext_id, unit_id = sem_subj.id, ext_subj.id, unit.id

    # 1. Upload PDF unit notes (using new 'file' field)
    pdf_bytes = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n"
    resp = client.post(
        "/admin/upload",
        data={
            "subject_id": str(sem_id),
            "kind": "unit_notes",
            "unit_id": str(unit_id),
            "file": (io.BytesIO(pdf_bytes), "unit1_notes.pdf"),
        },
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert resp.status_code == 200
    assert b"Uploaded &#39;unit1_notes.pdf&#39; successfully." in resp.data or b"Uploaded 'unit1_notes.pdf' successfully." in resp.data

    with study_app.app.app_context():
        unit_refreshed = study_app.db.session.get(study_app.Unit, unit_id)
        notes_path = unit_refreshed.notes_pdf
        assert notes_path and notes_path.startswith("/resources/")
        sf = study_app.StoredFile.query.filter_by(stored_name=notes_path.split("/")[-1]).first()
        assert sf is not None
        assert sf.original_name == "unit1_notes.pdf"
        assert sf.size_bytes == len(pdf_bytes)
        assert (persist_dir / "resources" / sf.stored_name).is_file()

    # Open inline & Download attachment
    open_resp = client.get(notes_path)
    assert open_resp.status_code == 200
    assert open_resp.data == pdf_bytes
    assert "application/pdf" in open_resp.headers["Content-Type"]

    dl_resp = client.get(notes_path + "?download=1")
    assert dl_resp.status_code == 200
    assert dl_resp.data == pdf_bytes
    assert "attachment" in dl_resp.headers.get("Content-Disposition", "")
    assert "unit1_notes.pdf" in dl_resp.headers.get("Content-Disposition", "")

    # 2. Upload DOCX lab manual using legacy 'pdf' field name & non-ASCII filename
    docx_bytes = b"PK\x03\x04fake-docx-content"
    resp2 = client.post(
        "/admin/upload",
        data={
            "subject_id": str(ext_id),
            "kind": "lab_manual",
            "pdf": (io.BytesIO(docx_bytes), "लैब_manual.docx"),
        },
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert resp2.status_code == 200
    assert b"successfully" in resp2.data

    with study_app.app.app_context():
        ext_refreshed = study_app.db.session.get(study_app.Subject, ext_id)
        assert ext_refreshed.lab_manual_pdf.endswith(".docx")
        manual_path = ext_refreshed.lab_manual_pdf

    assert client.get(manual_path).data == docx_bytes
    assert "attachment" in client.get(manual_path + "?download=1").headers.get("Content-Disposition", "")

    # 3. Upload practice resource (PNG) & delete resource
    png_bytes = b"\x89PNG\r\n\x1a\nfake-png"
    resp3 = client.post(
        "/admin/upload",
        data={
            "subject_id": str(sem_id),
            "kind": "resource_practice",
            "title": "Formula Sheet",
            "file": (io.BytesIO(png_bytes), "formulas.png"),
        },
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert resp3.status_code == 200

    with study_app.app.app_context():
        res_obj = study_app.Resource.query.filter_by(subject_id=sem_id, title="Formula Sheet").first()
        assert res_obj is not None
        res_id = res_obj.id
        res_link = res_obj.link

    assert client.get(res_link).data == png_bytes
    del_res = client.post(f"/admin/resource/{res_id}/delete", follow_redirects=True)
    assert del_res.status_code == 200
    assert client.get(res_link).status_code == 404

    # 4. Reject unsupported file formats and empty files
    bad_resp = client.post(
        "/admin/upload",
        data={
            "subject_id": str(sem_id),
            "kind": "resource_mid",
            "file": (io.BytesIO(b"<script>alert(1)</script>"), "xss.html"),
        },
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert bad_resp.status_code == 200
    assert b"Unsupported file format" in bad_resp.data

    empty_resp = client.post(
        "/admin/upload",
        data={
            "subject_id": str(sem_id),
            "kind": "resource_mid",
            "file": (io.BytesIO(b""), "empty.pdf"),
        },
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert empty_resp.status_code == 200
    assert b"Uploaded file is empty" in empty_resp.data


def test_subject_deletion_and_cascade_integrity(test_env):
    study_app, persist_dir = test_env
    client = study_app.app.test_client()

    # Student marks progress on ECL (subject 6) and MA301 (subject 1)
    client.post("/enter", data={"display_name": "Tester"})
    with study_app.app.app_context():
        ecl = study_app.Subject.query.filter_by(code="ECL").first()
        ma301 = study_app.Subject.query.filter_by(code="MA301").first()
        ecl_id = ecl.id
        ecl_exp_id = ecl.experiments[0].id
        ma_unit_id = ma301.units[0].id

    assert client.post(f"/api/progress/experiment/{ecl_exp_id}").status_code == 200
    assert client.post(f"/api/progress/unit/{ma_unit_id}").status_code == 200

    # Admin logs in, uploads a manual to ECL, then deletes ECL
    login_admin(client)
    client.post(
        "/admin/upload",
        data={
            "subject_id": str(ecl_id),
            "kind": "lab_manual",
            "file": (io.BytesIO(b"%PDF-1.4 ecl"), "ecl.pdf"),
        },
        content_type="multipart/form-data",
        follow_redirects=True,
    )

    with study_app.app.app_context():
        ecl_link = study_app.db.session.get(study_app.Subject, ecl_id).lab_manual_pdf
        assert ecl_link is not None

    # GET to delete URL should safely redirect with warning instead of 405
    get_del = client.get(f"/admin/subject/{ecl_id}/delete", follow_redirects=True)
    assert get_del.status_code == 200
    assert b"Use the Delete button" in get_del.data

    # POST to delete ECL (like /admin/subject/6/delete)
    del_resp = client.post(f"/admin/subject/{ecl_id}/delete", follow_redirects=True)
    assert del_resp.status_code == 200
    assert b"Deleted ECL" in del_resp.data

    with study_app.app.app_context():
        assert study_app.db.session.get(study_app.Subject, ecl_id) is None
        assert study_app.Experiment.query.filter_by(subject_id=ecl_id).count() == 0
        assert study_app.ExperimentProgress.query.filter_by(experiment_id=ecl_exp_id).count() == 0
        # Uploaded file was also cleaned up
        stored_name = ecl_link.split("/")[-1]
        assert study_app.StoredFile.query.filter_by(stored_name=stored_name).first() is None
        assert not (persist_dir / "resources" / stored_name).exists()
        # Other subject progress remains intact
        assert study_app.UnitProgress.query.filter_by(unit_id=ma_unit_id, completed=True).count() == 1

    # Deleting non-existent subject does not 500
    missing_resp = client.post(f"/admin/subject/{ecl_id}/delete", follow_redirects=True)
    assert missing_resp.status_code == 200
    assert b"Subject not found" in missing_resp.data

    # DELETE method via JSON works too
    client.post(
        "/admin/subject/add",
        data={"code": "TMP101", "name": "Temp Subject", "type": "semester", "credits": "3"},
        follow_redirects=True,
    )
    with study_app.app.app_context():
        tmp_id = study_app.Subject.query.filter_by(code="TMP101").first().id
    json_del = client.delete(
        f"/admin/subject/{tmp_id}/delete",
        headers={"Accept": "application/json"},
    )
    assert json_del.status_code == 200
    assert json_del.get_json()["ok"] is True


def test_dashboard_no_exam_date_and_no_reseed_after_delete_all(test_env):
    study_app, _ = test_env
    client = study_app.app.test_client()
    login_admin(client)

    # Add subject WITHOUT exam_date (previously caused TypeError on /dashboard)
    add_resp = client.post(
        "/admin/subject/add",
        data={"code": "CS499", "name": "Elective Seminar", "type": "semester", "credits": "2"},
        follow_redirects=True,
    )
    assert add_resp.status_code == 200
    dash_resp = client.get("/dashboard")
    assert dash_resp.status_code == 200
    assert b"CS499" in dash_resp.data

    # Delete ALL subjects and ensure seed_database() does NOT re-seed
    with study_app.app.app_context():
        all_ids = [s.id for s in study_app.Subject.query.all()]
    for sid in all_ids:
        client.post(f"/admin/subject/{sid}/delete")

    with study_app.app.app_context():
        assert study_app.Subject.query.count() == 0
        study_app.seed_database()
        assert study_app.Subject.query.count() == 0


def test_vercel_db_and_blob_storage_modes(tmp_path, monkeypatch):
    # Test 1: Vercel + DATABASE_URL (DB-backed StoredFile persistence)
    db_path = tmp_path / "pg_sim.db"
    monkeypatch.delenv("DATA_DIR_PATH", raising=False)
    monkeypatch.setenv("VERCEL", "1")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_path.as_posix()}")
    monkeypatch.delenv("BLOB_READ_WRITE_TOKEN", raising=False)

    if "app" in sys.modules:
        del sys.modules["app"]
    import app as study_app

    study_app.app.config["TESTING"] = True
    client = study_app.app.test_client()
    login_admin(client)

    with study_app.app.app_context():
        s = study_app.Subject.query.filter_by(type="external").first()
        sid = s.id

    payload = b"%PDF-1.4\npersistent-db-blob"
    r = client.post(
        "/admin/upload",
        data={
            "subject_id": str(sid),
            "kind": "lab_manual",
            "file": (io.BytesIO(payload), "db_manual.pdf"),
        },
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert r.status_code == 200
    with study_app.app.app_context():
        s2 = study_app.db.session.get(study_app.Subject, sid)
        sf = study_app.StoredFile.query.filter_by(stored_name=s2.lab_manual_pdf.split("/")[-1]).first()
        assert sf.storage_backend == "db"
        assert sf.data == payload
        link = s2.lab_manual_pdf

    assert client.get(link).data == payload
    assert client.get(link + "?download=1").data == payload

    # Test 2: Vercel Blob mode (mocked vercel.blob.sync)
    monkeypatch.setenv("BLOB_READ_WRITE_TOKEN", "vercel_blob_rw_test_123")
    blob_store = {}

    def fake_put_blob(pathname, body, **kwargs):
        url = f"https://test.public.blob.vercel-storage.com/{pathname}"
        blob_store[url] = body
        return SimpleNamespace(
            url=url,
            download_url=url + "?download=1",
            pathname=pathname,
            content_type=kwargs.get("content_type", "application/pdf"),
            content_disposition="inline",
            etag="etag1",
        )

    def fake_get_blob(url, **kwargs):
        return SimpleNamespace(body=blob_store[url], metadata=None)

    def fake_delete_blob(url, **kwargs):
        blob_store.pop(url, None)

    with patch("vercel.blob.sync.put_blob", side_effect=fake_put_blob), patch(
        "vercel.blob.sync.get_blob", side_effect=fake_get_blob
    ), patch("vercel.blob.sync.delete_blob", side_effect=fake_delete_blob):
        r_blob = client.post(
            "/admin/upload",
            data={
                "subject_id": str(sid),
                "kind": "lab_manual",
                "file": (io.BytesIO(b"%PDF-1.4\nvercel-blob-bytes"), "blob_manual.pdf"),
            },
            content_type="multipart/form-data",
            follow_redirects=True,
        )
        assert r_blob.status_code == 200
        with study_app.app.app_context():
            s3 = study_app.db.session.get(study_app.Subject, sid)
            sf3 = study_app.StoredFile.query.filter_by(stored_name=s3.lab_manual_pdf.split("/")[-1]).first()
            assert sf3.storage_backend == "vercel_blob"
            assert sf3.blob_url in blob_store
            blob_link = s3.lab_manual_pdf

        # Inline redirects to Blob CDN URL
        r_inline = client.get(blob_link, follow_redirects=False)
        assert r_inline.status_code == 302
        assert "blob.vercel-storage.com" in r_inline.headers["Location"]

        # Download streams with Content-Disposition: attachment
        r_dl = client.get(blob_link + "?download=1")
        assert r_dl.status_code == 200
        assert r_dl.data == b"%PDF-1.4\nvercel-blob-bytes"
        assert "attachment" in r_dl.headers.get("Content-Disposition", "")

        # Deleting subject deletes Vercel Blob too
        client.post(f"/admin/subject/{sid}/delete", follow_redirects=True)
        assert len(blob_store) == 0
