from datetime import date, datetime, timedelta
from app.extensions import db
from app.models import (
    DailySchedule,
    PracticalProgress,
    StudyResource,
    StudyTask,
    UnitProgress,
    UserSettings,
)
from app.services.priority_service import compute_subject_priorities


def _format_slot(start_hour_float: float) -> str:
    total_minutes = int(round(start_hour_float * 60)) % (24 * 60)
    hh = total_minutes // 60
    mm = total_minutes % 60
    return f"{hh:02d}:{mm:02d}"


def _parse_start_hour(start_time_str: str) -> float:
    try:
        parts = (start_time_str or "18:00").split(":")
        return int(parts[0]) + int(parts[1]) / 60.0
    except Exception:
        return 18.0


def _get_or_create_daily_schedule(student_session_id: int, target_date: date, target_hours: float) -> DailySchedule:
    ds = DailySchedule.query.filter_by(
        student_session_id=student_session_id, schedule_date=target_date
    ).first()
    if not ds:
        ds = DailySchedule(
            student_session_id=student_session_id,
            schedule_date=target_date,
            target_hours=target_hours,
        )
        db.session.add(ds)
        db.session.flush()
    else:
        ds.target_hours = target_hours
    return ds


def generate_study_plan(
    student_session_id: int,
    days_horizon: int = 7,
    daily_hours: float | None = None,
    include_buffer: bool = True,
    preserve_completed: bool = True,
) -> dict:
    """
    Generates a personalised, non-overlapping study schedule for a student session.
    Integrates semester timetable, external practicals, GRIET credits, unit completion,
    subject difficulty, daily study hours, and actually uploaded practice materials.
    """
    today = date.today()
    settings = UserSettings.query.filter_by(student_session_id=student_session_id).first()
    if daily_hours is None:
        daily_hours = settings.daily_study_hours if settings else 3.5
    daily_hours = max(1.0, min(12.0, float(daily_hours)))
    start_hour = _parse_start_hour(settings.preferred_start_time if settings else "18:00")

    # Remove incomplete future/today tasks when regenerating, preserving completed tasks
    query = StudyTask.query.filter(
        StudyTask.student_session_id == student_session_id,
        StudyTask.scheduled_date >= today,
    )
    if preserve_completed:
        query = query.filter(StudyTask.is_completed.is_(False))
    query.delete(synchronize_session=False)
    db.session.flush()

    priorities = compute_subject_priorities(student_session_id, daily_study_hours=daily_hours)
    completed_unit_ids = {
        up.unit_id
        for up in UnitProgress.query.filter_by(
            student_session_id=student_session_id, is_completed=True
        ).all()
    }
    practical_progress_map = {
        pp.subject_id: pp
        for pp in PracticalProgress.query.filter_by(student_session_id=student_session_id).all()
    }

    # Build queue of candidate study tasks ordered by subject priority
    theory_queue = []
    practical_queue = []

    for p in priorities:
        subj = p["subject"]
        if subj.subject_type == "practical":
            pp = practical_progress_map.get(subj.id)
            if pp and pp.status == "Ready":
                continue
            lab_manual = (
                StudyResource.query.filter_by(
                    subject_id=subj.id, is_published=True, category="lab_manual"
                )
                .order_by(StudyResource.created_at.desc())
                .first()
            )
            practical_queue.append(
                {
                    "subject_id": subj.id,
                    "unit_id": None,
                    "resource_id": lab_manual.id if lab_manual else None,
                    "task_type": "practical",
                    "title": f"External Practical Prep: {subj.name}",
                    "description": "Review lab manual, complete record & observation preparation.",
                    "priority": p["priority_level"],
                    "priority_score": p["priority_score"],
                    "duration_minutes": 45,
                }
            )
        else:
            incomplete_units = [u for u in subj.units if u.id not in completed_unit_ids]
            practice_res = (
                StudyResource.query.filter(
                    StudyResource.subject_id == subj.id,
                    StudyResource.is_published.is_(True),
                    StudyResource.category.in_(["practice_questions", "previous_papers"]),
                )
                .order_by(StudyResource.created_at.desc())
                .first()
            )
            notes_map = {
                r.unit_id: r
                for r in StudyResource.query.filter_by(
                    subject_id=subj.id, is_published=True, category="class_notes"
                ).all()
                if r.unit_id is not None
            }

            for idx, unit in enumerate(incomplete_units):
                note_res = notes_map.get(unit.id)
                theory_queue.append(
                    {
                        "subject_id": subj.id,
                        "unit_id": unit.id,
                        "resource_id": note_res.id if note_res else None,
                        "task_type": "study",
                        "title": f"Study Unit {unit.unit_number}: {unit.title}",
                        "description": unit.syllabus_topics or f"Complete syllabus topics for {subj.name} Unit {unit.unit_number}.",
                        "priority": p["priority_level"],
                        "priority_score": p["priority_score"],
                        "duration_minutes": 60 if p["priority_level"] == "High" else 45,
                    }
                )
                if idx == 0 and practice_res is not None:
                    theory_queue.append(
                        {
                            "subject_id": subj.id,
                            "unit_id": practice_res.unit_id or unit.id,
                            "resource_id": practice_res.id,
                            "task_type": "practice",
                            "title": f"Practice Set: {practice_res.title}",
                            "description": f"Solve uploaded {practice_res.category_label} for {subj.name}.",
                            "priority": p["priority_level"],
                            "priority_score": p["priority_score"] - 1.0,
                            "duration_minutes": 45,
                        }
                    )

            # Add revision session if some units are already done or exam is close
            if (p["completed_units"] > 0 or (p["days_remaining"] is not None and p["days_remaining"] <= 14)) and subj.units:
                rev_res = (
                    StudyResource.query.filter(
                        StudyResource.subject_id == subj.id,
                        StudyResource.is_published.is_(True),
                        StudyResource.category.in_(["revision_material", "summary", "class_notes"]),
                    )
                    .order_by(StudyResource.created_at.desc())
                    .first()
                )
                theory_queue.append(
                    {
                        "subject_id": subj.id,
                        "unit_id": subj.units[0].id,
                        "resource_id": rev_res.id if rev_res else None,
                        "task_type": "revision",
                        "title": f"Revision & Recall: {subj.name}",
                        "description": "Quick concept recap, definitions, and formula recall.",
                        "priority": p["priority_level"],
                        "priority_score": p["priority_score"] - 2.5,
                        "duration_minutes": 30,
                    }
                )

    # Round-robin interleave across subjects while honoring priority score so every day feels balanced
    theory_queue.sort(key=lambda item: -item["priority_score"])
    created_tasks = []
    daily_minutes_budget = int(daily_hours * 60)
    buffer_minutes = 30 if (include_buffer and daily_minutes_budget >= 120) else 0
    usable_minutes = daily_minutes_budget - buffer_minutes

    t_idx = 0
    p_idx = 0

    for day_offset in range(days_horizon):
        target_date = today + timedelta(days=day_offset)
        daily_sched = _get_or_create_daily_schedule(student_session_id, target_date, daily_hours)

        # Respect already-completed tasks on today's date to prevent overlap
        existing_done = StudyTask.query.filter_by(
            student_session_id=student_session_id,
            scheduled_date=target_date,
            is_completed=True,
        ).all()
        used_minutes = sum(t.duration_minutes for t in existing_done)
        cursor_hour = start_hour + (used_minutes / 60.0)

        # Allocate theory/practice/revision tasks
        day_subjects_used = set()
        attempts = 0
        while used_minutes + 30 <= usable_minutes and t_idx < len(theory_queue) and attempts < len(theory_queue) + 2:
            attempts += 1
            candidate = theory_queue[t_idx]
            dur = candidate["duration_minutes"]
            if used_minutes + dur > usable_minutes:
                dur = max(30, usable_minutes - used_minutes)
            if dur < 30:
                break

            task = StudyTask(
                student_session_id=student_session_id,
                daily_schedule_id=daily_sched.id,
                subject_id=candidate["subject_id"],
                unit_id=candidate["unit_id"],
                resource_id=candidate["resource_id"],
                scheduled_date=target_date,
                start_slot=_format_slot(cursor_hour),
                duration_minutes=dur,
                task_type=candidate["task_type"],
                title=candidate["title"],
                description=candidate["description"],
                priority=candidate["priority"],
                priority_score=candidate["priority_score"],
            )
            db.session.add(task)
            created_tasks.append(task)
            day_subjects_used.add(candidate["subject_id"])
            used_minutes += dur
            cursor_hour += (dur + 10) / 60.0  # 10-min break between blocks
            t_idx += 1

        # Include an external practical block when remaining budget allows
        if p_idx < len(practical_queue) and used_minutes + 30 <= usable_minutes:
            prac = practical_queue[p_idx]
            dur = min(prac["duration_minutes"], usable_minutes - used_minutes)
            if dur >= 30:
                task = StudyTask(
                    student_session_id=student_session_id,
                    daily_schedule_id=daily_sched.id,
                    subject_id=prac["subject_id"],
                    unit_id=None,
                    resource_id=prac["resource_id"],
                    scheduled_date=target_date,
                    start_slot=_format_slot(cursor_hour),
                    duration_minutes=dur,
                    task_type="practical",
                    title=prac["title"],
                    description=prac["description"],
                    priority=prac["priority"],
                    priority_score=prac["priority_score"],
                )
                db.session.add(task)
                created_tasks.append(task)
                used_minutes += dur
                cursor_hour += (dur + 10) / 60.0
                p_idx += 1

        # Add buffer / catch-up slot
        if buffer_minutes > 0 and priorities:
            top_subj = priorities[0]["subject"]
            buf_task = StudyTask(
                student_session_id=student_session_id,
                daily_schedule_id=daily_sched.id,
                subject_id=top_subj.id,
                unit_id=None,
                resource_id=None,
                scheduled_date=target_date,
                start_slot=_format_slot(cursor_hour),
                duration_minutes=buffer_minutes,
                task_type="buffer",
                title="Buffer & Overflow Review Slot",
                description="Catch up on pending topics, doubt clarification, or extra practice.",
                priority="Low",
                priority_score=10.0,
            )
            db.session.add(buf_task)
            created_tasks.append(buf_task)

    db.session.commit()
    return {
        "tasks_created": len(created_tasks),
        "days_horizon": days_horizon,
        "daily_hours": daily_hours,
        "priorities": priorities,
    }


