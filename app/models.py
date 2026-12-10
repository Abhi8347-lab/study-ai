from datetime import datetime, date, timezone
import json
from flask_login import UserMixin
from werkzeug.security import check_password_hash, generate_password_hash
from app.extensions import db


def utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


class UserSession(db.Model):
    __tablename__ = "user_sessions"

    id = db.Column(db.Integer, primary_key=True)
    session_token = db.Column(db.String(64), unique=True, nullable=False, index=True)
    display_name = db.Column(db.String(80), nullable=False)
    is_active = db.Column(db.Boolean, default=True, nullable=False)
    last_seen_at = db.Column(db.DateTime, default=utcnow, nullable=False, index=True)
    last_page = db.Column(db.String(255), default="/dashboard")
    user_agent = db.Column(db.String(255), nullable=True)
    ip_address = db.Column(db.String(64), nullable=True)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)
    updated_at = db.Column(db.DateTime, default=utcnow, onupdate=utcnow, nullable=False)

    unit_progresses = db.relationship(
        "UnitProgress", backref="student_session", lazy="dynamic", cascade="all, delete-orphan"
    )
    practical_progresses = db.relationship(
        "PracticalProgress", backref="student_session", lazy="dynamic", cascade="all, delete-orphan"
    )
    study_tasks = db.relationship(
        "StudyTask", backref="student_session", lazy="dynamic", cascade="all, delete-orphan"
    )
    daily_schedules = db.relationship(
        "DailySchedule", backref="student_session", lazy="dynamic", cascade="all, delete-orphan"
    )
    activities = db.relationship(
        "StudentActivity", backref="student_session", lazy="dynamic", cascade="all, delete-orphan"
    )
    settings = db.relationship(
        "UserSettings", backref="student_session", uselist=False, cascade="all, delete-orphan"
    )

    def is_currently_active(self, window_seconds: int = 180) -> bool:
        if not self.is_active or not self.last_seen_at:
            return False
        delta = (utcnow() - self.last_seen_at).total_seconds()
        return delta <= window_seconds


class Admin(UserMixin, db.Model):
    __tablename__ = "admins"

    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(64), unique=True, nullable=False, index=True)
    email = db.Column(db.String(120), unique=True, nullable=False, index=True)
    display_name = db.Column(db.String(100), nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(32), default="admin", nullable=False)  # 'super_admin' or 'admin'
    is_active = db.Column(db.Boolean, default=True, nullable=False)

    can_manage_notes = db.Column(db.Boolean, default=True, nullable=False)
    can_manage_subjects = db.Column(db.Boolean, default=True, nullable=False)
    can_manage_timetables = db.Column(db.Boolean, default=True, nullable=False)
    can_manage_practicals = db.Column(db.Boolean, default=True, nullable=False)
    can_view_analytics = db.Column(db.Boolean, default=True, nullable=False)

    invited_by_id = db.Column(db.Integer, db.ForeignKey("admins.id"), nullable=True)
    last_login_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)
    updated_at = db.Column(db.DateTime, default=utcnow, onupdate=utcnow, nullable=False)

    def set_password(self, password: str) -> None:
        self.password_hash = generate_password_hash(password)

    def check_password(self, password: str) -> bool:
        return check_password_hash(self.password_hash, password)

    @property
    def is_super_admin(self) -> bool:
        return self.role == "super_admin"

    def has_permission(self, permission: str) -> bool:
        if not self.is_active:
            return False
        if self.is_super_admin:
            return True
        return bool(getattr(self, permission, False))

    def get_id(self) -> str:
        return str(self.id)


class AdminInvitation(db.Model):
    __tablename__ = "admin_invitations"

    id = db.Column(db.Integer, primary_key=True)
    token_hash = db.Column(db.String(128), unique=True, nullable=False, index=True)
    label = db.Column(db.String(120), nullable=True)
    invited_email = db.Column(db.String(120), nullable=True)
    permissions_json = db.Column(db.Text, default="{}", nullable=False)
    created_by_id = db.Column(db.Integer, db.ForeignKey("admins.id"), nullable=False)
    expires_at = db.Column(db.DateTime, nullable=False)
    is_used = db.Column(db.Boolean, default=False, nullable=False)
    used_at = db.Column(db.DateTime, nullable=True)
    used_by_admin_id = db.Column(db.Integer, db.ForeignKey("admins.id"), nullable=True)
    is_revoked = db.Column(db.Boolean, default=False, nullable=False)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)

    created_by = db.relationship("Admin", foreign_keys=[created_by_id])
    used_by = db.relationship("Admin", foreign_keys=[used_by_admin_id])

    @property
    def permissions(self) -> dict:
        try:
            return json.loads(self.permissions_json or "{}")
        except json.JSONDecodeError:
            return {}

    @permissions.setter
    def permissions(self, value: dict) -> None:
        self.permissions_json = json.dumps(value or {})

    @property
    def is_valid(self) -> bool:
        return (
            not self.is_used
            and not self.is_revoked
            and self.expires_at > utcnow()
        )


