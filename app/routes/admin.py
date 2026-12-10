from datetime import date, datetime, timedelta
import hashlib
import secrets
from flask import Blueprint, abort, current_app, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy import func
from app.extensions import db
from app.models import (
    Admin,
    AdminInvitation,
    Examination,
    ResourceBlob,
    SiteSetting,
    StudentActivity,
    StudyResource,
    Subject,
    SubjectCredit,
    Unit,
    UserSession,
    utcnow,
)
from app.services.pdf_service import (
    FileValidationError,
    delete_pdf_file,
    save_pdf_file,
    slugify_segment,
)
from app.utils.security import (
    admin_required,
    permission_required,
    super_admin_required,
)

admin_bp = Blueprint("admin", __name__, url_prefix="/admin")


def _active_window_seconds() -> int:
    return int(current_app.config.get("ACTIVE_STUDENT_WINDOW_SECONDS", 180))


@admin_bp.route("/")
@admin_required
def dashboard():
    window = _active_window_seconds()
    cutoff = utcnow() - timedelta(seconds=window)

    total_sessions = UserSession.query.count()
    active_students_count = UserSession.query.filter(
        UserSession.is_active.is_(True), UserSession.last_seen_at >= cutoff
    ).count()
    total_subjects = Subject.query.filter_by(is_active=True).count()
    total_pdfs = StudyResource.query.count()
    total_class_notes = StudyResource.query.filter_by(category="class_notes").count()
    total_practice_papers = StudyResource.query.filter(
        StudyResource.category.in_(["practice_questions", "previous_papers"])
    ).count()
    recent_resources = (
        StudyResource.query.order_by(StudyResource.created_at.desc()).limit(8).all()
    )
    active_students_list = (
        UserSession.query.filter(UserSession.is_active.is_(True), UserSession.last_seen_at >= cutoff)
        .order_by(UserSession.last_seen_at.desc())
        .limit(6)
        .all()
    )

    # Chart data: resources per category
    cat_counts = (
        db.session.query(StudyResource.category, func.count(StudyResource.id))
        .group_by(StudyResource.category)
        .all()
    )
    chart_labels = [StudyResource.RESOURCE_CATEGORIES.get(c, c) for c, _ in cat_counts]
    chart_values = [cnt for _, cnt in cat_counts]

    return render_template(
        "admin/dashboard.html",
        total_sessions=total_sessions,
        active_students_count=active_students_count,
        total_subjects=total_subjects,
        total_pdfs=total_pdfs,
        total_class_notes=total_class_notes,
        total_practice_papers=total_practice_papers,
        recent_resources=recent_resources,
        active_students_list=active_students_list,
        chart_labels=chart_labels,
        chart_values=chart_values,
    )


@admin_bp.route("/notes", methods=["GET", "POST"])
@admin_required
@permission_required("can_manage_notes")
def manage_notes():
    subjects = Subject.query.filter_by(is_active=True).order_by(Subject.subject_type, Subject.name).all()

    if request.method == "POST":
        subject_id = request.form.get("subject_id", type=int)
        unit_id = request.form.get("unit_id", type=int)
        category = (request.form.get("category") or "class_notes").strip()
        title = (request.form.get("title") or "").strip()
        description = (request.form.get("description") or "").strip()
        is_published = request.form.get("is_published", "on") == "on"
        pdf_file = request.files.get("pdf_file")

        subject = Subject.query.get(subject_id) if subject_id else None
        if not subject:
            flash("Please select a valid subject.", "danger")
            return redirect(url_for("admin.manage_notes"))

        if category not in StudyResource.RESOURCE_CATEGORIES:
            flash("Invalid resource category.", "danger")
            return redirect(url_for("admin.manage_notes"))

        if subject.subject_type == "practical" and not category.startswith("lab_"):
            flash("External practical subjects must use laboratory resource categories.", "warning")
            return redirect(url_for("admin.manage_notes"))

        unit = None
        if unit_id:
            unit = Unit.query.filter_by(id=unit_id, subject_id=subject.id).first()

        if not title:
            flash("Please enter a resource title.", "danger")
            return redirect(url_for("admin.manage_notes"))

        try:
            saved = save_pdf_file(
                file_storage=pdf_file,
                subject_slug=subject.slug,
                subject_type=subject.subject_type,
                category=category,
                unit_number=unit.unit_number if unit else None,
            )
        except FileValidationError as exc:
            flash(str(exc), "danger")
            return redirect(url_for("admin.manage_notes"))

        resource = StudyResource(
            subject_id=subject.id,
            unit_id=unit.id if unit else None,
            category=category,
            title=title,
            description=description,
            original_filename=saved["original_filename"],
            stored_rel_path=saved["stored_rel_path"],
            mime_type=saved["mime_type"],
            file_size_bytes=saved["file_size_bytes"],
            extracted_text=saved["extracted_text"],
            uploaded_by_id=current_user.id,
            is_published=is_published,
        )
        db.session.add(resource)
        db.session.flush()
        if saved.get("raw_bytes") is not None:
            db.session.add(ResourceBlob(resource_id=resource.id, data=saved["raw_bytes"]))
        db.session.commit()
        flash(f"Published '{resource.title}' under {subject.name}. Students can access it immediately.", "success")
        return redirect(url_for("admin.manage_notes"))

    # Filtering for Manage Notes table
    filter_subject = request.args.get("subject_id", type=int)
    filter_category = (request.args.get("category") or "").strip()
    search_q = (request.args.get("q") or "").strip()

    query = StudyResource.query
    if filter_subject:
        query = query.filter_by(subject_id=filter_subject)
    if filter_category:
        query = query.filter_by(category=filter_category)
    if search_q:
        query = query.filter(StudyResource.title.ilike(f"%{search_q}%"))

    resources = query.order_by(StudyResource.created_at.desc()).all()
    return render_template(
        "admin/notes.html",
        subjects=subjects,
        resources=resources,
        categories=StudyResource.RESOURCE_CATEGORIES,
        filter_subject=filter_subject,
        filter_category=filter_category,
        search_q=search_q,
    )


