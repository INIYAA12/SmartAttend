"""
Syllabus Management: add/list/delete subjects ONCE, globally (one at a time or
by CSV). Every other place a subject is needed reads from this same list.
Teachers only see the subjects they are assigned to.
"""

import csv
import io

from flask import Blueprint, render_template, request, redirect, url_for, flash, Response

from database.db import query_all, query_one, execute
from routes.auth import login_required, roles_required
from services import audit, access, validators as v

syllabus_bp = Blueprint("syllabus", __name__)


@syllabus_bp.route("/syllabus")
@login_required
def syllabus_list():
    subjects = access.scoped_subjects(access.scope_id())
    return render_template("syllabus.html", subjects=subjects, scoped=not access.is_privileged())


@syllabus_bp.route("/syllabus/add", methods=["POST"])
@roles_required("admin", "hod")
def add_subject():
    code, e1 = v.clean_subject_code(request.form.get("subject_code"))
    name, e2 = v.clean_subject_name(request.form.get("subject_name"))
    if e1 or e2:
        for e in (e1, e2):
            if e:
                flash(e, "danger")
        return redirect(url_for("syllabus.syllabus_list"))

    if query_one("SELECT id FROM subjects WHERE subject_code = ?", (code,)):
        flash(f"A subject with code '{code}' already exists.", "danger")
        return redirect(url_for("syllabus.syllabus_list"))
    if query_one("SELECT id FROM subjects WHERE subject_name = ?", (name,)):
        flash(f"A subject named '{name}' already exists.", "danger")
        return redirect(url_for("syllabus.syllabus_list"))

    execute("INSERT INTO subjects (subject_code, subject_name) VALUES (?, ?)", (code, name))
    audit.log_event("subject.add", "subject", code, details={"name": name})
    flash(f"Subject '{name}' added — it's now available everywhere a subject is needed.", "success")
    return redirect(url_for("syllabus.syllabus_list"))


@syllabus_bp.route("/syllabus/import", methods=["POST"])
@roles_required("admin", "hod")
def import_subjects():
    rows, err = v.read_csv_upload(request.files.get("csv_file"), ["subject_code", "subject_name"],
                                  {"code": "subject_code", "course_code": "subject_code",
                                   "name": "subject_name", "course_name": "subject_name", "subject": "subject_name"})
    if err:
        flash(err, "danger")
        return redirect(url_for("syllabus.syllabus_list"))

    existing_codes = {r["subject_code"].upper() for r in query_all("SELECT subject_code FROM subjects")}
    existing_names = {r["subject_name"].lower() for r in query_all("SELECT subject_name FROM subjects")}
    created, errors, skipped = [], [], 0
    for row in rows:
        code, e1 = v.clean_subject_code(row.get("subject_code"))
        name, e2 = v.clean_subject_name(row.get("subject_name"))
        problems = [e for e in (e1, e2) if e]
        ref = f"{row.get('subject_code', '')} / {row.get('subject_name', '')}"
        if problems:
            errors.append({"line": row["_line"], "ref": ref, "problem": "; ".join(problems)})
        elif code in existing_codes:
            skipped += 1       # same code already registered (or repeated in this file)
        elif name.lower() in existing_names:
            errors.append({"line": row["_line"], "ref": ref, "problem": f"Another subject is already named '{name}'."})
        else:
            execute("INSERT INTO subjects (subject_code, subject_name) VALUES (?, ?)", (code, name))
            existing_codes.add(code)
            existing_names.add(name.lower())
            created.append([code, name])
    audit.log_event("subject.import", "subject", None, details={"created": len(created), "rejected": len(errors)})
    return render_template("import_result.html", title="Syllabus import", back=url_for("syllabus.syllabus_list"),
                           created_count=len(created), skipped_count=skipped, errors=errors,
                           created_cols=["Code", "Subject"], created_rows=created)


@syllabus_bp.route("/syllabus/template.csv")
@login_required
def subject_template():
    buf = io.StringIO()
    csv.writer(buf).writerows([["subject_code", "subject_name"], ["CS309", "Deep Learning"], ["CS310", "Data Mining"]])
    return Response(buf.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": "attachment; filename=syllabus_template.csv"})


@syllabus_bp.route("/syllabus/<int:subject_id>/delete", methods=["POST"])
@roles_required("admin")
def delete_subject(subject_id):
    in_use_marks = query_one("SELECT COUNT(*) AS c FROM marks WHERE subject_id = ?", (subject_id,))["c"]
    in_use_attendance = query_one("SELECT COUNT(*) AS c FROM attendance WHERE subject_id = ?", (subject_id,))["c"]

    if in_use_marks or in_use_attendance:
        flash(
            f"Can't delete this subject — it has {in_use_marks} mark record(s) and "
            f"{in_use_attendance} attendance record(s) already tied to it. Remove those first "
            "if you really need to delete it.",
            "danger",
        )
        return redirect(url_for("syllabus.syllabus_list"))

    execute("DELETE FROM subjects WHERE id = ?", (subject_id,))
    audit.log_event("subject.delete", "subject", subject_id)
    flash("Subject deleted.", "info")
    return redirect(url_for("syllabus.syllabus_list"))
