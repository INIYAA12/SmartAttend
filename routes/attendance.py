import csv, datetime, io
from flask import Blueprint, render_template, request, Response
from database.db import query_all
from routes.auth import login_required
from services import access
from services.validators import csv_safe

attendance_bp = Blueprint("attendance", __name__)


def _filtered_rows():
    date = request.args.get("date", "").strip()
    try:
        datetime.date.fromisoformat(date) if date else None
    except ValueError:
        date = ""   # ignore a malformed date instead of erroring
    student_id = request.args.get("student_id", "").strip()
    subject_id = request.args.get("subject_id", "").strip()
    section = request.args.get("section", "").strip()

    # Teachers: only attendance for their subject AND their class for that subject.
    scope_sql, scope_params = access.student_clause(access.scope_id(), "st", "a.subject_id")
    query = f"""
        SELECT a.id, a.student_id, st.name AS student_name, sub.subject_name,
               a.date, a.time, a.status, st.section
        FROM attendance a
        JOIN students st ON a.student_id = st.student_id
        JOIN subjects sub ON a.subject_id = sub.id
        WHERE {scope_sql}
    """
    params = list(scope_params)
    if date:
        query += " AND a.date = ?"; params.append(date)
    if student_id:
        query += " AND a.student_id = ?"; params.append(student_id)
    if subject_id:
        query += " AND a.subject_id = ?"; params.append(subject_id)
    if section:
        query += " AND st.section = ?"; params.append(section)
    query += " ORDER BY a.date DESC, a.time DESC"
    return query_all(query, tuple(params))


@attendance_bp.route("/attendance")
@login_required
def records():
    sc = access.scope_id()
    try:
        rows = _filtered_rows()
    except Exception:  # e.g. a malformed ?date= value
        rows = []
    students = [{"student_id": s["student_id"], "name": s["name"]} for s in access.scoped_students(sc)]
    subjects = access.scoped_subjects(sc)
    return render_template("attendance.html", rows=rows, students=students, subjects=subjects, filters=request.args,
                           scoped=not access.is_privileged())


@attendance_bp.route("/attendance/export.csv")
@login_required
def export_csv():
    rows = _filtered_rows()
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["Student ID", "Student Name", "Subject", "Date", "Time", "Status"])
    for r in rows:
        writer.writerow([r["student_id"], csv_safe(r["student_name"]), csv_safe(r["subject_name"]), r["date"], r["time"], r["status"]])
    return Response(buf.getvalue(), mimetype="text/csv",
                     headers={"Content-Disposition": "attachment; filename=attendance_export.csv"})
