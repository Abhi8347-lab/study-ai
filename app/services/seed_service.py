import os
from datetime import date, timedelta
from flask import current_app
from sqlalchemy.exc import IntegrityError
from app.extensions import db
from app.models import Admin, Examination, SiteSetting, Subject, SubjectCredit, Unit


GRIET_INITIAL_SUBJECTS = [
    {
        "name": "Linear Algebra and Calculus",
        "slug": "mathematics",
        "code": "GR24A1001",
        "subject_type": "theory",
        "difficulty": 4,
        "description": "GRIET B.Tech First-Year Mathematics covering matrices, eigenvalues, multivariable calculus, and vector integration.",
        "credits": 4.0,
        "category": "BSC",
        "lecture_hours": 3,
        "tutorial_hours": 1,
        "practical_hours": 0,
        "units": [
            (1, "Matrices and Linear Systems", "Rank, Echelon form, Gauss-Jordan, consistency of linear equations."),
            (2, "Eigenvalues and Eigenvectors", "Cayley-Hamilton theorem, diagonalization, quadratic forms."),
            (3, "Multivariable Calculus", "Partial derivatives, Jacobians, Taylor series, maxima and minima."),
            (4, "Multiple Integrals", "Double and triple integrals, change of order, area and volume."),
            (5, "Vector Calculus", "Gradient, divergence, curl, Green's, Stokes', and Gauss divergence theorems."),
        ],
        "exam_offset_days": 10,
        "session_time": "FN (10:00 AM - 01:00 PM)",
    },
    {
        "name": "Engineering Chemistry",
        "slug": "chemistry",
        "code": "GR24A1004",
        "subject_type": "theory",
        "difficulty": 3,
        "description": "GRIET B.Tech First-Year Engineering Chemistry covering water technology, electrochemistry, batteries, polymers, and instrumental analysis.",
        "credits": 3.0,
        "category": "BSC",
        "lecture_hours": 3,
        "tutorial_hours": 0,
        "practical_hours": 0,
        "units": [
            (1, "Water Technology", "Hardness of water, EDTA method, boiler troubles, softening processes, reverse osmosis."),
            (2, "Electrochemistry and Corrosion", "Nernst equation, EMF, electrochemical series, corrosion theories and control."),
            (3, "Battery Chemistry and Fuels", "Primary & secondary batteries, Li-ion, fuel cells, calorific value, proximate & ultimate analysis."),
            (4, "Polymers and Smart Materials", "Polymerization mechanisms, plastics, elastomers, conducting polymers, biodegradable polymers."),
            (5, "Instrumental Techniques & Nanomaterials", "UV-Vis, IR spectroscopy basics, nanomaterials synthesis and engineering applications."),
        ],
        "exam_offset_days": 14,
        "session_time": "FN (10:00 AM - 01:00 PM)",
    },
    {
        "name": "Fundamentals of Web Engineering",
        "slug": "fwe",
        "code": "GR24A1006",
        "subject_type": "theory",
        "difficulty": 3,
        "description": "Core web engineering concepts: HTML5 semantic markup, CSS3 layouts, JavaScript DOM, HTTP fundamentals, and responsive design.",
        "credits": 3.0,
        "category": "ESC",
        "lecture_hours": 3,
        "tutorial_hours": 0,
        "practical_hours": 0,
        "units": [
            (1, "Web Fundamentals and HTML5", "Internet architecture, HTTP request/response, semantic HTML5 tags, forms and accessibility."),
            (2, "CSS3 and Responsive Layouts", "Selectors, box model, Flexbox, CSS Grid, media queries, and UI design systems."),
            (3, "JavaScript Essentials", "Variables, functions, arrays, objects, ES6 syntax, and asynchronous fundamentals."),
            (4, "DOM Manipulation and Events", "DOM tree traversal, event bubbling, form validation, Fetch API basics."),
            (5, "Web Deployment and Best Practices", "Client-server integration, browser storage, performance, and web security basics."),
        ],
        "exam_offset_days": 18,
        "session_time": "FN (10:00 AM - 01:00 PM)",
    },
    {
        "name": "Basic Electrical Engineering",
        "slug": "bee",
        "code": "GR24A1007",
        "subject_type": "theory",
        "difficulty": 4,
        "description": "DC and AC circuit analysis, transformers, electrical machines, and domestic electrical installations.",
        "credits": 3.0,
        "category": "ESC",
        "lecture_hours": 3,
        "tutorial_hours": 0,
        "practical_hours": 0,
        "units": [
            (1, "DC Circuits", "Ohm's law, Kirchhoff's laws, nodal and mesh analysis, Superposition and Thevenin theorems."),
            (2, "AC Circuits", "Phasor representation, RLC series and parallel circuits, resonance, power factor."),
            (3, "Transformers", "Working principle, EMF equation, equivalent circuit, losses and efficiency."),
            (4, "Electrical Machines", "DC motors, three-phase induction motors, synchronous generators basics."),
            (5, "Electrical Installations", "Switchgear, MCB, earthing, batteries, and energy consumption calculations."),
        ],
        "exam_offset_days": 22,
        "session_time": "AN (02:00 PM - 05:00 PM)",
    },
    {
        "name": "English for Skill Enhancement",
        "slug": "english",
        "code": "GR24A1002",
        "subject_type": "theory",
        "difficulty": 2,
        "description": "Academic communication, technical writing, comprehension, and professional presentation skills.",
        "credits": 2.0,
        "category": "HSMC",
        "lecture_hours": 2,
        "tutorial_hours": 0,
        "practical_hours": 0,
        "units": [
            (1, "Vocabulary and Grammar Foundations", "Word formation, tenses, active/passive voice, sentence structure."),
            (2, "Reading Comprehension", "Skimming, scanning, inference, critical reading of technical texts."),
            (3, "Technical Writing", "Paragraph unity, formal letters, emails, precis and technical reports."),
            (4, "Listening and Speaking Skills", "Phonetics, stress, intonation, group discussions and interviews."),
            (5, "Professional Communication", "Workplace ethics, presentation design, resume and SOP drafting."),
        ],
        "exam_offset_days": 25,
        "session_time": "FN (10:00 AM - 01:00 PM)",
    },
    # External Practicals (ECL, FWE, EWS)
    {
        "name": "Engineering Chemistry Lab (ECL)",
        "slug": "ecl",
        "code": "GR24A1014",
        "subject_type": "practical",
        "difficulty": 2,
        "description": "External practical laboratory covering volumetric analysis, conductometry, potentiometry, and water hardness experiments.",
        "credits": 1.5,
        "category": "BSC Lab",
        "lecture_hours": 0,
        "tutorial_hours": 0,
        "practical_hours": 3,
        "units": [],
        "exam_offset_days": 6,
        "session_time": "FN (09:30 AM - 12:30 PM)",
    },
    {
        "name": "Fundamentals of Web Engineering Lab (FWE)",
        "slug": "fwe-lab",
        "code": "GR24A1016",
        "subject_type": "practical",
        "difficulty": 2,
        "description": "External practical laboratory for HTML5, CSS3, responsive layouts, and interactive JavaScript exercises.",
        "credits": 1.5,
        "category": "ESC Lab",
        "lecture_hours": 0,
        "tutorial_hours": 0,
        "practical_hours": 3,
        "units": [],
        "exam_offset_days": 8,
        "session_time": "AN (01:30 PM - 04:30 PM)",
    },
    {
        "name": "Engineering Workshop (EWS)",
        "slug": "ews",
        "code": "GR24A1018",
        "subject_type": "practical",
        "difficulty": 2,
        "description": "External practical workshop covering carpentry, fitting, tin smithy, house wiring, and foundry basics.",
        "credits": 1.5,
        "category": "ESC Lab",
        "lecture_hours": 0,
        "tutorial_hours": 0,
        "practical_hours": 3,
        "units": [],
        "exam_offset_days": 9,
        "session_time": "FN (09:30 AM - 12:30 PM)",
    },
]

