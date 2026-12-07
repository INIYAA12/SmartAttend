"""Face registration + live attendance using the BROWSER's camera.

Flow: the page opens the webcam with getUserMedia, sends a JPEG frame to
POST /face/frame, and the server answers with progress + a box to draw. Nothing
here touches a server-side webcam, so it works on a hosted site (HTTPS needed
off-localhost -- browsers only allow camera access on secure pages).
"""

from flask import Blueprint, render_template, redirect, url_for, flash, jsonify, request, session

from database.db import query_one
from routes.auth import login_required
from face_reco import registration, recognizer, browser_sessions
from face_reco.attendance_camera import AttendanceProcessor
from face_reco.recognizer import NoTrainingDataError
from services import audit, access

face_bp = Blueprint("face", __name__)

MAX_FRAME_BYTES = 2 * 1024 * 1024


def _uid():
    return session["user_id"]


@face_bp.route("/face/register")
@login_required
def register_page():
    students = access.scoped_students(access.scope_id())
    return render_template("face_registration.html", students=students)


@face_bp.route("/face/register/start", methods=["POST"])
@login_required
def register_start():
    student_id = request.form.get("student_id", "").strip()
    if not query_one("SELECT 1 FROM students WHERE student_id = ?", (student_id,)):
        return jsonify({"ok": False, "error": "Student not found."}), 404
    access.require_student_access(student_id)   # teachers: only their own students
    browser_sessions.start(_uid(), "registration", registration.RegistrationProcessor(student_id))
    audit.log_event("face.register_start", "student", student_id)
    return jsonify({"ok": True})


@face_bp.route("/face/frame", methods=["POST"])
@login_required
def frame():
    """One camera frame (raw JPEG body) -> progress/status + overlay box."""
    if request.content_length and request.content_length > MAX_FRAME_BYTES:
        return jsonify({"ok": False, "error": "Frame too large."}), 413
    data = request.get_data(cache=False)
    if not data or len(data) > MAX_FRAME_BYTES:
        return jsonify({"ok": False, "error": "Empty or oversized frame."}), 400
    try:
        status, overlay, message = browser_sessions.process_jpeg(_uid(), data)
    except LookupError as e:
        return jsonify({"ok": False, "error": str(e), "no_session": True}), 409
    except ValueError as e:
        return jsonify({"ok": False, "error": str(e)}), 400
    except NoTrainingDataError as e:
        return jsonify({"ok": False, "error": str(e)}), 409
    return jsonify({"ok": True, "status": status, "overlay": overlay, "message": message,
                    "kind": browser_sessions.kind_of(_uid())})


@face_bp.route("/face/stop", methods=["POST"])
@login_required
def stop():
    browser_sessions.stop(_uid())
    return jsonify({"ok": True})


@face_bp.route("/face/registration_status")
@login_required
def registration_status():
    proc = browser_sessions.get(_uid(), "registration")
    if proc is None:
        import config
        return jsonify({"student_id": None, "count": 0, "target": config.FACE_SAMPLES_PER_STUDENT,
                        "done": False, "error": None, "last_det_score": None})
    return jsonify(proc.status())


@face_bp.route("/face/train", methods=["POST"])
@login_required
def train_recognizer_route():
    try:
        result = recognizer.train_recognizer()
        audit.log_event("face.gallery_build", details=result)
        flash(f"Face gallery rebuilt: {result['total_samples']} samples across "
              f"{result['students_trained']} students ({result['backend']} index).", "success")
    except NoTrainingDataError as e:
        flash(str(e), "danger")
    return redirect(url_for("face.register_page"))


@face_bp.route("/face/live_attendance")
@face_bp.route("/face/attendance")
@login_required
def live_attendance_page():
    subjects = access.scoped_subjects(access.scope_id())
    return render_template("live_attendance.html", subjects=subjects)


@face_bp.route("/face/attendance/start", methods=["POST"])
@login_required
def attendance_start():
    subject_id = request.form.get("subject_id", type=int)
    if not subject_id or not query_one("SELECT 1 FROM subjects WHERE id = ?", (subject_id,)):
        return jsonify({"ok": False, "error": "Choose a valid subject."}), 400
    access.require_subject_access(subject_id)   # teachers: only their own courses
    try:
        recognizer.load_gallery()
    except NoTrainingDataError as e:
        return jsonify({"ok": False, "error": str(e)}), 409
    browser_sessions.start(_uid(), "attendance", AttendanceProcessor(subject_id, access.scope_id()))
    audit.log_event("attendance.session_start", "subject", subject_id)
    return jsonify({"ok": True})


@face_bp.route("/face/attendance_status")
@login_required
def attendance_status():
    proc = browser_sessions.get(_uid(), "attendance")
    if proc is None:
        return jsonify({"subject_id": None, "marked_count": 0, "marked_students": [], "last_recognized": None, "error": None})
    return jsonify(proc.status())