@admin_bp.route("/api/subjects/<int:subject_id>/units")
@admin_required
def subject_units_api(subject_id: int):
    subject = Subject.query.get_or_404(subject_id)
    return jsonify(
        {
            "subject_type": subject.subject_type,
            "units": [
                {"id": u.id, "unit_number": u.unit_number, "title": u.title}
                for u in subject.units
            ],
        }
    )


@admin_bp.route("/resources/<int:resource_id>/replace", methods=["POST"])
@admin_required
@permission_required("can_manage_notes")
def replace_resource(resource_id: int):
    res = StudyResource.query.get_or_404(resource_id)
    title = (request.form.get("title") or "").strip()
    description = (request.form.get("description") or "").strip()
    pdf_file = request.files.get("pdf_file")

    if title:
        res.title = title
    res.description = description

    if pdf_file and pdf_file.filename:
        try:
            saved = save_pdf_file(
                file_storage=pdf_file,
                subject_slug=res.subject.slug,
                subject_type=res.subject.subject_type,
                category=res.category,
                unit_number=res.unit.unit_number if res.unit else None,
            )
        except FileValidationError as exc:
            flash(str(exc), "danger")
            return redirect(url_for("admin.manage_notes"))

        old_path = res.stored_rel_path
        res.original_filename = saved["original_filename"]
        res.stored_rel_path = saved["stored_rel_path"]
        res.mime_type = saved["mime_type"]
        res.file_size_bytes = saved["file_size_bytes"]
        res.extracted_text = saved["extracted_text"]
        if saved.get("raw_bytes") is not None:
            if res.blob:
                res.blob.data = saved["raw_bytes"]
            else:
                db.session.add(ResourceBlob(resource_id=res.id, data=saved["raw_bytes"]))
        delete_pdf_file(old_path)

    db.session.commit()
    flash(f"Updated '{res.title}'.", "success")
    return redirect(url_for("admin.manage_notes"))


@admin_bp.route("/resources/<int:resource_id>/delete", methods=["POST"])
@admin_required
@permission_required("can_manage_notes")
def delete_resource(resource_id: int):
    res = StudyResource.query.get_or_404(resource_id)
    title = res.title
    rel_path = res.stored_rel_path
    db.session.delete(res)
    db.session.commit()
    delete_pdf_file(rel_path)
    flash(f"Deleted resource '{title}'.", "info")
    return redirect(url_for("admin.manage_notes"))


