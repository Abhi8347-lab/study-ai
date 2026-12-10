from datetime import date, datetime, timedelta
from flask import Blueprint, flash, jsonify, redirect, render_template, request, session, url_for
from sqlalchemy import or_
from app.extensions import db
from app.models import (
    Examination,
    PracticalProgress,
    StudentActivity,
    StudyResource,
    StudyTask,
    Subject,
    Unit,
    UnitProgress,
    UserSettings,
    utcnow,
)
from app.services.priority_service import compute_subject_priorities
from app.services.seed_service import get_site_setting
from app.utils.security import (
    create_student_session,
    get_current_student_session,
    log_student_activity,
    rate_limit,
    student_required,
)

student_bp = Blueprint("student", __name__)


def _time_greeting() -> str:
    hour = datetime.now().hour
    if hour < 12:
        return "Good morning"
    if hour < 17:
        return "Good afternoon"
    return "Good evening"


def _compute_student_progress(student_id: int) -> dict:
    theory_subjects = Subject.query.filter_by(is_active=True, subject_type="theory").order_by(Subject.name).all()
    completed_unit_ids = {
        up.unit_id
        for up in UnitProgress.query.filter_by(student_session_id=student_id, is_completed=True).all()
    }

    total_units = 0
    completed_units = 0
    subject_stats = []

    for subj in theory_subjects:
        units = subj.units
        s_total = len(units)
        s_done = sum(1 for u in units if u.id in completed_unit_ids)
        total_units += s_total
        completed_units += s_done
        pct = round((s_done / s_total) * 100.0, 1) if s_total else 0.0
        subject_stats.append(
            {
                "subject": subj,
                "total_units": s_total,
                "completed_units": s_done,
                "remaining_units": max(0, s_total - s_done),
                "completion_pct": pct,
                "credits": subj.credit_info.credits if subj.credit_info else 3.0,
            }
        )

    overall_pct = round((completed_units / total_units) * 100.0, 1) if total_units else 0.0
    return {
        "overall_pct": overall_pct,
        "total_units": total_units,
        "completed_units": completed_units,
        "remaining_units": max(0, total_units - completed_units),
        "completed_unit_ids": completed_unit_ids,
        "subject_stats": subject_stats,
    }


@student_bp.route("/")
def welcome():
    student = get_current_student_session(touch=False)
    if student and not request.args.get("switch"):
        return redirect(url_for("student.dashboard"))
    banner = get_site_setting("announcement_banner", "")
    semester_label = get_site_setting("semester_label", "GRIET B.Tech Academic Portal")
    return render_template(
        "student/welcome.html",
        student=student,
        banner=banner,
        semester_label=semester_label,
        next_url=request.args.get("next", ""),
    )


@student_bp.route("/enter", methods=["POST"])
@rate_limit(max_requests=25, window_seconds=60)
def enter():
    display_name = (request.form.get("display_name") or "").strip()
    if len(display_name) < 2 or len(display_name) > 80:
        flash("Please enter your name (between 2 and 80 characters) to continue.", "warning")
        return redirect(url_for("student.welcome"))

    student = create_student_session(display_name)
    log_student_activity(student, "page_visit", "Entered StudyFlow AI student portal")

    next_url = request.form.get("next_url") or ""
    if next_url.startswith("/") and not next_url.startswith("/admin"):
        return redirect(next_url)
    return redirect(url_for("student.dashboard"))


@student_bp.route("/student/switch-name", methods=["POST"])
@student_required
def switch_name():
    student = get_current_student_session(touch=True)
    new_name = (request.form.get("display_name") or "").strip()
    if len(new_name) < 2 or len(new_name) > 80:
        flash("Name must be between 2 and 80 characters.", "warning")
        return redirect(request.referrer or url_for("student.dashboard"))

    if request.form.get("mode") == "new_session":
        student.is_active = False
        db.session.commit()
        create_student_session(new_name)
        flash(f"Started a fresh study session for {new_name}.", "success")
    else:
        student.display_name = new_name
        db.session.commit()
        flash(f"Display name updated to {new_name}.", "success")
    return redirect(url_for("student.dashboard"))


@student_bp.route("/student/exit", methods=["POST"])
def exit_session():
    student = get_current_student_session(touch=False)
    if student:
        student.is_active = False
        db.session.commit()
    session.pop("student_session_token", None)
    return redirect(url_for("student.welcome"))


@student_bp.route("/api/student/heartbeat", methods=["POST"])
def heartbeat():
    student = get_current_student_session(touch=False)
    if not student:
        return jsonify({"active": False}), 200
    data = request.get_json(silent=True) or {}
    student.last_seen_at = utcnow()
    student.is_active = True
    if data.get("page"):
        student.last_page = str(data["page"])[:255]
    db.session.commit()
    return jsonify({"active": True})


