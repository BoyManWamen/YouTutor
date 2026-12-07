"""YouTutor web application.

Install with python -m pip install -r requirements.txt, then run python yoututor_app.py.
In PowerShell, set $env:GEMINI_API_KEY="YOUR_GEMINI_API_KEY" before running.
Replace the placeholder with a real key for live tutoring.
GEMINI_MODEL selects a different supported model. Open http://127.0.0.1:5000.
"""

import argparse
import hmac
import os
from pathlib import Path
import secrets
import sqlite3

from flask import Flask, g, jsonify, render_template, request, session
from werkzeug.exceptions import HTTPException

from gemini_tutor import GeminiError, GeminiTutor
from yoututor_db import SessionChangedError, YouTutorDB


def _load_dotenv(path=None):
    """Load key=value pairs from a local .env file without overriding set env vars."""
    env_path = Path(path) if path else Path(__file__).with_name(".env")
    if not env_path.is_file():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        if key and os.environ.get(key, "") in ("", "YOUR_GEMINI_API_KEY", "your-real-api-key"):
            os.environ[key] = value


def create_app(database=None, tutor=None):
    """Create a local web app with a separate SQLite connection for each request."""
    if tutor is None:
        _load_dotenv()
    app = Flask(__name__)
    app.config.update(
        SECRET_KEY=secrets.token_hex(32),
        DATABASE=Path(database) if database else Path(__file__).with_name("Checkpoint3-dbase.sqlite3"),
        MAX_CONTENT_LENGTH=32768,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Strict",
        TRUSTED_HOSTS=["localhost", "127.0.0.1"],
    )
    app.extensions["tutor"] = tutor if tutor is not None else GeminiTutor()

    def db():
        """Return the per-request YouTutorDB connection."""
        if "database" not in g:
            g.database = YouTutorDB(app.config["DATABASE"])
        return g.database

    def student():
        """Return the currently selected active student ID or raise PermissionError."""
        student_id = session.get("student_id")
        if student_id is None:
            raise PermissionError("Choose a student to continue.")
        db()._student(student_id)
        return student_id

    def body():
        """Parse and validate that the request body is a JSON object."""
        data = request.get_json()
        if not isinstance(data, dict):
            raise ValueError("Send a JSON object for this action.")
        return data

    def integer(data, key, minimum=1, optional=False):
        """Extract and validate an integer field from a JSON payload."""
        value = data.get(key)
        if optional and value is None:
            return None
        if type(value) is not int or value < minimum:
            raise ValueError(f"Choose a valid {key.replace('_', ' ')}.")
        return value

    def answer(data, key):
        """Validate a non-empty text response up to 4,000 characters."""
        value = data.get(key)
        if not isinstance(value, str) or not value.strip() or len(value) > 4000:
            raise ValueError("Enter between 1 and 4,000 characters.")
        return value.strip()

    @app.before_request
    def check_request():
        """Enforce same-session CSRF token validation on mutating API requests."""
        if request.path.startswith("/api/") and request.method not in ("GET", "HEAD", "OPTIONS"):
            expected = session.get("csrf", "")
            supplied = request.headers.get("X-CSRF-Token", "")
            if not expected or not hmac.compare_digest(expected, supplied):
                return jsonify(error="Refresh the page before trying this action."), 403

    @app.teardown_appcontext
    def close_database(error):
        """Close the SQLite connection at the end of the Flask request."""
        connection = g.pop("database", None)
        if connection is not None:
            connection.close()

    @app.after_request
    def response_headers(response):
        """Attach cache-control, MIME-sniffing, and strict CSP headers."""
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self'; "
            "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'"
        )
        return response

    @app.errorhandler(SessionChangedError)
    def changed(error):
        """Return HTTP 409 when a conversation changed before saving."""
        return jsonify(error=str(error)), 409

    @app.errorhandler(ValueError)
    def invalid(error):
        """Return HTTP 400 for validation or domain rule errors."""
        return jsonify(error=str(error)), 400

    @app.errorhandler(PermissionError)
    def forbidden(error):
        """Return HTTP 403 when no student is selected."""
        return jsonify(error=str(error)), 403

    @app.errorhandler(GeminiError)
    def unavailable(error):
        """Return HTTP 503 when Gemini cannot fulfill a request."""
        return jsonify(error=str(error)), 503

    @app.errorhandler(sqlite3.Error)
    def database_error(error):
        """Log unexpected SQLite errors and return a generic HTTP 503."""
        app.logger.error("Database action failed: %s", error)
        return jsonify(error="The database action could not be completed. Please try again."), 503

    @app.errorhandler(sqlite3.IntegrityError)
    def constraint_error(error):
        """Return HTTP 400 when a SQLite integrity constraint is violated."""
        return jsonify(error=str(error)), 400

    @app.errorhandler(HTTPException)
    def http_error(error):
        """Return JSON error payloads for standard HTTP exceptions."""
        return jsonify(error=error.description), error.code

    @app.get("/")
    def index():
        """Serve the single-page YouTutor web interface."""
        return render_template("index.html")

    @app.get("/api/bootstrap")
    def bootstrap():
        """Return sample students, active session state, CSRF token, and Gemini status."""
        token = session.setdefault("csrf", secrets.token_urlsafe(24))
        users = db().students()
        current = next((row for row in users if row["student_id"] == session.get("student_id")), None)
        return jsonify(students=users, student=current, csrf=token,
                       gemini_configured=app.extensions["tutor"].configured,
                       model=app.extensions["tutor"].model)

    @app.post("/api/student")
    def select_student():
        """Select an active sample student for the current browser session."""
        student_id = integer(body(), "student_id")
        db()._student(student_id)
        session["student_id"] = student_id
        return jsonify(ok=True)

    @app.post("/api/exit")
    def exit_student():
        """Clear the active student from the browser session."""
        session.pop("student_id", None)
        return jsonify(ok=True)

    @app.get("/api/courses")
    def courses():
        """List all courses with the current student's enrollment status."""
        return jsonify(courses=db().courses(student()))

    @app.get("/api/courses/<int:course_id>/topics")
    def topics(course_id):
        """List topics, question counts, and viewed flags for a course."""
        return jsonify(topics=db().topics(student(), course_id))

    @app.post("/api/courses/<int:course_id>/topics")
    def add_topic(course_id):
        """Create a custom topic in an actively enrolled course."""
        title = body().get("title")
        topic = db().create_topic(student(), course_id, title)
        return jsonify(topic=topic), 201

    @app.get("/api/courses/<int:course_id>/leaderboard")
    def leaderboard(course_id):
        """Return ranked accuracy standings for an actively enrolled course."""
        return jsonify(leaderboard=db().leaderboard(student(), course_id))

    @app.post("/api/enrollment")
    def enrollment():
        """Enroll or withdraw the current student in a course."""
        data = body()
        db().set_enrollment(student(), integer(data, "course_id"), data.get("status"))
        return jsonify(ok=True)

    @app.get("/api/sessions")
    def sessions():
        """List owned and shared sessions, optionally filtered by course_id."""
        current = student()
        raw_course = request.args.get("course_id")
        course_id = None
        if raw_course not in (None, ""):
            try:
                course_id = int(raw_course)
            except ValueError:
                raise ValueError("Choose a valid course.") from None
            if course_id < 1:
                raise ValueError("Choose a valid course.")
        return jsonify(sessions=db().sessions(current, course_id=course_id),
                       shared=db().shared_sessions(current, course_id=course_id))

    @app.post("/api/sessions")
    def start_session():
        """Start a new private study session or fork a shared classmate session."""
        data = body()
        session_id = db().start_session(student(), integer(data, "topic_id"),
                                        integer(data, "parent_session_id", optional=True))
        return jsonify(session_id=session_id), 201

    @app.get("/api/sessions/<int:session_id>")
    def conversation(session_id):
        """Return session metadata, messages, and practice attempts."""
        return jsonify(db().conversation(student(), session_id))

    @app.post("/api/sessions/<int:session_id>/chat")
    def chat(session_id):
        """Generate a Gemini tutor reply and save the exchange atomically."""
        data = body()
        current = student()
        prompt = answer(data, "message")
        version = integer(data, "expected_message_no", minimum=0)
        history = db().tutor_context(current, session_id)
        db()._check_message_version(session_id, version)
        reply = app.extensions["tutor"].reply(history, prompt)
        db().save_exchange(current, session_id, prompt, reply, version)
        return jsonify(reply=reply), 201

    @app.get("/api/sessions/<int:session_id>/questions")
    def questions(session_id):
        """List practice questions and attempt status for an active session."""
        return jsonify(questions=db().questions(student(), session_id))

    @app.post("/api/sessions/<int:session_id>/questions/generate")
    def generate_question(session_id):
        """Generate and store a tailored practice question via Gemini."""
        data = request.get_json(silent=True)
        if data is None:
            data = {}
        elif not isinstance(data, dict):
            raise ValueError("Send a JSON object for this action.")
        focus = data.get("focus")
        if focus is not None:
            if not isinstance(focus, str) or len(focus.strip()) > 200:
                raise ValueError("Focus must be 200 characters or fewer.")
            focus = focus.strip() or None
        difficulty = integer(data, "difficulty", minimum=1, optional=True)
        if difficulty is not None and difficulty > 5:
            raise ValueError("Difficulty must be between 1 and 5.")
        question_type = data.get("question_type", "auto")
        if question_type not in ("auto", "conceptual", "numerical"):
            raise ValueError("Choose a valid question style.")
        current = student()
        history = db().tutor_context(current, session_id)
        existing = [q["prompt"] for q in db().questions(current, session_id)]
        generated = app.extensions["tutor"].generate_question(
            history, existing, focus=focus, difficulty=difficulty, question_type=question_type
        )
        created = db().create_question(current, session_id, generated)
        return jsonify(question=created), 201

    @app.post("/api/sessions/<int:session_id>/attempts")
    def practice(session_id):
        """Grade a practice submission with Gemini or answer-key fallback and save it."""
        data = body()
        current = student()
        question_id = integer(data, "question_id")
        response = answer(data, "response")
        version = integer(data, "expected_message_no", minimum=0)
        question = db().practice_question(current, session_id, question_id)
        db()._check_message_version(session_id, version)
        tutor = app.extensions["tutor"]
        assessment = None
        if tutor.configured:
            try:
                assessment = tutor.grade(question, response)
            except GeminiError as error:
                app.logger.warning("Gemini grading failed, falling back to answer key: %s", error)
        result = db().submit_answer(current, session_id, question_id, response,
                                    assessment=assessment, expected_message_no=version)
        result["graded_by"] = "gemini" if assessment is not None else "answer_key"
        return jsonify(result), 201

    @app.post("/api/sessions/<int:session_id>/hint")
    def hint(session_id):
        """Return a non-spoiler hint via Gemini or masked explanation fallback."""
        data = body()
        current = student()
        question_id = integer(data, "question_id")
        question = db().practice_question(current, session_id, question_id)
        tutor = app.extensions["tutor"]
        hint_text = None
        source = "fallback"
        if tutor.configured:
            try:
                hint_text = tutor.hint(question)
                source = "gemini"
            except GeminiError as error:
                app.logger.warning("Gemini hint failed, falling back to local clue: %s", error)
        if not hint_text:
            hint_text = f"Hint: {YouTutorDB.mask_answer(question['explanation'], question['answer_key'])}"
        return jsonify(hint=hint_text, source=source)

    @app.post("/api/sessions/<int:session_id>/complete")
    def complete(session_id):
        """Mark an owned active session as completed."""
        db().complete_session(student(), session_id)
        return jsonify(ok=True)

    @app.post("/api/sessions/<int:session_id>/sharing")
    def sharing(session_id):
        """Toggle shared/private visibility for a completed session."""
        shared = body().get("shared")
        db().set_sharing(student(), session_id, shared)
        return jsonify(ok=True)

    @app.delete("/api/sessions/<int:session_id>")
    def delete_session(session_id):
        """Delete an owned private session that has no forks."""
        db().delete_session(student(), session_id)
        return jsonify(ok=True)

    @app.get("/api/progress")
    def progress():
        """Summarize completed practice progress across enrolled courses."""
        return jsonify(progress=db().progress(student()))

    return app


def main():
    """Launch the app on the local computer using the populated submission database."""
    parser = argparse.ArgumentParser(description="YouTutor web app with Gemini and SQLite.")
    parser.add_argument("--database", type=Path, help="populated YouTutor SQLite file")
    parser.add_argument("--port", type=int, default=5000, help="local web server port")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("port must be between 1 and 65535")
    app = create_app(args.database)
    try:
        check = YouTutorDB(app.config["DATABASE"])
        check.close()
    except (ValueError, sqlite3.Error, OSError) as error:
        parser.error(str(error))
    app.run(host="127.0.0.1", port=args.port, debug=False)


if __name__ == "__main__":
    main()
