from datetime import datetime
import pytz

class Exam(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    subject_id = db.Column(db.Integer, db.ForeignKey('subject.id'))
    date = db.Column(db.String(10), nullable=False)  # YYYY-MM-DD
    exam_time = db.Column(db.Time, nullable=False)  # HH:MM