@student_bp.route("/api/student/settings", methods=["POST"])
@student_required
def update_settings():
    student = get_current_student_session(touch=True)
    data = request.get_json(silent=True) or request.form
    settings = student.settings or UserSettings(student_session_id=student.id)
    if not student.settings:
        db.session.add(settings)

    if "theme" in data and data["theme"] in ("light", "dark"):
        settings.theme = data["theme"]
    if "daily_study_hours" in data:
        try:
            hours = float(data["daily_study_hours"])
            settings.daily_study_hours = max(1.0, min(12.0, hours))
        except (TypeError, ValueError):
            pass
    if "preferred_start_time" in data and data["preferred_start_time"]:
        settings.preferred_start_time = str(data["preferred_start_time"])[:16]

    db.session.commit()
    return jsonify({"ok": True, "theme": settings.theme, "daily_study_hours": settings.daily_study_hours})


@student_bp.route("/dashboard")
@student_required
def dashboard():
    student = get_current_student_session(touch=True)
    today = date.today()
    progress = _compute_student_progress(student.id)

    upcoming_exams = (
        Examination.query.filter(Examination.exam_date >= today)
        .order_by(Examination.exam_date.asc())
        .limit(6)
        .all()
    )
    next_exam = upcoming_exams[0] if upcoming_exams else None

    # Map subject completion for exam preparation status
    subj_pct_map = {s["subject"].id: s["completion_pct"] for s in progress["subject_stats"]}
    prac_map = {
        pp.subject_id: pp
        for pp in PracticalProgress.query.filter_by(student_session_id=student.id).all()
    }

    today_tasks = (
        StudyTask.query.filter_by(student_session_id=student.id, scheduled_date=today)
        .order_by(StudyTask.start_slot.asc(), StudyTask.priority_score.desc())
        .all()
    )
    pending_tasks = (
        StudyTask.query.filter_by(student_session_id=student.id, is_completed=False)
        .order_by(StudyTask.scheduled_date.asc(), StudyTask.priority_score.desc())
        .limit(8)
        .all()
    )

    recent_activities = (
        StudentActivity.query.filter(
            StudentActivity.student_session_id == student.id,
            StudentActivity.resource_id.isnot(None),
        )
        .order_by(StudentActivity.created_at.desc())
        .limit(12)
        .all()
    )
    seen_res_ids = set()
    recent_resources = []
    for act in recent_activities:
        if act.resource and act.resource.is_published and act.resource_id not in seen_res_ids:
            seen_res_ids.add(act.resource_id)
            recent_resources.append(act.resource)
            if len(recent_resources) >= 5:
                break

    priorities = compute_subject_priorities(
        student.id,
        daily_study_hours=student.settings.daily_study_hours if student.settings else 3.5,
    )

    return render_template(
        "student/dashboard.html",
        student=student,
        greeting=_time_greeting(),
        progress=progress,
        upcoming_exams=upcoming_exams,
        next_exam=next_exam,
        subj_pct_map=subj_pct_map,
        prac_map=prac_map,
        today_tasks=today_tasks,
        pending_tasks=pending_tasks,
        recent_resources=recent_resources,
        priorities=priorities[:4],
        banner=get_site_setting("announcement_banner", ""),
    )


@student_bp.route("/subjects")
@student_required
def subjects_list():
    student = get_current_student_session(touch=True)
    progress = _compute_student_progress(student.id)
    resource_counts = {}
    for item in progress["subject_stats"]:
        sid = item["subject"].id
        resource_counts[sid] = StudyResource.query.filter_by(subject_id=sid, is_published=True).count()
    return render_template(
        "student/subjects.html",
        student=student,
        progress=progress,
        resource_counts=resource_counts,
    )


@student_bp.route("/subjects/<slug>")
@student_required
def subject_detail(slug: str):
    student = get_current_student_session(touch=True)
    subject = Subject.query.filter_by(slug=slug, is_active=True).first_or_404()
    if subject.subject_type == "practical":
        return redirect(url_for("student.practical_detail", slug=subject.slug))

    completed_unit_ids = {
        up.unit_id
        for up in UnitProgress.query.filter_by(student_session_id=student.id, is_completed=True).all()
    }
    units = subject.units
    done_count = sum(1 for u in units if u.id in completed_unit_ids)
    completion_pct = round((done_count / len(units)) * 100.0, 1) if units else 0.0

    # Organize resources per unit and category
    all_resources = (
        StudyResource.query.filter_by(subject_id=subject.id, is_published=True)
        .order_by(StudyResource.created_at.desc())
        .all()
    )
    unit_resources = {}
    for unit in units:
        buckets = {cat: [] for cat in StudyResource.THEORY_CATEGORIES}
        for res in all_resources:
            if res.unit_id == unit.id and res.category in buckets:
                buckets[res.category].append(res)
        unit_resources[unit.id] = buckets

    general_resources = [r for r in all_resources if r.unit_id is None]
    upcoming_exam = (
        Examination.query.filter(
            Examination.subject_id == subject.id,
            Examination.exam_date >= date.today(),
        )
        .order_by(Examination.exam_date.asc())
        .first()
    )

    return render_template(
        "student/subject_detail.html",
        student=student,
        subject=subject,
        units=units,
        completed_unit_ids=completed_unit_ids,
        done_count=done_count,
        completion_pct=completion_pct,
        unit_resources=unit_resources,
        general_resources=general_resources,
        categories=StudyResource.THEORY_CATEGORIES,
        category_labels=StudyResource.RESOURCE_CATEGORIES,
        upcoming_exam=upcoming_exam,
    )


