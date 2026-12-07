"""
Marks entry: pick a Subject (from Syllabus Management) + type any Exam
Name + set one Total Mark for the whole sheet, then a spreadsheet-style
grid to enter each student's obtained mark (percentage auto-calculated).

Teachers only get the subjects assigned to them, and only the students of the
classes they teach that subject to -- enforced on every request, not just in
the dropdowns.
"""

from flask import Blueprint, render_template, request, redirect, url_for, flash, Response

from database.db import query_all
from routes.auth import login_required
from services import audit, access, validators as v
from academic.marks import upsert_mark, get_marks_for_sheet, export_sheet_csv

academic_bp = Blueprint("academic", __name__)

MAX_TOTAL_MARKS = 1000


def _parse_total(raw):
    total, err = v.clean_mark(raw, MAX_TOTAL_MARKS, "Total Mark")
    if not err and total <= 0:
        err = "Total Mark must be greater than 0."
    return total, err


@academic_bp.route("/academic")
@login_required
def academic_list():
    sc = access.scope_id()
    subjects = access.scoped_subjects(sc)

    subject_id = request.args.get("subject_id", type=int)
    if subject_id:
        access.require_subject_access(subject_id)
    exam_name = request.args.get("exam_name", "").strip()
    section = request.args.get("section", "").strip()
    total_marks = request.args.get("total_marks", "").strip()
    sections = access.scoped_sections(sc, subject_id)

    sheet_students = []
    existing_total = None

    if subject_id and exam_name:
        students, marks_by_student = get_marks_for_sheet(subject_id, section or None, sc)
        for s in students:
            existing = marks_by_student.get(s["student_id"])
            existing_row = None
            if existing:
                for m in existing:
                    if m["exam_name"].lower() == exam_name.lower():
                        existing_row = m
                        break
            sheet_students.append({
                "student_id": s["student_id"],
                "name": s["name"],
                "roll_number": s["roll_number"],
                "obtained_marks": existing_row["obtained_marks"] if existing_row else "",
                "percentage": existing_row["percentage"] if existing_row else None,
            })
            if existing_row and existing_total is None:
                existing_total = existing_row["total_marks"]

    recent_exams = []
    if subject_id:
        recent_exams = [
            r["exam_name"] for r in query_all(
                "SELECT DISTINCT exam_name FROM marks WHERE subject_id = ? ORDER BY exam_name",
                (subject_id,),
            )
        ]

    return render_template(
        "academic.html", subjects=subjects, sections=sections,
        selected_subject_id=subject_id, selected_exam_name=exam_name,
        selected_section=section, selected_total_marks=total_marks or existing_total,
        sheet_students=sheet_students, recent_exams=recent_exams, scoped=not access.is_privileged(),
    )


def _save_marks(subject_id, exam_name, total_marks, pairs):
    """pairs: iterable of (student_id, obtained_raw). Returns (saved, errors)."""
    sc = access.scope_id()
    allowed = {s["student_id"] for s in access.scoped_students(sc, subject_id=subject_id)}
    saved, errors, seen = 0, [], set()
    for student_id, obtained_raw in pairs:
        student_id = (student_id or "").strip()
        obtained_raw = (obtained_raw or "").strip()
        if not obtained_raw:
            continue  # blank cell -- skip, don't overwrite with a zero
        if student_id not in allowed:
            errors.append(f"{student_id or '(blank id)'}: not one of your students for this course")
            continue
        if student_id in seen:
            errors.append(f"{student_id}: listed more than once")
            continue
        obtained, err = v.clean_mark(obtained_raw, total_marks, "Obtained mark")
        if err:
            errors.append(f"{student_id}: {err}")
            continue
        seen.add(student_id)
        upsert_mark(student_id, subject_id, exam_name, total_marks, obtained)
        saved += 1
    return saved, errors


@academic_bp.route("/academic/save_sheet", methods=["POST"])
@login_required
def save_sheet():
    subject_id = request.form.get("subject_id", type=int)
    section = request.form.get("section", "").strip()
    total_marks_raw = request.form.get("total_marks", "").strip()
    exam_name, err = v.clean_exam_name(request.form.get("exam_name"))

    if not subject_id or err or not total_marks_raw:
        flash(err or "Subject, Exam Name, and Total Mark are all required.", "danger")
        return redirect(url_for("academic.academic_list"))
    access.require_subject_access(subject_id)

    total_marks, err = _parse_total(total_marks_raw)
    if err:
        flash(err, "danger")
        return redirect(url_for("academic.academic_list"))

    saved_count, errors = _save_marks(subject_id, exam_name, total_marks,
                                      zip(request.form.getlist("student_id"), request.form.getlist("obtained_marks")))
    audit.log_event("marks.save", "marks", f"{subject_id}:{exam_name}", details={"saved": saved_count, "skipped": len(errors)})
    if errors:
        flash(f"Saved {saved_count} — but skipped some rows: {'; '.join(errors[:5])}"
              + (f" (+{len(errors)-5} more)" if len(errors) > 5 else ""), "warning")
    else:
        flash(f"Saved {saved_count} mark(s) for '{exam_name}'.", "success")

    return redirect(url_for("academic.academic_list", subject_id=subject_id, exam_name=exam_name,
                            section=section, total_marks=total_marks_raw))


@academic_bp.route("/academic/export.csv")
@login_required
def export_csv():
    subject_id = request.args.get("subject_id", type=int)
    exam_name = request.args.get("exam_name", "").strip()
    if not subject_id or not exam_name:
        flash("Select a subject and exam first.", "danger")
        return redirect(url_for("academic.academic_list"))
    access.require_subject_access(subject_id)

    csv_text = export_sheet_csv(subject_id, exam_name, access.scope_id())
    safe_name = "".join(c if c.isalnum() else "_" for c in exam_name)
    return Response(csv_text, mimetype="text/csv",
                    headers={"Content-Disposition": f"attachment; filename=marks_{safe_name}.csv"})


@academic_bp.route("/academic/import.csv", methods=["POST"])
@login_required
def import_csv():
    subject_id = request.form.get("subject_id", type=int)
    total_marks_raw = request.form.get("total_marks", "").strip()
    exam_name, err = v.clean_exam_name(request.form.get("exam_name"))

    if not subject_id or err or not total_marks_raw:
        flash(err or "Select Subject, Exam Name, and Total Mark before importing a CSV.", "danger")
        return redirect(url_for("academic.academic_list"))
    access.require_subject_access(subject_id)

    total_marks, err = _parse_total(total_marks_raw)
    if err:
        flash(err, "danger")
        return redirect(url_for("academic.academic_list"))

    rows, err = v.read_csv_upload(request.files.get("csv_file"), ["student_id", "obtained_marks"],
                                  {"obtained": "obtained_marks", "marks": "obtained_marks", "mark": "obtained_marks"})
    if err:
        flash(err, "danger")
        return redirect(url_for("academic.academic_list", subject_id=subject_id, exam_name=exam_name, total_marks=total_marks_raw))

    saved, errors = _save_marks(subject_id, exam_name, total_marks, [(r.get("student_id"), r.get("obtained_marks")) for r in rows])
    audit.log_event("marks.import", "marks", f"{subject_id}:{exam_name}", details={"saved": saved, "skipped": len(errors)})
    if errors:
        flash(f"Imported {saved} rows — {len(errors)} skipped: {'; '.join(errors[:5])}", "warning")
    else:
        flash(f"Imported {saved} marks for '{exam_name}'.", "success")

    return redirect(url_for("academic.academic_list", subject_id=subject_id, exam_name=exam_name, total_marks=total_marks_raw))
