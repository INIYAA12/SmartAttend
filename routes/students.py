import csv
import io

from flask import Blueprint, render_template, request, redirect, url_for, flash, Response

from database.db import query_all, query_one
from routes.auth import login_required, roles_required
from services import audit, access, validators as v, student_service as ss

students_bp = Blueprint("students", __name__)

_STUDENT_ALIASES = {"full_name": "name", "student_name": "name", "dept": "department", "sem": "semester",
                    "sec": "section", "cgpa": "previous_gpa", "gpa": "previous_gpa", "previous_cgpa": "previous_gpa",
                    "email_id": "email", "mail": "email", "yr": "year"}
_TEMPLATE_ROWS = [["name", "department", "year", "section", "semester", "email", "cgpa"],
                  ["Aditi Rao", "AI & ML", "3", "A", "5", "aditi.rao@college.edu", "8.4"],
                  ["Rahul Menon", "AI & ML", "3", "A", "5", "rahul.menon@college.edu", ""]]


def _csv_response(rows, filename):
    buf = io.StringIO()
    csv.writer(buf).writerows(rows)
    return Response(buf.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": f"attachment; filename={filename}"})


@students_bp.route("/students")
@login_required
def list_students():
    search = request.args.get("q", "").strip()
    rows = access.scoped_students(access.scope_id(), search=search or None)
    return render_template("students.html", students=rows, search=search, scoped=not access.is_privileged())


def _form_data():
    return {k: request.form.get(k, "").strip() for k in
            ("name", "department", "year", "section", "semester", "email", "previous_gpa")}


@students_bp.route("/students/add", methods=["GET", "POST"])
@roles_required("admin", "hod")
def add_student():
    depts = ss.known_departments()
    if request.method == "POST":
        raw = _form_data()
        clean, errors = ss.validate_student_fields(raw, depts)
        if errors:
            for e in errors:
                flash(e, "danger")
            return render_template("student_form.html", student=raw, mode="add", departments=depts)
        created = ss.create_students([clean])[0]
        audit.log_event("student.create", "student", created["student_id"])
        flash(f"Student {clean['name']} added — ID {created['student_id']}, roll number {created['roll_number']}.", "success")
        return redirect(url_for("students.list_students"))
    return render_template("student_form.html", student={}, mode="add", departments=depts)


@students_bp.route("/students/import", methods=["POST"])
@roles_required("admin", "hod")
def import_students():
    rows, err = v.read_csv_upload(request.files.get("csv_file"),
                                  ["name", "department", "year", "section", "semester", "email"], _STUDENT_ALIASES)
    if err:
        flash(err, "danger")
        return redirect(url_for("students.list_students"))

    depts = ss.known_departments()
    valid, errors, seen_emails = [], [], set()
    for row in rows:
        clean, errs = ss.validate_student_fields(row, depts)
        if clean["email"] in seen_emails:
            errs.append(f"Email {clean['email']} appears more than once in this file.")
        if clean["department"] and clean["department"] not in depts:
            depts.append(clean["department"])  # new dept spelled once, reused by later rows
        if errs:
            errors.append({"line": row["_line"], "ref": row.get("name") or row.get("email") or "", "problem": "; ".join(errs)})
        else:
            seen_emails.add(clean["email"])
            valid.append(clean)

    created = ss.create_students(valid) if valid else []
    audit.log_event("student.import", "student", None, details={"created": len(created), "rejected": len(errors)})
    return render_template(
        "import_result.html", title="Student import", back=url_for("students.list_students"),
        created_count=len(created), errors=errors,
        created_cols=["Student ID", "Roll No.", "Name"],
        created_rows=[[c["student_id"], c["roll_number"], c["name"]] for c in created],
        note="Student IDs and roll numbers were generated automatically (alphabetical within each class).")


@students_bp.route("/students/template.csv")
@login_required
def student_template():
    return _csv_response(_TEMPLATE_ROWS, "students_template.csv")


@students_bp.route("/students/<student_id>/edit", methods=["GET", "POST"])
@roles_required("admin", "hod")
def edit_student(student_id):
    student = query_one("SELECT * FROM students WHERE student_id = ?", (student_id,))
    if not student:
        flash("Student not found.", "danger")
        return redirect(url_for("students.list_students"))
    depts = ss.known_departments()

    if request.method == "POST":
        raw = _form_data()
        clean, errors = ss.validate_student_fields(raw, depts, exclude_student_id=student_id)
        if errors:
            for e in errors:
                flash(e, "danger")
            raw.update({"student_id": student_id, "roll_number": student["roll_number"]})
            return render_template("student_form.html", student=raw, mode="edit", departments=depts)
        ss.update_student(student_id, clean)
        audit.log_event("student.update", "student", student_id)
        try:
            from services.prediction_service import refresh_student_prediction
            refresh_student_prediction(student_id)
        except Exception:
            pass
        flash("Student updated.", "success")
        return redirect(url_for("students.list_students"))

    return render_template("student_form.html", student=student, mode="edit", departments=depts)


@students_bp.route("/students/<student_id>/delete", methods=["POST"])
@roles_required("admin")
def delete_student(student_id):
    try:
        from face_reco.recognizer import remove_student_face_data
        remove_student_face_data(student_id)
    except Exception:
        pass
    ss.delete_student(student_id)
    audit.log_event("student.delete", "student", student_id)
    flash("Student deleted.", "info")
    return redirect(url_for("students.list_students"))


@students_bp.route("/students/<student_id>")
@login_required
def student_detail(student_id):
    student = query_one("SELECT * FROM students WHERE student_id = ?", (student_id,))
    if not student:
        flash("Student not found.", "danger")
        return redirect(url_for("students.list_students"))
    access.require_student_access(student_id)   # teachers: only their own classes
    sc = access.scope_id()

    # Teachers only see attendance / marks for the subjects they teach this class.
    att_clause, att_params = access.student_clause(sc, "st", "a.subject_id")
    attendance_rows = query_all(
        f"""SELECT a.date, a.time, a.status, s.subject_name
            FROM attendance a JOIN subjects s ON a.subject_id = s.id
            JOIN students st ON st.student_id = a.student_id
            WHERE a.student_id = ? AND {att_clause} ORDER BY a.date DESC, a.time DESC LIMIT 20""",
        tuple([student_id] + att_params))
    total_sessions = query_one(
        f"""SELECT COUNT(*) AS c FROM attendance a JOIN students st ON st.student_id = a.student_id
            WHERE a.student_id = ? AND {att_clause}""", tuple([student_id] + att_params))["c"]

    m_clause, m_params = access.student_clause(sc, "st", "m.subject_id")
    marks_rows = query_all(
        f"""SELECT m.*, s.subject_name FROM marks m
            JOIN subjects s ON m.subject_id = s.id JOIN students st ON st.student_id = m.student_id
            WHERE m.student_id = ? AND {m_clause} ORDER BY m.updated_at DESC""",
        tuple([student_id] + m_params))

    prediction = query_one("SELECT * FROM predictions WHERE student_id = ? ORDER BY id DESC LIMIT 1", (student_id,))

    features, missing = None, None
    if access.is_privileged():   # the feature panel blends ALL subjects, so teachers don't get it
        from academic.marks import compute_features_for_student, MissingFeaturesError
        try:
            features = compute_features_for_student(student_id)
        except MissingFeaturesError as e:
            missing = e.missing_fields

    return render_template(
        "student_detail.html", student=student, attendance_rows=attendance_rows,
        total_sessions=total_sessions, marks_rows=marks_rows, prediction=prediction,
        features=features, missing=missing, scoped=not access.is_privileged())
