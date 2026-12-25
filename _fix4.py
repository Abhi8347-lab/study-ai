from pathlib import Path
p = Path('app.py')
s = p.read_text(encoding='utf-8')

old = '''    # collect pending items per subject in priority order
    pending_queue = []
    for item in ranked:
        s = item["subject"]
        if item["days_left"] is not None and item["days_left"] < 0:
            continue  # exclude passed exams from recommendations
        if s.type == "semester":
            for u in s.units:
                prog = UnitProgress.query.filter_by(user_id=user.id, unit_id=u.id).first()
                if not (prog and prog.completed):
                    pending_queue.append(
                        {
                            "subject_code": s.code,
                            "subject_name": s.name,
                            "subject_type": s.type,
                            "kind": "unit",
                            "label": f"Unit {u.number}: {u.title}",
                            "exam_date": s.exam_date.isoformat() if s.exam_date else None,
                        }
                    )
        else:
            for e in s.experiments:
                prog = ExperimentProgress.query.filter_by(user_id=user.id, experiment_id=e.id).first()
                if not (prog and prog.completed):
                    pending_queue.append(
                        {
                            "subject_code": s.code,
                            "subject_name": s.name,
                            "subject_type": s.type,
                            "kind": "experiment",
                            "label": f"Exp {e.number}: {e.title}",
                            "exam_date": s.exam_date.isoformat() if s.exam_date else None,
                        }
                    )

    # distribute 2-3 tasks per day, round-robin-ish but respecting priority by front-loading
    tasks_per_day = 3
    idx = 0
    for i in range(days):
        day = today + timedelta(days=i)
        tasks = []
        for _ in range(tasks_per_day):
            if idx < len(pending_queue):
                tasks.append(pending_queue[idx])
                idx += 1
        plan.append(
            {
                "date": day.isoformat(),
                "label": day.strftime("%a, %d %b"),
                "is_today": day == today,
                "tasks": tasks,
            }
        )
        if idx >= len(pending_queue) and i >= 6:
            # don't produce empty far-future days beyond a week if nothing left
            # but we already appended this day; trim trailing empties later
            pass'''

new = '''    # collect pending items per subject in priority order
    pending_queue = []
    for item in ranked:
        s = item["subject"]
        if item["days_left"] is not None and item["days_left"] < 0:
            continue  # exclude passed exams from recommendations
        if s.type == "semester":
            for u in s.units:
                prog = UnitProgress.query.filter_by(user_id=user.id, unit_id=u.id).first()
                if not (prog and prog.completed):
                    pending_queue.append(
                        {
                            "subject_code": s.code,
                            "subject_name": s.name,
                            "subject_type": s.type,
                            "kind": "unit",
                            "label": f"Unit {u.number}: {u.title}",
                            "exam_date": s.exam_date.isoformat() if s.exam_date else None,
                            "_exam_date_obj": s.exam_date,
                        }
                    )
        else:
            for e in s.experiments:
                prog = ExperimentProgress.query.filter_by(user_id=user.id, experiment_id=e.id).first()
                if not (prog and prog.completed):
                    pending_queue.append(
                        {
                            "subject_code": s.code,
                            "subject_name": s.name,
                            "subject_type": s.type,
                            "kind": "experiment",
                            "label": f"Exp {e.number}: {e.title}",
                            "exam_date": s.exam_date.isoformat() if s.exam_date else None,
                            "_exam_date_obj": s.exam_date,
                        }
                    )

    # Distribute tasks across days, but never schedule a task on/after its exam date.
    # (Study should happen before the exam day; same-day is too late for planning.)
    tasks_per_day = 3
    scheduled_counts = {}  # index -> count
    for i in range(days):
        day = today + timedelta(days=i)
        tasks = []
        for idx, task in enumerate(pending_queue):
            if scheduled_counts.get(idx, 0) >= 1:
                continue
            exam_dt = task.get("_exam_date_obj")
            # Skip tasks whose exam has no date only? No, allow TBA.
            # Do not schedule on or after exam date.
            if exam_dt is not None and day >= exam_dt:
                continue
            tasks.append({k: v for k, v in task.items() if not k.startswith("_")})
            scheduled_counts[idx] = 1
            if len(tasks) >= tasks_per_day:
                break
        plan.append(
            {
                "date": day.isoformat(),
                "label": day.strftime("%a, %d %b"),
                "is_today": day == today,
                "tasks": tasks,
            }
        )'''
if old not in s:
    print('NOT FOUND')
    # debug
    import sys; sys.exit(1)
s = s.replace(old, new, 1)
p.write_text(s, encoding='utf-8')
print('ok')
