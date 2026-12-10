from collections import OrderedDict
from datetime import date
from flask import Blueprint, flash, jsonify, redirect, render_template, request, url_for
from app.extensions import db
from app.models import StudyTask, UserSettings, utcnow
from app.services.ai_service import generate_ai_planner_advice
from app.services.planner_service import generate_study_plan, reschedule_missed_tasks
from app.services.priority_service import compute_subject_priorities
from app.utils.security import get_current_student_session, log_student_activity, student_required

planner_bp = Blueprint("planner", __name__)


@planner_bp.route("/planner")
@student_required
def view_planner():
    student = get_current_student_session(touch=True)
    today = date.today()
    settings = student.settings or UserSettings(student_session_id=student.id)
    daily_hours = settings.daily_study_hours if settings else 3.5

    # Auto-generate an initial 7-day plan if the student has zero tasks yet
    if StudyTask.query.filter_by(student_session_id=student.id).count() == 0:
        generate_study_plan(student.id, days_horizon=7, daily_hours=daily_hours)

    priorities = compute_subject_priorities(student.id, daily_study_hours=daily_hours)
    ai_advice = generate_ai_planner_advice(student.display_name, priorities, daily_hours)

    missed_count = StudyTask.query.filter(
        StudyTask.student_session_id == student.id,
        StudyTask.is_completed.is_(False),
        StudyTask.scheduled_date < today,
    ).count()

    upcoming_tasks = (
        StudyTask.query.filter(
            StudyTask.student_session_id == student.id,
            StudyTask.scheduled_date >= today,
        )
        .order_by(StudyTask.scheduled_date.asc(), StudyTask.start_slot.asc())
        .all()
    )

    schedule_by_date = OrderedDict()
    for t in upcoming_tasks:
        schedule_by_date.setdefault(t.scheduled_date, []).append(t)

    return render_template(
        "student/planner.html",
        student=student,
        settings=settings,
        priorities=priorities,
        ai_advice=ai_advice,
        schedule_by_date=schedule_by_date,
        missed_count=missed_count,
        today=today,
    )


@planner_bp.route("/planner/generate", methods=["POST"])
@student_required
def generate():
    student = get_current_student_session(touch=True)
    hours = request.form.get("daily_study_hours", type=float)
    days_horizon = request.form.get("days_horizon", default=7, type=int) or 7
    days_horizon = max(3, min(21, days_horizon))
    include_buffer = request.form.get("include_buffer") != "off"
    start_time = (request.form.get("preferred_start_time") or "").strip()

    settings = student.settings
    if not settings:
        settings = UserSettings(student_session_id=student.id)
        db.session.add(settings)
    if hours:
        settings.daily_study_hours = max(1.0, min(12.0, hours))
    if start_time:
        settings.preferred_start_time = start_time[:16]
    settings.include_buffer_time = include_buffer
    db.session.commit()

    result = generate_study_plan(
        student_session_id=student.id,
        days_horizon=days_horizon,
        daily_hours=settings.daily_study_hours,
        include_buffer=include_buffer,
        preserve_completed=True,
    )
    log_student_activity(
        student,
        "generate_plan",
        f"Generated {result['days_horizon']}-day study plan ({result['tasks_created']} sessions)",
    )
    flash(
        f"Personalised {result['days_horizon']}-day study schedule generated ({result['tasks_created']} tasks scheduled).",
        "success",
    )
    return redirect(url_for("planner.view_planner"))


@planner_bp.route("/planner/reschedule", methods=["POST"])
@student_required
def reschedule():
    student = get_current_student_session(touch=True)
    result = reschedule_missed_tasks(student.id)
    count = result["rescheduled_count"]
    if count > 0:
        flash(
            f"Automatically rescheduled {count} missed study task(s) into upcoming priority slots without overlap.",
            "success",
        )
    else:
        flash("No overdue tasks found to reschedule.", "info")
    return redirect(url_for("planner.view_planner"))


@planner_bp.route("/api/tasks/<int:task_id>/toggle", methods=["POST"])
@student_required
def toggle_task(task_id: int):
    student = get_current_student_session(touch=True)
    task = StudyTask.query.get_or_404(task_id)

    # Strictly prevent modifying another student's study task
    if task.student_session_id != student.id:
        return jsonify({"error": "Forbidden: You can only modify your own study tasks."}), 403

    task.is_completed = not task.is_completed
    task.completed_at = utcnow() if task.is_completed else None
    db.session.commit()

    return jsonify(
        {
            "ok": True,
            "task_id": task.id,
            "is_completed": task.is_completed,
        }
    )
