"""Student creation with auto-generated IDs and alphabetical roll numbers.

student_id   - permanent, sequential (STU001, STU002 ...). Attendance, marks and
               face data are keyed on it, so it never changes.
roll_number  - a display label assigned alphabetically (by name) inside each class
               (department + year + section), e.g. AIML-3A-07. It is re-sequenced
               whenever the class changes, so it always stays alphabetical.
"""

import re

from database.db import query_all, query_one, transaction
from services import validators as v

ID_PREFIX = "STU"


def _max_seq(conn):
    row = conn.execute(
        "SELECT MAX(CAST(SUBSTRING(student_id, ?) AS UNSIGNED)) AS m FROM students WHERE student_id REGEXP ?",
        (len(ID_PREFIX) + 1, f"^{ID_PREFIX}[0-9]+$")).fetchone()
    return int(row["m"] or 0)


def roll_label(department, year, section, index, width=2):
    return f"{v.dept_code(department)}-{year}{section}-{index:0{width}d}"


def resequence_class(conn, department, year, section):
    """Re-number one class alphabetically (name, then student_id as tie-break)."""
    rows = conn.execute(
        "SELECT student_id FROM students WHERE department = ? AND year = ? AND section = ? "
        "ORDER BY name, student_id", (department, year, section)).fetchall()
    width = max(2, len(str(len(rows))))
    for i, r in enumerate(rows, start=1):
        conn.execute("UPDATE students SET roll_number = ? WHERE student_id = ?",
                     (roll_label(department, year, section, i, width), r["student_id"]))
    return len(rows)


def create_students(records):
    """records: list of already-validated dicts (name, department, year, section,
    semester, email, previous_gpa). Sorts by class then name so IDs and rolls are
    alphabetical, inserts all, and re-sequences every touched class.
    Returns the list of created {student_id, roll_number, name}."""
    ordered = sorted(records, key=lambda r: (r["department"].lower(), r["year"], r["section"], r["name"].lower()))
    created, classes = [], set()
    with transaction() as conn:
        seq = _max_seq(conn)
        for r in ordered:
            seq += 1
            sid = f"{ID_PREFIX}{seq:03d}"
            conn.execute(
                """INSERT INTO students (student_id, roll_number, name, department, year, section,
                                         semester, email, previous_gpa) VALUES (?,?,?,?,?,?,?,?,?)""",
                (sid, "", r["name"], r["department"], r["year"], r["section"], r["semester"],
                 r["email"], r["previous_gpa"]))
            created.append({"student_id": sid, "name": r["name"], "email": r["email"]})
            classes.add((r["department"], r["year"], r["section"]))
        for cls in classes:
            resequence_class(conn, *cls)
        for c in created:
            row = conn.execute("SELECT roll_number FROM students WHERE student_id = ?", (c["student_id"],)).fetchone()
            c["roll_number"] = row["roll_number"]
    return created


def update_student(student_id, data):
    """Apply validated profile data; re-sequence old and new class if needed."""
    with transaction() as conn:
        old = conn.execute("SELECT department, year, section FROM students WHERE student_id = ?",
                           (student_id,)).fetchone()
        conn.execute(
            """UPDATE students SET name=?, department=?, year=?, section=?, semester=?, email=?,
               previous_gpa=? WHERE student_id=?""",
            (data["name"], data["department"], data["year"], data["section"], data["semester"],
             data["email"], data["previous_gpa"], student_id))
        classes = {(data["department"], data["year"], data["section"])}
        if old:
            classes.add((old["department"], old["year"], old["section"]))
        for cls in classes:
            resequence_class(conn, *cls)


def delete_student(student_id):
    with transaction() as conn:
        old = conn.execute("SELECT department, year, section FROM students WHERE student_id = ?",
                           (student_id,)).fetchone()
        conn.execute("DELETE FROM students WHERE student_id = ?", (student_id,))
        if old:
            resequence_class(conn, old["department"], old["year"], old["section"])


def known_departments():
    return [r["department"] for r in query_all(
        "SELECT DISTINCT department FROM students WHERE department IS NOT NULL AND department != '' ORDER BY department")]


def email_taken(email, exclude_student_id=None):
    sql, params = "SELECT student_id FROM students WHERE email = ?", [email]
    if exclude_student_id:
        sql += " AND student_id != ?"
        params.append(exclude_student_id)
    return query_one(sql, tuple(params))


def validate_student_fields(raw, departments=None, exclude_student_id=None):
    """raw: dict with name, department, year, section, semester, email, previous_gpa
    (strings). Returns (clean_dict, errors_list)."""
    errors = []
    name, e = v.clean_person_name(raw.get("name"));            errors += [e] if e else []
    dept, e = v.clean_department(raw.get("department"), departments); errors += [e] if e else []
    year, e = v.clean_year(raw.get("year"));                   errors += [e] if e else []
    sec, e = v.clean_section(raw.get("section"));              errors += [e] if e else []
    sem, e = v.clean_semester(raw.get("semester"), year)
    errors += [e] if e else []
    email, e = v.clean_email(raw.get("email"));                errors += [e] if e else []
    gpa, e = v.clean_cgpa(raw.get("previous_gpa"));            errors += [e] if e else []
    if email and email_taken(email, exclude_student_id):
        errors.append(f"A student with email {email} already exists.")
    return {"name": name, "department": dept, "year": year, "section": sec, "semester": sem,
            "email": email, "previous_gpa": gpa}, errors
