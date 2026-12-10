from datetime import date
from app.models import (
    Examination,
    PracticalProgress,
    StudyResource,
    Subject,
    UnitProgress,
)


def compute_subject_priorities(student_session_id: int, daily_study_hours: float = 3.5) -> list[dict]:
    """
    GRIET Credit-Based Priority Engine.
    Evaluates:
      1. Subject credit weight
      2. Examination proximity
      3. Remaining syllabus
      4. Unit completion percentage
      5. Subject difficulty (1..5)
      6. Available practice material
      7. Available daily study hours
    Returns a ranked list of subjects with High/Medium/Low priority and transparent explanations.
    """
    today = date.today()
    subjects = Subject.query.filter_by(is_active=True).all()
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

    ranked = []
    for subj in subjects:
        credits = subj.credit_info.credits if subj.credit_info else 3.0
        category = subj.credit_info.category if subj.credit_info else "CORE"
        difficulty = max(1, min(5, subj.difficulty or 3))

        # Completion calculation
        if subj.subject_type == "practical":
            pp = practical_progress_map.get(subj.id)
            done_parts = 0
            if pp:
                done_parts = int(bool(pp.record_ready)) + int(bool(pp.observation_ready))
                if pp.status == "Ready":
                    done_parts = 2
            total_units = 2
            completed_units = done_parts
            completion_pct = round((done_parts / 2.0) * 100.0, 1)
            remaining_ratio = 1.0 - (done_parts / 2.0)
        else:
            units = subj.units
            total_units = len(units)
            completed_units = sum(1 for u in units if u.id in completed_unit_ids)
            completion_pct = round((completed_units / total_units) * 100.0, 1) if total_units else 0.0
            remaining_ratio = 1.0 - (completed_units / total_units) if total_units else 1.0

        # Nearest upcoming exam
        upcoming_exam = (
            Examination.query.filter(
                Examination.subject_id == subj.id,
                Examination.exam_date >= today,
            )
            .order_by(Examination.exam_date.asc())
            .first()
        )
        days_remaining = upcoming_exam.days_remaining if upcoming_exam else None

        # Available practice / study material count
        practice_count = StudyResource.query.filter(
            StudyResource.subject_id == subj.id,
            StudyResource.is_published.is_(True),
            StudyResource.category.in_(["practice_questions", "previous_papers"]),
        ).count()
        total_resources = StudyResource.query.filter_by(
            subject_id=subj.id, is_published=True
        ).count()

        # Weighted score calculation (credits influence significantly, never alone)
        credit_score = (credits / 4.0) * 28.0  # up to ~28 pts
        if days_remaining is not None:
            urgency_score = max(4.0, 34.0 * (1.0 / (1.0 + max(0, days_remaining) / 7.0)))
        else:
            urgency_score = 10.0

        syllabus_score = remaining_ratio * 22.0  # up to 22 pts
        difficulty_score = (difficulty / 5.0) * 10.0  # up to 10 pts
        practice_bonus = min(6.0, practice_count * 2.0)  # up to 6 pts if practice sets exist
        hours_pressure = 4.0 if (daily_study_hours < 3.0 and remaining_ratio > 0.5) else 0.0

        total_score = round(
            credit_score + urgency_score + syllabus_score + difficulty_score + practice_bonus + hours_pressure,
            2,
        )

        # If completely finished, lower priority significantly
        if remaining_ratio <= 0.0:
            total_score = round(total_score * 0.35, 2)

        if total_score >= 58.0:
            level = "High"
        elif total_score >= 38.0:
            level = "Medium"
        else:
            level = "Low"

        reasons = [f"{credits:g} credits ({category})"]
        if days_remaining is not None:
            if days_remaining == 0:
                reasons.append("exam is today")
            elif days_remaining == 1:
                reasons.append("exam in 1 day")
            else:
                reasons.append(f"exam in {days_remaining} days")
        else:
            reasons.append("no upcoming exam date set")

        reasons.append(f"{round(remaining_ratio * 100)}% syllabus remaining")
        if difficulty >= 4:
            reasons.append(f"high difficulty ({difficulty}/5)")
        if practice_count > 0:
            reasons.append(f"{practice_count} practice/paper PDF(s) ready")
        if daily_study_hours < 3.0 and remaining_ratio > 0.5:
            reasons.append(f"tight daily budget ({daily_study_hours:g}h/day)")

        ranked.append(
            {
                "subject": subj,
                "subject_id": subj.id,
                "subject_name": subj.name,
                "subject_code": subj.code,
                "subject_type": subj.subject_type,
                "credits": credits,
                "category": category,
                "difficulty": difficulty,
                "total_units": total_units,
                "completed_units": completed_units,
                "completion_pct": completion_pct,
                "remaining_ratio": remaining_ratio,
                "days_remaining": days_remaining,
                "exam_date": upcoming_exam.exam_date if upcoming_exam else None,
                "practice_count": practice_count,
                "total_resources": total_resources,
                "priority_score": total_score,
                "priority_level": level,
                "explanation": f"{level} priority because of " + ", ".join(reasons) + ".",
            }
        )

    ranked.sort(key=lambda item: (-item["priority_score"], item["days_remaining"] if item["days_remaining"] is not None else 999))
    return ranked
