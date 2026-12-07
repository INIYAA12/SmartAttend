"""Role-based data scoping -- the single place that decides who may see what.

admin / hod  -> unrestricted (scope_user_id is None).
teacher      -> only the (subject, department, year, section) rows assigned to
                them in `teacher_assignments`.

Every function that touches data takes an explicit `scope_user_id`
(None = unrestricted) so it works the same from web requests, charts and jobs.
The Flask-session helpers at the bottom just supply that id.
"""

from flask import abort, session

from database.db import query_all, query_one

PRIVILEGED = ("admin", "hod")


# ---- SQL fragments ------------------------------------------------------
def student_clause(scope_user_id, alias="st", subject_col=None):
    """WHERE-fragment limiting `alias` (a students row) to the scoped user.
    subject_col: SQL column holding the subject (e.g. 'a.subject_id') -- when
    given, the student must be in a class the teacher teaches THAT subject to."""
    if scope_user_id is None:
        return "1=1", []
    sql = ("EXISTS (SELECT 1 FROM teacher_assignments ta WHERE ta.user_id = ? "
           f"AND ta.department = {alias}.department AND ta.year = {alias}.year "
           f"AND ta.section = {alias}.section")
    params = [scope_user_id]
    if subject_col:
        sql += f" AND ta.subject_id = {subject_col}"
    return sql + ")", params


def subject_clause(scope_user_id, col="sub.id"):
    if scope_user_id is None:
        return "1=1", []
    return f"{col} IN (SELECT subject_id FROM teacher_assignments WHERE user_id = ?)", [scope_user_id]


# ---- Lookups ------------------------------------------------------------
def scoped_subjects(scope_user_id):
    clause, params = subject_clause(scope_user_id, "id")
    return query_all(f"SELECT * FROM subjects WHERE {clause} ORDER BY subject_name", tuple(params))


def scoped_students(scope_user_id, subject_id=None, search=None, section=None):
    clause, params = student_clause(scope_user_id, "st")
    if subject_id and scope_user_id is not None:
        clause = ("EXISTS (SELECT 1 FROM teacher_assignments ta WHERE ta.user_id = ? AND ta.subject_id = ? "
                  "AND ta.department = st.department AND ta.year = st.year AND ta.section = st.section)")
        params = [scope_user_id, subject_id]
    sql = f"SELECT st.* FROM students st WHERE {clause}"
    if section:
        sql += " AND st.section = ?"
        params.append(section)
    if search:
        like = f"%{search}%"
        sql += " AND (st.name LIKE ? OR st.student_id LIKE ? OR st.roll_number LIKE ?)"
        params += [like, like, like]
    sql += " ORDER BY st.name"
    return query_all(sql, tuple(params))


def scoped_sections(scope_user_id, subject_id=None):
    if scope_user_id is None:
        rows = query_all("SELECT DISTINCT section FROM students WHERE section IS NOT NULL AND section != '' ORDER BY section")
    else:
        sql = "SELECT DISTINCT section FROM teacher_assignments WHERE user_id = ?"
        params = [scope_user_id]
        if subject_id:
            sql += " AND subject_id = ?"
            params.append(subject_id)
        rows = query_all(sql + " ORDER BY section", tuple(params))
    return [r["section"] for r in rows]


def can_view_student(scope_user_id, student_id):
    if scope_user_id is None:
        return bool(query_one("SELECT 1 FROM students WHERE student_id = ?", (student_id,)))
    clause, params = student_clause(scope_user_id, "st")
    return bool(query_one(f"SELECT 1 FROM students st WHERE st.student_id = ? AND {clause}",
                          tuple([student_id] + params)))


def can_use_subject(scope_user_id, subject_id):
    if not subject_id:
        return False
    if scope_user_id is None:
        return bool(query_one("SELECT 1 FROM subjects WHERE id = ?", (subject_id,)))
    return bool(query_one("SELECT 1 FROM teacher_assignments WHERE user_id = ? AND subject_id = ?",
                          (scope_user_id, subject_id)))


def can_teach_student(scope_user_id, student_id, subject_id):
    """Is this student in a class the user teaches this subject to?"""
    if scope_user_id is None:
        return True
    return bool(query_one(
        "SELECT 1 FROM students st JOIN teacher_assignments ta ON ta.department = st.department "
        "AND ta.year = st.year AND ta.section = st.section "
        "WHERE st.student_id = ? AND ta.user_id = ? AND ta.subject_id = ?",
        (student_id, scope_user_id, subject_id)))


def assignments_for(user_id):
    return query_all(
        "SELECT ta.*, s.subject_code, s.subject_name FROM teacher_assignments ta "
        "JOIN subjects s ON s.id = ta.subject_id WHERE ta.user_id = ? "
        "ORDER BY s.subject_name, ta.department, ta.year, ta.section", (user_id,))


# ---- Flask-session helpers ---------------------------------------------
def current_role():
    return session.get("role")


def is_privileged():
    return current_role() in PRIVILEGED


def scope_id():
    """None for admin/HOD (see everything); the user's id for a teacher."""
    return None if is_privileged() else session.get("user_id")


def require_student_access(student_id):
    if not can_view_student(scope_id(), student_id):
        abort(403, description="You don't have access to this student.")


def require_subject_access(subject_id):
    if not can_use_subject(scope_id(), subject_id):
        abort(403, description="You aren't assigned to that course.")
