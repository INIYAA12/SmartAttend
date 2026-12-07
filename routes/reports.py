import csv
import io
import datetime
from flask import Blueprint, render_template, request, Response
from database.db import query_all, query_one
from routes.auth import login_required
from services import access
from services.validators import csv_safe
from analytics import charts

reports_bp = Blueprint("reports", __name__)


def _valid_date(value):
    try:
        datetime.date.fromisoformat(value)
        return value
    except ValueError:
        return ""


def _parse_report_filters():
    section = request.args.get("section", "").strip()
    subject_id_raw = request.args.get("subject_id", "").strip()
    start_date = _valid_date(request.args.get("start_date", "").strip())
    end_date = _valid_date(request.args.get("end_date", "").strip())

    subject_id = None
    if subject_id_raw:
        try:
            subject_id = int(subject_id_raw)
        except ValueError:
            pass
    if subject_id:
        access.require_subject_access(subject_id)   # teachers can't filter by someone else's course

    # Date range validation
    if start_date and end_date and start_date > end_date:
        start_date, end_date = end_date, start_date

    return {
        "section": section,
        "subject_id": subject_id,
        "start_date": start_date,
        "end_date": end_date,
        "scope_user_id": access.scope_id(),
    }


def _get_filtered_at_risk(filters):
    clause, cparams = access.student_clause(filters["scope_user_id"], "st")
    query = f"""
        SELECT p.student_id, st.name, st.section, p.predicted_score, p.risk_level, p.created_at
        FROM latest_predictions p JOIN students st ON p.student_id = st.student_id
        WHERE p.risk_level IN ('High', 'Medium') AND {clause}
    """
    params = list(cparams)
    if filters["section"]:
        query += " AND st.section = ?"
        params.append(filters["section"])
    query += " ORDER BY p.predicted_score ASC"
    return query_all(query, tuple(params))


def _get_filtered_student_attendance(filters):
    sc = filters["scope_user_id"]
    s_clause, s_params = access.student_clause(sc, "st")
    a_clause, a_params = access.student_clause(sc, "st", "a.subject_id")
    on, on_params = [a_clause], list(a_params)
    if filters["subject_id"]:
        on.append("a.subject_id = ?"); on_params.append(filters["subject_id"])
    if filters["start_date"]:
        on.append("a.date >= ?"); on_params.append(filters["start_date"])
    if filters["end_date"]:
        on.append("a.date <= ?"); on_params.append(filters["end_date"])

    query = ("SELECT st.student_id, st.name, st.section, COUNT(a.id) AS sessions_attended FROM students st "
             f"LEFT JOIN attendance a ON a.student_id = st.student_id AND {' AND '.join(on)} WHERE {s_clause}")
    params = on_params + list(s_params)
    if filters["section"]:
        query += " AND st.section = ?"
        params.append(filters["section"])
    query += " GROUP BY st.student_id, st.name, st.section ORDER BY st.name"
    return query_all(query, tuple(params))


def _get_filtered_subject_attendance(filters):
    sc = filters["scope_user_id"]
    a_clause, a_params = access.student_clause(sc, "st", "a.subject_id")
    inner = (f"SELECT a.id, a.subject_id FROM attendance a JOIN students st ON a.student_id = st.student_id WHERE {a_clause}")
    params = list(a_params)
    if filters["start_date"]:
        inner += " AND a.date >= ?"; params.append(filters["start_date"])
    if filters["end_date"]:
        inner += " AND a.date <= ?"; params.append(filters["end_date"])
    if filters["section"]:
        inner += " AND st.section = ?"; params.append(filters["section"])

    sub_clause, sub_params = access.subject_clause(sc, "sub.id")
    query = (f"SELECT sub.id, sub.subject_code, sub.subject_name, COUNT(x.id) AS total_marked FROM subjects sub "
             f"LEFT JOIN ({inner}) x ON x.subject_id = sub.id WHERE {sub_clause}")
    params += sub_params
    if filters["subject_id"]:
        query += " AND sub.id = ?"
        params.append(filters["subject_id"])
    query += " GROUP BY sub.id, sub.subject_code, sub.subject_name ORDER BY sub.subject_name"
    return query_all(query, tuple(params))


@reports_bp.route("/reports")
@login_required
def reports_page():
    filters = _parse_report_filters()
    sc = filters["scope_user_id"]
    at_risk = _get_filtered_at_risk(filters)
    attendance_by_student = _get_filtered_student_attendance(filters)
    attendance_by_subject = _get_filtered_subject_attendance(filters)

    sections = access.scoped_sections(sc)
    subjects = access.scoped_subjects(sc)

    return render_template(
        "reports.html", at_risk=at_risk, attendance_by_student=attendance_by_student,
        attendance_by_subject=attendance_by_subject, sections=sections, subjects=subjects,
        filters=filters, scoped=sc is not None,
    )


@reports_bp.route("/reports/at_risk.csv")
@login_required
def export_at_risk_csv():
    filters = _parse_report_filters()
    rows = _get_filtered_at_risk(filters)

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["Student ID", "Name", "Section", "Predicted Score", "Risk Level", "Predicted On"])
    for r in rows:
        writer.writerow([r["student_id"], csv_safe(r["name"]), r["section"] or "", r["predicted_score"], r["risk_level"], r["created_at"]])
    return Response(
        buf.getvalue(), mimetype="text/csv",
        headers={"Content-Disposition": "attachment; filename=at_risk_students.csv"},
    )


@reports_bp.route("/reports/chart/<chart_name>.png")
@login_required
def chart_png(chart_name):
    filters = _parse_report_filters()
    try:
        png = charts.png_bytes_for(chart_name, filters)
    except ValueError:
        return "Unknown chart", 404
    return Response(png, mimetype="image/png", headers={"Cache-Control": "no-store"})


@reports_bp.route("/reports/pdf")
@login_required
def download_pdf():
    filters = _parse_report_filters()
    pdf_bytes = charts.generate_pdf_report(filters)
    return Response(
        pdf_bytes, mimetype="application/pdf",
        headers={"Content-Disposition": "attachment; filename=attendance_performance_report.pdf"},
    )