DEFAULT_SITE_SETTINGS = {
    "institution_name": "Gokaraju Rangaraju Institute of Engineering and Technology (GRIET)",
    "semester_label": "B.Tech I Year - Semester I (GR24 Regulation)",
    "announcement_banner": "Welcome to StudyFlow AI. Official class notes, practice sets, and lab manuals are published by authorised portal administrators.",
    "default_daily_hours": "3.5",
}


def seed_initial_data() -> None:
    """Idempotently seeds GRIET default subjects, credits, units, sample dates, settings, and env Super Admin."""
    try:
        # Seed default site settings
        for key, value in DEFAULT_SITE_SETTINGS.items():
            if not SiteSetting.query.filter_by(key=key).first():
                db.session.add(SiteSetting(key=key, value=value))

        # Only seed subjects if subjects table is empty
        if Subject.query.count() == 0:
            today = date.today()
            for item in GRIET_INITIAL_SUBJECTS:
                subject = Subject(
                    name=item["name"],
                    slug=item["slug"],
                    code=item["code"],
                    subject_type=item["subject_type"],
                    description=item["description"],
                    difficulty=item["difficulty"],
                    is_active=True,
                )
                db.session.add(subject)
                db.session.flush()

                credit = SubjectCredit(
                    subject_id=subject.id,
                    credits=item["credits"],
                    category=item["category"],
                    unit_count=len(item["units"]),
                    lecture_hours=item["lecture_hours"],
                    tutorial_hours=item["tutorial_hours"],
                    practical_hours=item["practical_hours"],
                )
                db.session.add(credit)

                for unit_num, title, topics in item["units"]:
                    db.session.add(
                        Unit(
                            subject_id=subject.id,
                            unit_number=unit_num,
                            title=title,
                            syllabus_topics=topics,
                            estimated_hours=4.0,
                        )
                    )

                exam_type = "external_practical" if item["subject_type"] == "practical" else "semester"
                db.session.add(
                    Examination(
                        subject_id=subject.id,
                        exam_type=exam_type,
                        title=f"{item['name']} Examination",
                        exam_date=today + timedelta(days=item["exam_offset_days"]),
                        session_time=item["session_time"],
                        venue="GRIET Exam Block" if exam_type == "semester" else "GRIET Lab Block",
                    )
                )

        # Bootstrap Super Admin from environment variables if no Super Admin exists yet
        super_admin_password = (
            current_app.config.get("SUPER_ADMIN_PASSWORD")
            or os.environ.get("SUPER_ADMIN_PASSWORD", "")
        ).strip()
        if super_admin_password and not Admin.query.filter_by(role="super_admin").first():
            username = (
                current_app.config.get("SUPER_ADMIN_USERNAME")
                or os.environ.get("SUPER_ADMIN_USERNAME")
                or "superadmin"
            ).strip().lower()
            email = (
                current_app.config.get("SUPER_ADMIN_EMAIL")
                or os.environ.get("SUPER_ADMIN_EMAIL")
                or "admin@griet-studyflow.local"
            ).strip().lower()
            display_name = (
                current_app.config.get("SUPER_ADMIN_NAME")
                or os.environ.get("SUPER_ADMIN_NAME")
                or "Site Owner"
            ).strip()
            admin = Admin(
                username=username,
                email=email,
                display_name=display_name,
                role="super_admin",
                is_active=True,
                can_manage_notes=True,
                can_manage_subjects=True,
                can_manage_timetables=True,
                can_manage_practicals=True,
                can_view_analytics=True,
            )
            admin.set_password(super_admin_password)
            db.session.add(admin)

        db.session.commit()
    except IntegrityError:
        db.session.rollback()


def get_site_setting(key: str, default: str = "") -> str:
    row = SiteSetting.query.filter_by(key=key).first()
    return row.value if row and row.value is not None else default