@admin_bp.route("/subjects", methods=["GET", "POST"])
@admin_required
@permission_required("can_manage_subjects")
def manage_subjects():
    if request.method == "POST":
        action = request.form.get("action", "create")
        if action == "create":
            name = (request.form.get("name") or "").strip()
            code = (request.form.get("code") or "").strip().upper()
            subject_type = request.form.get("subject_type", "theory")
            credits = request.form.get("credits", type=float) or 3.0
            category = (request.form.get("category") or "BSC").strip().upper()
            difficulty = request.form.get("difficulty", type=int) or 3
            unit_count = request.form.get("unit_count", type=int) or 5
            description = (request.form.get("description") or "").strip()

            if not name or not code:
                flash("Subject name and code are required.", "danger")
                return redirect(url_for("admin.manage_subjects"))

            if Subject.query.filter_by(code=code).first():
                flash(f"Subject code {code} already exists.", "danger")
                return redirect(url_for("admin.manage_subjects"))

            slug_base = slugify_segment(name)
            slug = slug_base
            counter = 2
            while Subject.query.filter_by(slug=slug).first():
                slug = f"{slug_base}_{counter}"
                counter += 1

            subj = Subject(
                name=name,
                slug=slug,
                code=code,
                subject_type=subject_type if subject_type in ("theory", "practical") else "theory",
                description=description,
                difficulty=max(1, min(5, difficulty)),
                is_active=True,
            )
            db.session.add(subj)
            db.session.flush()

            actual_units = 0 if subj.subject_type == "practical" else max(1, min(8, unit_count))
            db.session.add(
                SubjectCredit(
                    subject_id=subj.id,
                    credits=max(0.5, min(6.0, credits)),
                    category=category,
                    unit_count=actual_units,
                )
            )
            for num in range(1, actual_units + 1):
                db.session.add(
                    Unit(
                        subject_id=subj.id,
                        unit_number=num,
                        title=f"Unit {num}",
                        syllabus_topics="",
                    )
                )
            db.session.commit()
            flash(f"Subject '{subj.name}' ({subj.code}) added.", "success")
            return redirect(url_for("admin.manage_subjects"))

        if action == "update_credit":
            subject_id = request.form.get("subject_id", type=int)
            subj = Subject.query.get_or_404(subject_id)
            subj.name = (request.form.get("name") or subj.name).strip()
            subj.difficulty = max(1, min(5, request.form.get("difficulty", type=int) or subj.difficulty))
            if not subj.credit_info:
                subj.credit_info = SubjectCredit(subject_id=subj.id)
                db.session.add(subj.credit_info)
            subj.credit_info.credits = max(0.5, min(6.0, request.form.get("credits", type=float) or 3.0))
            subj.credit_info.category = (request.form.get("category") or subj.credit_info.category).strip()
            subj.credit_info.lecture_hours = request.form.get("lecture_hours", type=int) or 0
            subj.credit_info.practical_hours = request.form.get("practical_hours", type=int) or 0
            db.session.commit()
            flash(f"Updated GRIET credit details for {subj.name}.", "success")
            return redirect(url_for("admin.manage_subjects"))

    subjects = Subject.query.order_by(Subject.subject_type, Subject.name).all()
    return render_template("admin/subjects.html", subjects=subjects)


@admin_bp.route("/subjects/<int:subject_id>/delete", methods=["POST"])
@admin_required
@permission_required("can_manage_subjects")
def delete_subject(subject_id: int):
    subj = Subject.query.get_or_404(subject_id)
    for res in subj.resources:
        delete_pdf_file(res.stored_rel_path)
    name = subj.name
    db.session.delete(subj)
    db.session.commit()
    flash(f"Removed subject '{name}' and its linked records.", "info")
    return redirect(url_for("admin.manage_subjects"))


@admin_bp.route("/subjects/<int:subject_id>/units", methods=["GET", "POST"])
@admin_required
@permission_required("can_manage_subjects")
def manage_units(subject_id: int):
    subject = Subject.query.get_or_404(subject_id)

    if request.method == "POST":
        action = request.form.get("action", "create")
        if action == "create":
            unit_number = request.form.get("unit_number", type=int)
            title = (request.form.get("title") or "").strip()
            topics = (request.form.get("syllabus_topics") or "").strip()
            hours = request.form.get("estimated_hours", type=float) or 4.0

            if not unit_number or not title:
                flash("Unit number and title are required.", "danger")
                return redirect(url_for("admin.manage_units", subject_id=subject.id))
            if Unit.query.filter_by(subject_id=subject.id, unit_number=unit_number).first():
                flash(f"Unit {unit_number} already exists for this subject.", "warning")
                return redirect(url_for("admin.manage_units", subject_id=subject.id))

            db.session.add(
                Unit(
                    subject_id=subject.id,
                    unit_number=unit_number,
                    title=title,
                    syllabus_topics=topics,
                    estimated_hours=max(1.0, hours),
                )
            )
            if subject.credit_info:
                subject.credit_info.unit_count = len(subject.units) + 1
            db.session.commit()
            flash(f"Added Unit {unit_number}: {title}.", "success")
            return redirect(url_for("admin.manage_units", subject_id=subject.id))

        if action == "update":
            unit_id = request.form.get("unit_id", type=int)
            unit = Unit.query.filter_by(id=unit_id, subject_id=subject.id).first_or_404()
            unit.title = (request.form.get("title") or unit.title).strip()
            unit.syllabus_topics = (request.form.get("syllabus_topics") or "").strip()
            unit.estimated_hours = max(1.0, request.form.get("estimated_hours", type=float) or unit.estimated_hours)
            db.session.commit()
            flash(f"Updated Unit {unit.unit_number}.", "success")
            return redirect(url_for("admin.manage_units", subject_id=subject.id))

    return render_template("admin/units.html", subject=subject)


