"""Per-subject performance numbers for the dashboard.

Teacher: their own subjects, counted over the classes they teach it to.
Admin/HOD: every subject, counted over the classes it's assigned to (plus any
student who already has attendance/marks for it).
"""

from database.db import query_all, query_one
from services import access


def _enrolled_clause(scope_user_id, subject_id):
    sid = int(subject_id)
    if scope_user_id is not None:
        return ("EXISTS (SELECT 1 FROM teacher_assignments ta WHERE ta.user_id = ? AND ta.subject_id = ? "
                "AND ta.department = st.department AND ta.year = st.year AND ta.section = st.section)"), [scope_user_id, sid]
    return (f"(EXISTS (SELECT 1 FROM teacher_assignments ta WHERE ta.subject_id = {sid} AND ta.department = st.department "
            f"AND ta.year = st.year AND ta.section = st.section) "
            f"OR EXISTS (SELECT 1 FROM attendance x WHERE x.student_id = st.student_id AND x.subject_id = {sid}) "
            f"OR EXISTS (SELECT 1 FROM marks y WHERE y.student_id = st.student_id AND y.subject_id = {sid}))"), []


def subject_performance(scope_user_id):
    out = []
    for sub in access.scoped_subjects(scope_user_id):
        clause, params = _enrolled_clause(scope_user_id, sub["id"])
        sid = sub["id"]
        students = query_one(f"SELECT COUNT(*) AS c FROM students st WHERE {clause}", tuple(params))["c"]
        if students == 0:
            out.append({"id": sid, "code": sub["subject_code"], "name": sub["subject_name"], "students": 0,
                        "sessions": 0, "attendance": None, "avg_marks": None, "low_attendance": 0, "high_risk": 0,
                        "classes": _classes_label(scope_user_id, sid)})
            continue

        sessions = query_one(
            f"SELECT COUNT(DISTINCT a.date) AS c FROM attendance a JOIN students st ON st.student_id = a.student_id "
            f"WHERE a.subject_id = ? AND {clause}", tuple([sid] + params))["c"]
        per_student = {r["student_id"]: r["c"] for r in query_all(
            f"SELECT a.student_id, COUNT(*) AS c FROM attendance a JOIN students st ON st.student_id = a.student_id "
            f"WHERE a.subject_id = ? AND {clause} GROUP BY a.student_id", tuple([sid] + params))}
        all_ids = [r["student_id"] for r in query_all(f"SELECT st.student_id FROM students st WHERE {clause}", tuple(params))]

        attendance, low = None, 0
        if sessions:
            pcts = [min(100.0, per_student.get(i, 0) / sessions * 100) for i in all_ids]
            attendance = round(sum(pcts) / len(pcts), 1)
            low = sum(1 for p in pcts if p < 75)

        avg_marks = query_one(
            f"SELECT AVG(m.percentage) AS a FROM marks m JOIN students st ON st.student_id = m.student_id "
            f"WHERE m.subject_id = ? AND {clause}", tuple([sid] + params))["a"]
        high_risk = query_one(
            f"SELECT COUNT(*) AS c FROM latest_predictions p JOIN students st ON st.student_id = p.student_id "
            f"WHERE p.risk_level = 'High' AND {clause}", tuple(params))["c"]

        out.append({"id": sid, "code": sub["subject_code"], "name": sub["subject_name"], "students": students,
                    "sessions": sessions, "attendance": attendance,
                    "avg_marks": round(avg_marks, 1) if avg_marks is not None else None,
                    "low_attendance": low, "high_risk": high_risk, "classes": _classes_label(scope_user_id, sid)})
    return out


def _classes_label(scope_user_id, subject_id):
    sql = "SELECT DISTINCT department, year, section FROM teacher_assignments WHERE subject_id = ?"
    params = [subject_id]
    if scope_user_id is not None:
        sql += " AND user_id = ?"
        params.append(scope_user_id)
    rows = query_all(sql + " ORDER BY department, year, section", tuple(params))
    return ", ".join(f"{r['department']} {r['year']}{r['section']}" for r in rows)
