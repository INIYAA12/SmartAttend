"""Teacher ↔ course mapping, managed by the HOD (or admin).

Uploading a CSV of "teacher X teaches subject Y to class Z" creates a login
for every new teacher and records what they may see. Teachers then only ever
see the courses (and the students of the classes) listed here.
"""

import csv
import io
import re

from flask import Blueprint, render_template, request, redirect, url_for, flash, Response

from database.db import query_all, query_one, transaction, execute
from routes.auth import roles_required
from services import audit, auth_service, validators as v, student_service as ss

hod_bp = Blueprint("hod", __name__)

_ALIASES = {"name": "teacher_name", "faculty_name": "teacher_name", "teacher": "teacher_name",
            "email": "teacher_email", "mail": "teacher_email", "faculty_email": "teacher_email",
            "course_code": "subject_code", "code": "subject_code", "subject": "subject_code", "course": "subject_code",
            "dept": "department", "sec": "section", "yr": "year"}
_TEMPLATE = [["teacher_name", "teacher_email", "subject_code", "department", "year", "section"],
             ["Anita Raman", "anita.raman@college.edu", "CS301", "AI & ML", "3", "A"],
             ["Anita Raman", "anita.raman@college.edu", "CS301", "AI & ML", "3", "B"],
             ["Suresh Kumar", "suresh.kumar@college.edu", "CS302", "AI & ML", "3", "A"]]


def _make_username(conn, email):
    base = re.sub(r"[^a-z0-9._\-]", "", email.split("@")[0].lower())
    if not base or not base[0].isalpha():
        base = "t" + base
    base = (base + "tch")[:28] if len(base) < 3 else base[:28]
    name, n = base, 1
    while conn.execute("SELECT 1 FROM users WHERE username = ?", (name,)).fetchone():
        n += 1
        name = f"{base}{n}"
    return name


@hod_bp.route("/hod/teachers")
@roles_required("admin", "hod")
def teachers():
    rows = query_all(
        """SELECT u.id, u.username, u.full_name, u.email, u.must_change_password,
                  ta.id AS assignment_id, s.subject_code, s.subject_name, ta.department, ta.year, ta.section
           FROM users u
           LEFT JOIN teacher_assignments ta ON ta.user_id = u.id
           LEFT JOIN subjects s ON s.id = ta.subject_id
           WHERE u.role = 'teacher'
           ORDER BY COALESCE(u.full_name, u.username), s.subject_code, ta.department, ta.year, ta.section""")
    teachers_map = {}
    for r in rows:
        t = teachers_map.setdefault(r["id"], {"id": r["id"], "username": r["username"], "name": r["full_name"] or r["username"],
                                              "email": r["email"], "pending": r["must_change_password"], "assignments": []})
        if r["assignment_id"]:
            t["assignments"].append(r)
    return render_template("hod_teachers.html", teachers=list(teachers_map.values()))