class Subject(db.Model):
    __tablename__ = "subjects"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    slug = db.Column(db.String(120), unique=True, nullable=False, index=True)
    code = db.Column(db.String(32), unique=True, nullable=False, index=True)
    subject_type = db.Column(db.String(32), default="theory", nullable=False)  # 'theory' or 'practical'
    description = db.Column(db.Text, nullable=True)
    difficulty = db.Column(db.Integer, default=3, nullable=False)  # 1..5
    is_active = db.Column(db.Boolean, default=True, nullable=False)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)
    updated_at = db.Column(db.DateTime, default=utcnow, onupdate=utcnow, nullable=False)

    credit_info = db.relationship(
        "SubjectCredit", backref="subject", uselist=False, cascade="all, delete-orphan"
    )
    units = db.relationship(
        "Unit",
        backref="subject",
        order_by="Unit.unit_number",
        cascade="all, delete-orphan",
    )
    examinations = db.relationship(
        "Examination", backref="subject", cascade="all, delete-orphan"
    )
    resources = db.relationship(
        "StudyResource", backref="subject", cascade="all, delete-orphan"
    )


class SubjectCredit(db.Model):
    __tablename__ = "subject_credits"

    id = db.Column(db.Integer, primary_key=True)
    subject_id = db.Column(
        db.Integer, db.ForeignKey("subjects.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    credits = db.Column(db.Float, default=3.0, nullable=False)
    category = db.Column(db.String(64), default="BSC", nullable=False)  # BSC, ESC, HSMC, PCC
    unit_count = db.Column(db.Integer, default=5, nullable=False)
    lecture_hours = db.Column(db.Integer, default=3, nullable=False)
    tutorial_hours = db.Column(db.Integer, default=0, nullable=False)
    practical_hours = db.Column(db.Integer, default=0, nullable=False)
    updated_at = db.Column(db.DateTime, default=utcnow, onupdate=utcnow, nullable=False)


class Unit(db.Model):
    __tablename__ = "units"
    __table_args__ = (
        db.UniqueConstraint("subject_id", "unit_number", name="uq_subject_unit_number"),
    )

    id = db.Column(db.Integer, primary_key=True)
    subject_id = db.Column(
        db.Integer, db.ForeignKey("subjects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    unit_number = db.Column(db.Integer, nullable=False)
    title = db.Column(db.String(160), nullable=False)
    syllabus_topics = db.Column(db.Text, nullable=True)
    estimated_hours = db.Column(db.Float, default=4.0, nullable=False)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)
    updated_at = db.Column(db.DateTime, default=utcnow, onupdate=utcnow, nullable=False)

    resources = db.relationship("StudyResource", backref="unit", lazy="dynamic")


class Examination(db.Model):
    __tablename__ = "examinations"

    id = db.Column(db.Integer, primary_key=True)
    subject_id = db.Column(
        db.Integer, db.ForeignKey("subjects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    exam_type = db.Column(
        db.String(32), default="semester", nullable=False, index=True
    )  # 'semester' or 'external_practical'
    title = db.Column(db.String(160), nullable=True)
    exam_date = db.Column(db.Date, nullable=False, index=True)
    session_time = db.Column(db.String(64), default="FN (10:00 AM - 01:00 PM)", nullable=False)
    venue = db.Column(db.String(120), nullable=True)
    notes = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)
    updated_at = db.Column(db.DateTime, default=utcnow, onupdate=utcnow, nullable=False)

    @property
    def days_remaining(self) -> int:
        return (self.exam_date - date.today()).days


class StudyResource(db.Model):
    __tablename__ = "study_resources"

    RESOURCE_CATEGORIES = {
        "class_notes": "Class Notes",
        "practice_questions": "Practice Questions",
        "previous_papers": "Previous Mid Exam Papers",
        "additional_material": "Additional Study Material",
        "summary": "Summary",
        "revision_material": "Revision Material",
        "lab_manual": "Laboratory Manual",
        "lab_record": "Record",
        "lab_observation": "Observation",
        "lab_additional": "Additional Lab Material",
    }

    THEORY_CATEGORIES = [
        "class_notes",
        "practice_questions",
        "previous_papers",
        "additional_material",
        "summary",
        "revision_material",
    ]

    PRACTICAL_CATEGORIES = [
        "lab_manual",
        "lab_record",
        "lab_observation",
        "lab_additional",
    ]

    id = db.Column(db.Integer, primary_key=True)
    subject_id = db.Column(
        db.Integer, db.ForeignKey("subjects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    unit_id = db.Column(
        db.Integer, db.ForeignKey("units.id", ondelete="SET NULL"), nullable=True, index=True
    )
    category = db.Column(db.String(40), nullable=False, index=True)
    title = db.Column(db.String(200), nullable=False)
    description = db.Column(db.Text, nullable=True)
    original_filename = db.Column(db.String(255), nullable=False)
    stored_rel_path = db.Column(db.String(500), nullable=False)
    mime_type = db.Column(db.String(100), default="application/pdf", nullable=False)
    file_size_bytes = db.Column(db.Integer, default=0, nullable=False)
    extracted_text = db.Column(db.Text, nullable=True)
    uploaded_by_id = db.Column(db.Integer, db.ForeignKey("admins.id", ondelete="SET NULL"), nullable=True)
    is_published = db.Column(db.Boolean, default=True, nullable=False)
    download_count = db.Column(db.Integer, default=0, nullable=False)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False, index=True)
    updated_at = db.Column(db.DateTime, default=utcnow, onupdate=utcnow, nullable=False)

    uploaded_by = db.relationship("Admin", foreign_keys=[uploaded_by_id])
    blob = db.relationship(
        "ResourceBlob", backref="resource", uselist=False, cascade="all, delete-orphan"
    )

    @property
    def category_label(self) -> str:
        return self.RESOURCE_CATEGORIES.get(self.category, self.category.replace("_", " ").title())

    @property
    def file_size_display(self) -> str:
        size = float(self.file_size_bytes or 0)
        if size < 1024:
            return f"{int(size)} B"
        if size < 1024 * 1024:
            return f"{size / 1024:.1f} KB"
        return f"{size / (1024 * 1024):.2f} MB"


class ResourceBlob(db.Model):
    """Stores PDF binary payload in database when deployed to ephemeral serverless environments like Vercel."""

    __tablename__ = "resource_blobs"

    id = db.Column(db.Integer, primary_key=True)
    resource_id = db.Column(
        db.Integer, db.ForeignKey("study_resources.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    data = db.Column(db.LargeBinary, nullable=False)
    updated_at = db.Column(db.DateTime, default=utcnow, onupdate=utcnow, nullable=False)


class UnitProgress(db.Model):
    __tablename__ = "unit_progress"
    __table_args__ = (
        db.UniqueConstraint("student_session_id", "unit_id", name="uq_student_unit_progress"),
    )

    id = db.Column(db.Integer, primary_key=True)
    student_session_id = db.Column(
        db.Integer, db.ForeignKey("user_sessions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    unit_id = db.Column(
        db.Integer, db.ForeignKey("units.id", ondelete="CASCADE"), nullable=False, index=True
    )
    is_completed = db.Column(db.Boolean, default=False, nullable=False)
    confidence_level = db.Column(db.Integer, default=3, nullable=False)
    completed_at = db.Column(db.DateTime, nullable=True)
    updated_at = db.Column(db.DateTime, default=utcnow, onupdate=utcnow, nullable=False)

    unit = db.relationship("Unit")


class PracticalProgress(db.Model):
    __tablename__ = "practical_progress"
    __table_args__ = (
        db.UniqueConstraint("student_session_id", "subject_id", name="uq_student_practical_progress"),
    )

    id = db.Column(db.Integer, primary_key=True)
    student_session_id = db.Column(
        db.Integer, db.ForeignKey("user_sessions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    subject_id = db.Column(
        db.Integer, db.ForeignKey("subjects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    record_ready = db.Column(db.Boolean, default=False, nullable=False)
    observation_ready = db.Column(db.Boolean, default=False, nullable=False)
    status = db.Column(db.String(32), default="Not Started", nullable=False)
    updated_at = db.Column(db.DateTime, default=utcnow, onupdate=utcnow, nullable=False)


class DailySchedule(db.Model):
    __tablename__ = "daily_schedules"
    __table_args__ = (
        db.UniqueConstraint("student_session_id", "schedule_date", name="uq_student_schedule_date"),
    )

    id = db.Column(db.Integer, primary_key=True)
    student_session_id = db.Column(
        db.Integer, db.ForeignKey("user_sessions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    schedule_date = db.Column(db.Date, nullable=False, index=True)
    target_hours = db.Column(db.Float, default=3.5, nullable=False)
    notes = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)
    updated_at = db.Column(db.DateTime, default=utcnow, onupdate=utcnow, nullable=False)

    tasks = db.relationship(
        "StudyTask", backref="daily_schedule", cascade="all, delete-orphan"
    )


class StudyTask(db.Model):
    __tablename__ = "study_tasks"

    id = db.Column(db.Integer, primary_key=True)
    student_session_id = db.Column(
        db.Integer, db.ForeignKey("user_sessions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    daily_schedule_id = db.Column(
        db.Integer, db.ForeignKey("daily_schedules.id", ondelete="CASCADE"), nullable=True, index=True
    )
    subject_id = db.Column(
        db.Integer, db.ForeignKey("subjects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    unit_id = db.Column(db.Integer, db.ForeignKey("units.id", ondelete="SET NULL"), nullable=True)
    resource_id = db.Column(
        db.Integer, db.ForeignKey("study_resources.id", ondelete="SET NULL"), nullable=True
    )
    scheduled_date = db.Column(db.Date, nullable=False, index=True)
    start_slot = db.Column(db.String(32), default="18:00", nullable=False)
    duration_minutes = db.Column(db.Integer, default=60, nullable=False)
    task_type = db.Column(db.String(32), default="study", nullable=False)
    title = db.Column(db.String(200), nullable=False)
    description = db.Column(db.Text, nullable=True)
    priority = db.Column(db.String(16), default="Medium", nullable=False)
    priority_score = db.Column(db.Float, default=0.0, nullable=False)
    is_completed = db.Column(db.Boolean, default=False, nullable=False)
    was_rescheduled = db.Column(db.Boolean, default=False, nullable=False)
    reschedule_count = db.Column(db.Integer, default=0, nullable=False)
    completed_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)
    updated_at = db.Column(db.DateTime, default=utcnow, onupdate=utcnow, nullable=False)

    subject = db.relationship("Subject")
    unit = db.relationship("Unit")
    resource = db.relationship("StudyResource")


class StudentActivity(db.Model):
    __tablename__ = "student_activities"

    id = db.Column(db.Integer, primary_key=True)
    student_session_id = db.Column(
        db.Integer, db.ForeignKey("user_sessions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    resource_id = db.Column(
        db.Integer, db.ForeignKey("study_resources.id", ondelete="SET NULL"), nullable=True
    )
    action = db.Column(db.String(64), nullable=False)
    details = db.Column(db.String(255), nullable=True)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False, index=True)

    resource = db.relationship("StudyResource")


class UserSettings(db.Model):
    __tablename__ = "user_settings"

    id = db.Column(db.Integer, primary_key=True)
    student_session_id = db.Column(
        db.Integer, db.ForeignKey("user_sessions.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    theme = db.Column(db.String(16), default="light", nullable=False)
    daily_study_hours = db.Column(db.Float, default=3.5, nullable=False)
    preferred_start_time = db.Column(db.String(16), default="18:00", nullable=False)
    include_buffer_time = db.Column(db.Boolean, default=True, nullable=False)
    updated_at = db.Column(db.DateTime, default=utcnow, onupdate=utcnow, nullable=False)


class SiteSetting(db.Model):
    __tablename__ = "site_settings"

    id = db.Column(db.Integer, primary_key=True)
    key = db.Column(db.String(80), unique=True, nullable=False, index=True)
    value = db.Column(db.Text, nullable=True)
    updated_at = db.Column(db.DateTime, default=utcnow, onupdate=utcnow, nullable=False)