@student_bp.route("/notes")
@student_required
def class_notes():
    student = get_current_student_session(touch=True)
    subject_id = request.args.get("subject_id", type=int)
    subjects = Subject.query.filter_by(is_active=True, subject_type="theory").order_by(Subject.name).all()

    query = StudyResource.query.filter_by(is_published=True, category="class_notes")
    if subject_id:
        query = query.filter_by(subject_id=subject_id)
    notes = query.order_by(StudyResource.created_at.desc()).all()

    return render_template(
        "student/notes.html",
        student=student,
        subjects=subjects,
        notes=notes,
        selected_subject_id=subject_id,
    )


@student_bp.route("/practice")
@student_required
def practice_questions():
    student = get_current_student_session(touch=True)
    subject_id = request.args.get("subject_id", type=int)
    cat = request.args.get("category", "all")
    subjects = Subject.query.filter_by(is_active=True, subject_type="theory").order_by(Subject.name).all()

    allowed_cats = ["practice_questions", "previous_papers"]
    query = StudyResource.query.filter(
        StudyResource.is_published.is_(True),
        StudyResource.category.in_(allowed_cats),
    )
    if subject_id:
        query = query.filter_by(subject_id=subject_id)
    if cat in allowed_cats:
        query = query.filter_by(category=cat)

    materials = query.order_by(StudyResource.subject_id.asc(), StudyResource.created_at.desc()).all()
    return render_template(
        "student/practice.html",
        student=student,
        subjects=subjects,
        materials=materials,
        selected_subject_id=subject_id,
        selected_category=cat,
    )


@student_bp.route("/practicals")
@student_required
def practicals_list():
    student = get_current_student_session(touch=True)
    labs = Subject.query.filter_by(is_active=True, subject_type="practical").order_by(Subject.name).all()
    prac_map = {
        pp.subject_id: pp
        for pp in PracticalProgress.query.filter_by(student_session_id=student.id).all()
    }
    lab_resources = {}
    for lab in labs:
        lab_resources[lab.id] = StudyResource.query.filter_by(
            subject_id=lab.id, is_published=True
        ).order_by(StudyResource.created_at.desc()).all()

    return render_template(
        "student/practicals.html",
        student=student,
        labs=labs,
        prac_map=prac_map,
        lab_resources=lab_resources,
    )


@student_bp.route("/practicals/<slug>")
@student_required
def practical_detail(slug: str):
    student = get_current_student_session(touch=True)
    lab = Subject.query.filter_by(slug=slug, subject_type="practical", is_active=True).first_or_404()
    progress = PracticalProgress.query.filter_by(
        student_session_id=student.id, subject_id=lab.id
    ).first()
    resources = (
        StudyResource.query.filter_by(subject_id=lab.id, is_published=True)
        .order_by(StudyResource.created_at.desc())
        .all()
    )
    buckets = {cat: [] for cat in StudyResource.PRACTICAL_CATEGORIES}
    for r in resources:
        if r.category in buckets:
            buckets[r.category].append(r)

    exam = (
        Examination.query.filter(
            Examination.subject_id == lab.id,
            Examination.exam_date >= date.today(),
        )
        .order_by(Examination.exam_date.asc())
        .first()
    )

    return render_template(
        "student/practical_detail.html",
        student=student,
        lab=lab,
        progress=progress,
        buckets=buckets,
        categories=StudyResource.PRACTICAL_CATEGORIES,
        category_labels=StudyResource.RESOURCE_CATEGORIES,
        exam=exam,
    )


