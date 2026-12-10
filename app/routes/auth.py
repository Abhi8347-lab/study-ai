import hashlib
from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_user, logout_user
from app.extensions import db
from app.models import Admin, AdminInvitation, utcnow
from app.utils.security import rate_limit

auth_bp = Blueprint("auth", __name__, url_prefix="/auth")


def _hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


@auth_bp.route("/setup", methods=["GET", "POST"])
@rate_limit(max_requests=10, window_seconds=300)
def setup_super_admin():
    """
    First-run setup wizard for creating the Super Admin account when no Super Admin exists yet.
    Automatically locks itself once a Super Admin exists in the database.
    """
    if Admin.query.filter_by(role="super_admin").count() > 0:
        flash("Super Admin account is already configured. Please sign in.", "info")
        return redirect(url_for("auth.login"))

    if request.method == "POST":
        username = (request.form.get("username") or "").strip().lower()
        email = (request.form.get("email") or "").strip().lower()
        display_name = (request.form.get("display_name") or "").strip()
        password = request.form.get("password") or ""
        confirm_password = request.form.get("confirm_password") or ""

        if len(username) < 3 or "@" not in email or not display_name:
            flash("Please provide a valid username (3+ chars), email, and display name.", "danger")
            return render_template("auth/setup.html")
        if len(password) < 8:
            flash("Password must be at least 8 characters long.", "danger")
            return render_template("auth/setup.html")
        if password != confirm_password:
            flash("Passwords do not match.", "danger")
            return render_template("auth/setup.html")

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
        admin.set_password(password)
        db.session.add(admin)
        db.session.commit()
        login_user(admin)
        flash("Super Admin account created. Welcome to StudyFlow AI Admin Portal.", "success")
        return redirect(url_for("admin.dashboard"))

    return render_template("auth/setup.html")


@auth_bp.route("/login", methods=["GET", "POST"])
@rate_limit(max_requests=12, window_seconds=60)
def login():
    if current_user.is_authenticated and isinstance(current_user._get_current_object(), Admin):
        return redirect(url_for("admin.dashboard"))

    needs_setup = Admin.query.filter_by(role="super_admin").count() == 0

    if request.method == "POST":
        identifier = (request.form.get("identifier") or "").strip().lower()
        password = request.form.get("password") or ""
        remember = bool(request.form.get("remember"))

        admin = Admin.query.filter(
            (Admin.username == identifier) | (Admin.email == identifier)
        ).first()

        if not admin or not admin.check_password(password):
            flash("Invalid administrator credentials.", "danger")
            return render_template("auth/login.html", needs_setup=needs_setup), 401

        if not admin.is_active:
            flash("This administrator account has been revoked or deactivated by the Super Admin.", "danger")
            return render_template("auth/login.html", needs_setup=needs_setup), 403

        admin.last_login_at = utcnow()
        db.session.commit()
        login_user(admin, remember=remember)

        next_url = request.args.get("next")
        if next_url and next_url.startswith("/"):
            return redirect(next_url)
        return redirect(url_for("admin.dashboard"))

    return render_template("auth/login.html", needs_setup=needs_setup)


@auth_bp.route("/logout", methods=["POST"])
def logout():
    logout_user()
    flash("You have been signed out of the Admin Portal.", "info")
    return redirect(url_for("student.welcome"))


@auth_bp.route("/invite/<token>", methods=["GET", "POST"])
@rate_limit(max_requests=12, window_seconds=120)
def accept_invite(token: str):
    token_hash = _hash_token(token)
    invitation = AdminInvitation.query.filter_by(token_hash=token_hash).first()
    if not invitation or not invitation.is_valid:
        return render_template("auth/invite_invalid.html"), 400

    if request.method == "POST":
        username = (request.form.get("username") or "").strip().lower()
        email = (request.form.get("email") or "").strip().lower()
        display_name = (request.form.get("display_name") or "").strip()
        password = request.form.get("password") or ""
        confirm_password = request.form.get("confirm_password") or ""

        if len(username) < 3 or "@" not in email or not display_name:
            flash("Please provide a valid username, email, and display name.", "danger")
            return render_template("auth/accept_invite.html", invitation=invitation, token=token)
        if len(password) < 8:
            flash("Password must be at least 8 characters long.", "danger")
            return render_template("auth/accept_invite.html", invitation=invitation, token=token)
        if password != confirm_password:
            flash("Passwords do not match.", "danger")
            return render_template("auth/accept_invite.html", invitation=invitation, token=token)
        if Admin.query.filter((Admin.username == username) | (Admin.email == email)).first():
            flash("Username or email is already registered.", "danger")
            return render_template("auth/accept_invite.html", invitation=invitation, token=token)

        perms = invitation.permissions
        new_admin = Admin(
            username=username,
            email=email,
            display_name=display_name,
            role="admin",
            is_active=True,
            can_manage_notes=bool(perms.get("can_manage_notes", True)),
            can_manage_subjects=bool(perms.get("can_manage_subjects", False)),
            can_manage_timetables=bool(perms.get("can_manage_timetables", False)),
            can_manage_practicals=bool(perms.get("can_manage_practicals", True)),
            can_view_analytics=bool(perms.get("can_view_analytics", True)),
            invited_by_id=invitation.created_by_id,
            last_login_at=utcnow(),
        )
        new_admin.set_password(password)
        db.session.add(new_admin)
        db.session.flush()

        invitation.is_used = True
        invitation.used_at = utcnow()
        invitation.used_by_admin_id = new_admin.id
        db.session.commit()

        login_user(new_admin)
        flash("Administrator account activated. Welcome to StudyFlow AI!", "success")
        return redirect(url_for("admin.dashboard"))

    return render_template("auth/accept_invite.html", invitation=invitation, token=token)