@hod_bp.route("/hod/teachers/template.csv")
@roles_required("admin", "hod")
def template():
    buf = io.StringIO()
    csv.writer(buf).writerows(_TEMPLATE)
    return Response(buf.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": "attachment; filename=teacher_course_mapping_template.csv"})


@hod_bp.route("/hod/teachers/upload", methods=["POST"])
@roles_required("admin", "hod")
def upload():
    rows, err = v.read_csv_upload(request.files.get("csv_file"),
                                  ["teacher_name", "teacher_email", "subject_code", "department", "year", "section"], _ALIASES)
    if err:
        flash(err, "danger")
        return redirect(url_for("hod.teachers"))
    replace = request.form.get("replace") == "1"

    subjects = {r["subject_code"].upper(): r["id"] for r in query_all("SELECT id, subject_code FROM subjects")}
    depts = ss.known_departments()
    valid, errors, names_by_email = [], [], {}

    for row in rows:
        errs = []
        name, e = v.clean_person_name(row.get("teacher_name"), "Teacher name");  errs += [e] if e else []
        email, e = v.clean_email(row.get("teacher_email"));                       errs += [e] if e else []
        code = (row.get("subject_code") or "").strip().upper()
        subject_id = subjects.get(code)
        if not subject_id:
            errs.append(f"Subject code '{row.get('subject_code', '')}' is not in Syllabus Management (add it first).")
        dept, e = v.clean_department(row.get("department"), depts);               errs += [e] if e else []
        year, e = v.clean_year(row.get("year"));                                  errs += [e] if e else []
        sec, e = v.clean_section(row.get("section"));                             errs += [e] if e else []
        if email and name:
            first = names_by_email.setdefault(email, name)
            if first.lower() != name.lower():
                errs.append(f"{email} is listed under two different names ('{first}' and '{name}').")
        if errs:
            errors.append({"line": row["_line"], "ref": f"{row.get('teacher_name', '')} / {row.get('subject_code', '')}",
                           "problem": "; ".join(errs)})
        else:
            valid.append({"name": name, "email": email, "subject_id": subject_id, "code": code,
                          "department": dept, "year": year, "section": sec})

    credentials, new_assignments, existing_assignments, unmatched = [], 0, 0, 0
    with transaction() as conn:
        user_ids = {}
        for r in valid:
            email = r["email"]
            if email not in user_ids:
                u = conn.execute("SELECT id, role FROM users WHERE email = ?", (email,)).fetchone()
                if u and u["role"] != "teacher":
                    errors.append({"line": "-", "ref": email, "problem": f"{email} already belongs to a {u['role'].upper()} account; it can't be a teacher."})
                    user_ids[email] = None
                elif u:
                    user_ids[email] = u["id"]
                else:
                    username = _make_username(conn, email)
                    temp = auth_service.generate_temp_password()
                    cur = conn.execute(
                        "INSERT INTO users (username, password_hash, role, full_name, email, must_change_password) "
                        "VALUES (?, ?, 'teacher', ?, ?, 1)",
                        (username, auth_service.hash_password(temp), r["name"], email))
                    user_ids[email] = cur.lastrowid
                    credentials.append({"name": r["name"], "email": email, "username": username, "password": temp})
                if replace and user_ids[email]:
                    conn.execute("DELETE FROM teacher_assignments WHERE user_id = ?", (user_ids[email],))
        for r in valid:
            uid = user_ids.get(r["email"])
            if not uid:
                continue
            cur = conn.execute(
                "INSERT IGNORE INTO teacher_assignments (user_id, subject_id, department, year, section) VALUES (?,?,?,?,?)",
                (uid, r["subject_id"], r["department"], r["year"], r["section"]))
            if cur.rowcount:
                new_assignments += 1
                has = conn.execute("SELECT 1 FROM students WHERE department=? AND year=? AND section=? LIMIT 1",
                                   (r["department"], r["year"], r["section"])).fetchone()
                unmatched += 0 if has else 1
            else:
                existing_assignments += 1

    audit.log_event("teacher.mapping_upload", "user", None,
                    details={"new_teachers": len(credentials), "new_assignments": new_assignments, "rejected": len(errors)})
    notes = [f"{len(credentials)} new teacher login(s) created; {new_assignments} course assignment(s) added."]
    if existing_assignments:
        notes.append(f"{existing_assignments} assignment(s) already existed and were left as they were.")
    if unmatched:
        notes.append(f"{unmatched} new assignment(s) point to a class with no students yet — they will start showing data once students are added.")
    return render_template("import_result.html", title="Teacher–course mapping", back=url_for("hod.teachers"),
                           created_count=new_assignments, created_label="assignments added", errors=errors,
                           credentials=credentials, note=" ".join(notes))


@hod_bp.route("/hod/assignments/<int:assignment_id>/delete", methods=["POST"])
@roles_required("admin", "hod")
def delete_assignment(assignment_id):
    row = query_one("SELECT * FROM teacher_assignments WHERE id = ?", (assignment_id,))
    if row:
        execute("DELETE FROM teacher_assignments WHERE id = ?", (assignment_id,))
        audit.log_event("teacher.assignment_removed", "user", row["user_id"], details={"subject_id": row["subject_id"]})
        flash("Assignment removed.", "info")
    return redirect(url_for("hod.teachers"))


@hod_bp.route("/hod/teachers/<int:user_id>/reset_password", methods=["POST"])
@roles_required("admin", "hod")
def reset_teacher_password(user_id):
    user = query_one("SELECT * FROM users WHERE id = ? AND role = 'teacher'", (user_id,))
    if not user:
        flash("Teacher not found.", "danger")
    else:
        temp = auth_service.generate_temp_password()
        execute("UPDATE users SET password_hash = ?, must_change_password = 1 WHERE id = ?",
                (auth_service.hash_password(temp), user_id))
        execute("DELETE FROM login_attempts WHERE username = ?", (user["username"],))
        audit.log_event("user.password_reset", "user", user["username"])
        flash(f"New temporary password for {user['username']}: {temp}  (shown once — they must change it at next login)", "warning")
    return redirect(url_for("hod.teachers"))
