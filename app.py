from datetime import datetime, timedelta
import pytz

# Indian time zone
kolkata_tz = pytz.timezone('Asia/Kolkata')

def get_upcoming_exams(subject_id):
    # Query exams for the subject, filtering by date and time
    exams = Exam.query.filter(
        Exam.subject_id == subject_id,
        Exam.date >= datetime.now(kolkata_tz).date()
    ).all()

    # For exams on the same day, check if current time is before exam time
    for exam in exams:
        exam_datetime = datetime.strptime(exam.date, '%Y-%m-%d')  # Assuming date format is YYYY-MM-DD
        exam_datetime = exam_datetime.replace(hour=exam.exam_time.hour, minute=exam.exam_time.minute)
        if exam_datetime < datetime.now(kolkata_tz):
            exams.remove(exam)

    return exams