import io
from flask import Blueprint, abort, jsonify, render_template, send_file
from flask_login import current_user
from app.extensions import db
from app.models import Admin, StudyResource
from app.services.ai_service import (
    build_chatgpt_revision_payload,
    build_chatgpt_summary_payload,
)
from app.services.pdf_service import FileValidationError, safe_abs_path
from app.utils.security import get_current_student_session, log_student_activity

resources_bp = Blueprint("resources", __name__)


def _is_admin_logged_in() -> bool:
    return (
        current_user.is_authenticated
        and isinstance(current_user._get_current_object(), Admin)
        and current_user.is_active
    )


def _get_accessible_resource(resource_id: int) -> StudyResource:
    res = StudyResource.query.get_or_404(resource_id)
    if not res.is_published and not _is_admin_logged_in():
        abort(403)
    return res


@resources_bp.route("/resources/<int:resource_id>/viewer")
def viewer(resource_id: int):
    student = get_current_student_session(touch=True)
    is_admin = _is_admin_logged_in()
    if not student and not is_admin:
        from flask import redirect, request, url_for

        return redirect(url_for("student.welcome", next=request.path))

    res = _get_accessible_resource(resource_id)
    if student:
        log_student_activity(
            student,
            "view_resource",
            f"Viewed {res.title}",
            resource_id=res.id,
        )

    summary_payload = build_chatgpt_summary_payload(res)
    revision_payload = build_chatgpt_revision_payload(res)

    return render_template(
        "student/pdf_viewer.html",
        student=student,
        is_admin=is_admin,
        resource=res,
        summary_payload=summary_payload,
        revision_payload=revision_payload,
    )


def _send_resource_pdf(res: StudyResource, as_attachment: bool):
    try:
        abs_path = safe_abs_path(res.stored_rel_path)
    except FileValidationError:
        abs_path = None

    if abs_path and abs_path.exists():
        response = send_file(
            str(abs_path),
            mimetype="application/pdf",
            as_attachment=as_attachment,
            download_name=res.original_filename,
        )
    elif res.blob and res.blob.data:
        response = send_file(
            io.BytesIO(res.blob.data),
            mimetype="application/pdf",
            as_attachment=as_attachment,
            download_name=res.original_filename,
        )
    else:
        abort(404)

    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@resources_bp.route("/resources/<int:resource_id>/stream")
def stream_pdf(resource_id: int):
    student = get_current_student_session(touch=False)
    if not student and not _is_admin_logged_in():
        abort(401)
    res = _get_accessible_resource(resource_id)
    return _send_resource_pdf(res, as_attachment=False)


@resources_bp.route("/resources/<int:resource_id>/download")
def download_pdf(resource_id: int):
    student = get_current_student_session(touch=True)
    if not student and not _is_admin_logged_in():
        abort(401)
    res = _get_accessible_resource(resource_id)

    res.download_count = (res.download_count or 0) + 1
    db.session.commit()
    if student:
        log_student_activity(
            student,
            "download_resource",
            f"Downloaded {res.title}",
            resource_id=res.id,
        )

    return _send_resource_pdf(res, as_attachment=True)


@resources_bp.route("/api/resources/<int:resource_id>/chatgpt/<mode>")
def chatgpt_prompt_api(resource_id: int, mode: str):
    student = get_current_student_session(touch=True)
    if not student and not _is_admin_logged_in():
        return jsonify({"error": "Authentication or student session required."}), 401
    res = _get_accessible_resource(resource_id)

    if mode == "summary":
        payload = build_chatgpt_summary_payload(res)
    elif mode == "revision":
        payload = build_chatgpt_revision_payload(res)
    else:
        return jsonify({"error": "Invalid mode. Use summary or revision."}), 400

    if student:
        log_student_activity(
            student,
            "open_chatgpt",
            f"Prepared ChatGPT {mode} prompt for {res.title}",
            resource_id=res.id,
        )
    return jsonify(payload)
