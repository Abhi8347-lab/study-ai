from datetime import date
from flask import Blueprint, render_template, request
from app.models import Examination, PracticalProgress, StudyResource, UnitProgress
from app.utils.security import get_current_student_session, student_required

timetable_bp = Blueprint("timetable", __name__)


@timetable_bp.route("/timetable")
@student_required
def view_timetable():
    student = get_current_student_session(touch=True)
    view_mode = request.args.get("view", "list")

    semester_exams = (
        Examination.query.filter_by(exam_type="semester")
        .order_by(Examination.exam_date.asc())
        .all()
    )
    practical_exams = (
        Examination.query.filter_by(exam_type="external_practical")
        .order_by(Examination.exam_date.asc())
        .all()
    )

    completed_unit_ids = {
        up.unit_id
        for up in UnitProgress.query.filter_by(student_session_id=student.id, is_completed=True).all()
    }
    semester_prep = {}
    for exam in semester_exams:
        units = exam.subject.units
        total = len(units)
        done = sum(1 for u in units if u.id in completed_unit_ids)
        pct = round((done / total) * 100.0, 1) if total else 0.0
        status = "Ready" if pct >= 85 else ("In Progress" if pct > 0 else "Not Started")
        semester_prep[exam.id] = {"pct": pct, "done": done, "total": total, "status": status}

    prac_progress_map = {
        pp.subject_id: pp
        for pp in PracticalProgress.query.filter_by(student_session_id=student.id).all()
    }
    lab_manuals = {}
    for exam in practical_exams:
        lab_manuals[exam.subject_id] = (
            StudyResource.query.filter_by(
                subject_id=exam.subject_id, is_published=True, category="lab_manual"
            )
            .order_by(StudyResource.created_at.desc())
            .first()
        )

    # Calendar grouping by month
    calendar_events = sorted(semester_exams + practical_exams, key=lambda e: e.exam_date)

    return render_template(
        "student/timetable.html",
        student=student,
        today=date.today(),
        view_mode=view_mode,
        semester_exams=semester_exams,
        practical_exams=practical_exams,
        semester_prep=semester_prep,
        prac_progress_map=prac_progress_map,
        lab_manuals=lab_manuals,
        calendar_events=calendar_events,
    )