@admin_bp.route("/units/<int:unit_id>/delete", methods=["POST"])
@admin_required
@permission_required("can_manage_subjects")
def delete_unit(unit_id: int):
    unit = Unit.query.get_or_404(unit_id)
    subj_id = unit.subject_id
    db.session.delete(unit)
    db.session.commit()
    flash("Unit removed.", "info")
    return redirect(url_for("admin.manage_units", subject_id=subj_id))


@admin_bp.route("/timetables", methods=["GET", "POST"])
@admin_required
@permission_required("can_manage_timetables")
def manage_timetables():
    subjects = Subject.query.filter_by(is_active=True).order_by(Subject.subject_type, Subject.name).all()

    if request.method == "POST":
        action = request.form.get("action", "create")
        if action == "create":
            subject_id = request.form.get("subject_id", type=int)
            exam_type = request.form.get("exam_type", "semester")
            exam_date_str = request.form.get("exam_date") or ""
            session_time = (request.form.get("session_time") or "FN (10:00 AM - 01:00 PM)").strip()
            venue = (request.form.get("venue") or "").strip()
            title = (request.form.get("title") or "").strip()

            subject = Subject.query.get(subject_id)
            if not subject or not exam_date_str:
                flash("Subject and examination date are required.", "danger")
                return redirect(url_for("admin.manage_timetables"))
            try:
                parsed_date = datetime.strptime(exam_date_str, "%Y-%m-%d").date()
            except ValueError:
                flash("Invalid date format.", "danger")
                return redirect(url_for("admin.manage_timetables"))

            db.session.add(
                Examination(
                    subject_id=subject.id,
                    exam_type=exam_type if exam_type in ("semester", "external_practical") else "semester",
                    title=title or f"{subject.name} Examination",
                    exam_date=parsed_date,
                    session_time=session_time,
                    venue=venue,
                )
            )
            db.session.commit()
            flash("Examination entry added to timetable.", "success")
            return redirect(url_for("admin.manage_timetables"))

        if action == "update":
            exam_id = request.form.get("exam_id", type=int)
            exam = Examination.query.get_or_404(exam_id)
            exam_date_str = request.form.get("exam_date") or ""
            if exam_date_str:
                exam.exam_date = datetime.strptime(exam_date_str, "%Y-%m-%d").date()
            exam.session_time = (request.form.get("session_time") or exam.session_time).strip()
            exam.venue = (request.form.get("venue") or "").strip()
            exam.exam_type = request.form.get("exam_type", exam.exam_type)
            db.session.commit()
            flash("Examination entry updated.", "success")
            return redirect(url_for("admin.manage_timetables"))

    exams = Examination.query.order_by(Examination.exam_date.asc()).all()
    return render_template("admin/timetables.html", subjects=subjects, exams=exams, today=date.today())


@admin_bp.route("/timetables/<int:exam_id>/delete", methods=["POST"])
@admin_required
@permission_required("can_manage_timetables")
def delete_exam(exam_id: int):
    exam = Examination.query.get_or_404(exam_id)
    db.session.delete(exam)
    db.session.commit()
    flash("Examination entry deleted.", "info")
    return redirect(url_for("admin.manage_timetables"))


@admin_bp.route("/students")
@admin_required
@permission_required("can_view_analytics")
def active_students():
    window = _active_window_seconds()
    sessions = UserSession.query.order_by(UserSession.last_seen_at.desc()).limit(100).all()
    activities = (
        StudentActivity.query.order_by(StudentActivity.created_at.desc()).limit(40).all()
    )
    active_count = sum(1 for s in sessions if s.is_currently_active(window))
    return render_template(
        "admin/students.html",
        sessions=sessions,
        activities=activities,
        window=window,
        active_count=active_count,
    )