def reschedule_missed_tasks(student_session_id: int) -> dict:
    """
    Automatic Rescheduling:
    - Finds incomplete tasks scheduled strictly before today (missed tasks).
    - Preserves all completed tasks.
    - Re-ranks missed tasks by current GRIET priority & approaching exams.
    - Places them into available daily slots starting today without overlapping existing tasks.
    """
    today = date.today()
    missed_tasks = (
        StudyTask.query.filter(
            StudyTask.student_session_id == student_session_id,
            StudyTask.is_completed.is_(False),
            StudyTask.scheduled_date < today,
        )
        .order_by(StudyTask.priority_score.desc(), StudyTask.scheduled_date.asc())
        .all()
    )

    if not missed_tasks:
        return {"rescheduled_count": 0, "tasks": []}

    settings = UserSettings.query.filter_by(student_session_id=student_session_id).first()
    daily_hours = settings.daily_study_hours if settings else 3.5
    daily_budget_mins = int(max(1.0, daily_hours) * 60)
    start_hour = _parse_start_hour(settings.preferred_start_time if settings else "18:00")

    priority_lookup = {
        p["subject_id"]: p for p in compute_subject_priorities(student_session_id, daily_hours)
    }

    # Refresh priority scores based on current exam proximity
    for task in missed_tasks:
        p = priority_lookup.get(task.subject_id)
        if p:
            task.priority = p["priority_level"]
            task.priority_score = p["priority_score"] + 5.0  # slight boost for overdue catch-up

    missed_tasks.sort(key=lambda t: -t.priority_score)

    rescheduled = []
    day_offset = 0
    for task in missed_tasks:
        placed = False
        while day_offset < 14 and not placed:
            candidate_date = today + timedelta(days=day_offset)
            existing_tasks = StudyTask.query.filter_by(
                student_session_id=student_session_id,
                scheduled_date=candidate_date,
            ).all()
            used_mins = sum(t.duration_minutes for t in existing_tasks)

            # Can replace an uncompleted buffer slot or fit in free budget
            if used_mins + task.duration_minutes <= daily_budget_mins + 45:
                daily_sched = _get_or_create_daily_schedule(
                    student_session_id, candidate_date, daily_hours
                )
                cursor_hour = start_hour + (used_mins / 60.0)
                task.scheduled_date = candidate_date
                task.daily_schedule_id = daily_sched.id
                task.start_slot = _format_slot(cursor_hour)
                task.was_rescheduled = True
                task.reschedule_count = (task.reschedule_count or 0) + 1
                rescheduled.append(task)
                placed = True
            else:
                day_offset += 1

    db.session.commit()
    return {
        "rescheduled_count": len(rescheduled),
        "tasks": rescheduled,
    }
