"""Flask application factory for the Digital No Due Management System."""

from __future__ import annotations

import os
from datetime import timedelta
from pathlib import Path

from flask import Flask, render_template

from app.auth import load_current_user
from app.db import close_db, init_db
from app.seed import seed_database


def create_app(test_config: dict | None = None) -> Flask:
    """Create and configure the Flask application instance."""
    base_dir = Path(__file__).resolve().parent.parent
    app = Flask(
        __name__,
        template_folder=str(base_dir / "templates"),
        static_folder=str(base_dir / "static"),
    )

    app.config.from_mapping(
        SECRET_KEY=os.environ.get("SECRET_KEY", "siet-digital-nodue-secret-key-2026"),
        DATABASE_PATH=os.environ.get("DATABASE_PATH", str(base_dir / "instance" / "nodue.db")),
        UPLOAD_FOLDER=os.environ.get("UPLOAD_FOLDER", str(base_dir / "uploads" / "receipts")),
        MAX_CONTENT_LENGTH=5 * 1024 * 1024,  # 5 MB max upload
        PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        AUTO_SEED=True,
    )

    if test_config:
        app.config.update(test_config)

    os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)
    os.makedirs(os.path.dirname(app.config["DATABASE_PATH"]), exist_ok=True)

    app.teardown_appcontext(close_db)
    app.before_request(load_current_user)

    # Register blueprints
    from app.routes.admin import admin_bp
    from app.routes.api import api_bp
    from app.routes.faculty import faculty_bp
    from app.routes.library import library_bp
    from app.routes.main import main_bp
    from app.routes.office import office_bp
    from app.routes.student import student_bp

    app.register_blueprint(main_bp)
    app.register_blueprint(student_bp)
    app.register_blueprint(faculty_bp)
    app.register_blueprint(library_bp)
    app.register_blueprint(office_bp)
    app.register_blueprint(admin_bp)
    app.register_blueprint(api_bp)

    @app.errorhandler(403)
    def forbidden(_err):
        return render_template("error.html", code=403, title="Access Forbidden", message="You do not have permission to access this portal or resource."), 403

    @app.errorhandler(404)
    def not_found(_err):
        return render_template("error.html", code=404, title="Page Not Found", message="The requested page or record could not be found."), 404

    with app.app_context():
        init_db()
        from app.migrations import migrate_application_subject_reviews, migrate_to_encrypted_fields
        migrate_to_encrypted_fields()
        if app.config.get("AUTO_SEED", True):
            seed_database()
        migrate_application_subject_reviews()

    return app