@admin_bp.route("/administrators", methods=["GET", "POST"])
@super_admin_required
def manage_administrators():
    """Super Admin only: invite admins with single-use expiring tokens, manage/revoke privileges."""
    new_invite_url = None

    if request.method == "POST":
        action = request.form.get("action", "create_invite")
        if action == "create_invite":
            label = (request.form.get("label") or "").strip()
            invited_email = (request.form.get("invited_email") or "").strip().lower()
            expires_hours = request.form.get("expires_hours", default=48, type=int) or 48
            expires_hours = max(1, min(720, expires_hours))

            perms = {
                "can_manage_notes": request.form.get("can_manage_notes") == "on",
                "can_manage_subjects": request.form.get("can_manage_subjects") == "on",
                "can_manage_timetables": request.form.get("can_manage_timetables") == "on",
                "can_manage_practicals": request.form.get("can_manage_practicals") == "on",
                "can_view_analytics": request.form.get("can_view_analytics") == "on",
            }

            raw_token = secrets.token_urlsafe(32)
            token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()

            invite = AdminInvitation(
                token_hash=token_hash,
                label=label or "Invited Administrator",
                invited_email=invited_email or None,
                created_by_id=current_user.id,
                expires_at=utcnow() + timedelta(hours=expires_hours),
            )
            invite.permissions = perms
            db.session.add(invite)
            db.session.commit()

            new_invite_url = url_for("auth.accept_invite", token=raw_token, _external=True)
            flash("Single-use expiring invitation generated. Copy and share it securely — it will not be shown again.", "success")

        elif action == "toggle_admin":
            target_id = request.form.get("admin_id", type=int)
            target = Admin.query.get_or_404(target_id)
            if target.is_super_admin:
                flash("The Super Admin cannot be revoked or demoted.", "danger")
                return redirect(url_for("admin.manage_administrators"))
            target.is_active = not target.is_active
            db.session.commit()
            state = "restored" if target.is_active else "revoked"
            flash(f"Administrator access for {target.display_name} has been {state}.", "info")
            return redirect(url_for("admin.manage_administrators"))

        elif action == "update_permissions":
            target_id = request.form.get("admin_id", type=int)
            target = Admin.query.get_or_404(target_id)
            if target.is_super_admin:
                flash("Super Admin always retains full permissions.", "warning")
                return redirect(url_for("admin.manage_administrators"))
            target.can_manage_notes = request.form.get("can_manage_notes") == "on"
            target.can_manage_subjects = request.form.get("can_manage_subjects") == "on"
            target.can_manage_timetables = request.form.get("can_manage_timetables") == "on"
            target.can_manage_practicals = request.form.get("can_manage_practicals") == "on"
            target.can_view_analytics = request.form.get("can_view_analytics") == "on"
            db.session.commit()
            flash(f"Updated permissions for {target.display_name}.", "success")
            return redirect(url_for("admin.manage_administrators"))

        elif action == "revoke_invite":
            invite_id = request.form.get("invite_id", type=int)
            invite = AdminInvitation.query.get_or_404(invite_id)
            invite.is_revoked = True
            db.session.commit()
            flash("Invitation token revoked.", "info")
            return redirect(url_for("admin.manage_administrators"))

    admins = Admin.query.order_by(Admin.role.desc(), Admin.created_at.asc()).all()
    invitations = AdminInvitation.query.order_by(AdminInvitation.created_at.desc()).limit(25).all()
    return render_template(
        "admin/administrators.html",
        admins=admins,
        invitations=invitations,
        new_invite_url=new_invite_url,
    )


@admin_bp.route("/settings", methods=["GET", "POST"])
@admin_required
def website_settings():
    if not current_user.is_super_admin and not current_user.has_permission("can_view_analytics"):
        abort(403)

    if request.method == "POST":
        for key in ["institution_name", "semester_label", "announcement_banner", "default_daily_hours"]:
            val = (request.form.get(key) or "").strip()
            row = SiteSetting.query.filter_by(key=key).first()
            if not row:
                row = SiteSetting(key=key, value=val)
                db.session.add(row)
            else:
                row.value = val
        db.session.commit()
        flash("Website settings saved.", "success")
        return redirect(url_for("admin.website_settings"))

    settings_map = {s.key: s.value for s in SiteSetting.query.all()}
    return render_template("admin/settings.html", settings_map=settings_map)