@student_bp.route("/api/progress/unit/<int:unit_id>/toggle", methods=["POST"])
@student_required
def toggle_unit_progress(unit_id: int):
    student = get_current_student_session(touch=True)
    unit = Unit.query.get_or_404(unit_id)

    up = UnitProgress.query.filter_by(student_session_id=student.id, unit_id=unit.id).first()
    if not up:
        up = UnitProgress(
            student_session_id=student.id,
            unit_id=unit.id,
            is_completed=True,
            completed_at=utcnow(),
        )
        db.session.add(up)
    else:
        up.is_completed = not up.is_completed
        up.completed_at = utcnow() if up.is_completed else None

    db.session.commit()
    if up.is_completed:
        log_student_activity(
            student,
            "complete_unit",
            f"Completed {unit.subject.name} - Unit {unit.unit_number}",
        )

    progress = _compute_student_progress(student.id)
    subj_stat = next(
        (s for s in progress["subject_stats"] if s["subject"].id == unit.subject_id),
        None,
    )
    return jsonify(
        {
            "ok": True,
            "unit_id": unit.id,
            "is_completed": up.is_completed,
            "overall_pct": progress["overall_pct"],
            "completed_units": progress["completed_units"],
            "remaining_units": progress["remaining_units"],
            "subject_pct": subj_stat["completion_pct"] if subj_stat else 0.0,
            "subject_done": subj_stat["completed_units"] if subj_stat else 0,
            "subject_total": subj_stat["total_units"] if subj_stat else 0,
        }
    )


@student_bp.route("/api/progress/practical/<int:subject_id>", methods=["POST"])
@student_required
def update_practical_progress(subject_id: int):
    student = get_current_student_session(touch=True)
    lab = Subject.query.filter_by(id=subject_id, subject_type="practical").first_or_404()
    data = request.get_json(silent=True) or request.form

    pp = PracticalProgress.query.filter_by(
        student_session_id=student.id, subject_id=lab.id
    ).first()
    if not pp:
        pp = PracticalProgress(student_session_id=student.id, subject_id=lab.id)
        db.session.add(pp)

    if "record_ready" in data:
        pp.record_ready = str(data["record_ready"]).lower() in ("true", "1", "yes", "on")
    if "observation_ready" in data:
        pp.observation_ready = str(data["observation_ready"]).lower() in ("true", "1", "yes", "on")

    if pp.record_ready and pp.observation_ready:
        pp.status = "Ready"
    elif pp.record_ready or pp.observation_ready:
        pp.status = "In Progress"
    else:
        pp.status = "Not Started"

    db.session.commit()
    return jsonify(
        {
            "ok": True,
            "record_ready": pp.record_ready,
            "observation_ready": pp.observation_ready,
            "status": pp.status,
        }
    )


@student_bp.route("/progress")
@student_required
def progress_tracker():
    student = get_current_student_session(touch=True)
    progress = _compute_student_progress(student.id)

    all_tasks = StudyTask.query.filter_by(student_session_id=student.id).all()
    completed_tasks = [t for t in all_tasks if t.is_completed]
    pending_tasks = [t for t in all_tasks if not t.is_completed]

    # Weekly stats (last 7 days completed tasks)
    today = date.today()
    weekly_labels = []
    weekly_counts = []
    for offset in range(6, -1, -1):
        d = today - timedelta(days=offset)
        weekly_labels.append(d.strftime("%a %d"))
        count = sum(
            1
            for t in completed_tasks
            if t.completed_at and t.completed_at.date() == d
        )
        weekly_counts.append(count)

    return render_template(
        "student/progress.html",
        student=student,
        progress=progress,
        completed_tasks=completed_tasks,
        pending_tasks=pending_tasks,
        weekly_labels=weekly_labels,
        weekly_counts=weekly_counts,
    )


@student_bp.route("/search")
@student_required
def search():
    student = get_current_student_session(touch=True)
    q = (request.args.get("q") or "").strip()
    subject_id = request.args.get("subject_id", type=int)
    category = (request.args.get("category") or "").strip()

    subjects = Subject.query.filter_by(is_active=True).order_by(Subject.name).all()
    query = StudyResource.query.join(Subject).outerjoin(Unit).filter(StudyResource.is_published.is_(True))

    if subject_id:
        query = query.filter(StudyResource.subject_id == subject_id)
    if category and category in StudyResource.RESOURCE_CATEGORIES:
        query = query.filter(StudyResource.category == category)
    if q:
        like_q = f"%{q}%"
        query = query.filter(
            or_(
                StudyResource.title.ilike(like_q),
                StudyResource.description.ilike(like_q),
                StudyResource.original_filename.ilike(like_q),
                Subject.name.ilike(like_q),
                Subject.code.ilike(like_q),
                Unit.title.ilike(like_q),
            )
        )

    results = query.order_by(StudyResource.created_at.desc()).limit(60).all()
    return render_template(
        "student/search.html",
        student=student,
        q=q,
        subjects=subjects,
        selected_subject_id=subject_id,
        selected_category=category,
        categories=StudyResource.RESOURCE_CATEGORIES,
        results=results,
    )
