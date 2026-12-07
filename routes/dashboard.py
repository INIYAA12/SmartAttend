import datetime
from flask import Blueprint, render_template, request, jsonify
from database.db import query_all, query_one
from routes.auth import login_required
from services import access
from services.subject_stats import subject_performance

dashboard_bp = Blueprint("dashboard", __name__)


def get_attendance_trend_data(start_str=None, end_str=None, scope_user_id=None):
    """
    Computes daily distinct student attendance counts for any specified date range.
    Teachers only get attendance for their own courses / classes.
    Returns: (trend_list, has_data, error_message, resolved_start_str, resolved_end_str)
    """
    today = datetime.date.today()

    if not end_str or not end_str.strip():
        end_date = today
        resolved_end = end_date.isoformat()
    else:
        try:
            end_date = datetime.date.fromisoformat(end_str.strip())
            resolved_end = end_date.isoformat()
        except ValueError:
            return [], False, "Invalid End Date format (expected YYYY-MM-DD).", start_str, end_str

    if not start_str or not start_str.strip():
        start_date = end_date - datetime.timedelta(days=6)
        resolved_start = start_date.isoformat()
    else:
        try:
            start_date = datetime.date.fromisoformat(start_str.strip())
            resolved_start = start_date.isoformat()
        except ValueError:
            return [], False, "Invalid Start Date format (expected YYYY-MM-DD).", start_str, end_str

    if start_date > end_date:
        return [], False, "Start Date cannot be after End Date.", resolved_start, resolved_end
    if (end_date - start_date).days > 366:
        return [], False, "Please choose a range of at most one year.", resolved_start, resolved_end

    clause, cparams = access.student_clause(scope_user_id, "st", "a.subject_id")
    rows = query_all(
        f"""
        SELECT a.date, COUNT(DISTINCT a.student_id) AS c
        FROM attendance a JOIN students st ON st.student_id = a.student_id
        WHERE a.date >= ? AND a.date <= ? AND {clause}
        GROUP BY a.date
        ORDER BY a.date ASC
        """,
        tuple([resolved_start, resolved_end] + cparams),
    )
    date_map = {r["date"]: r["c"] for r in rows}

    trend = []
    has_data = False
    cur = start_date
    while cur <= end_date:
        d_str = cur.isoformat()
        c = date_map.get(d_str, 0)
        if c > 0:
            has_data = True
        trend.append({"date": d_str, "count": c})
        cur += datetime.timedelta(days=1)

    return trend, has_data, None, resolved_start, resolved_end


def _section_and_overall_stats(sc):
    """One pass of grouped queries (instead of several queries per student).
    Returns (section_stats, overall_attendance_pct) for the user's scope."""
    s_clause, s_params = access.student_clause(sc, "st")
    students = query_all(
        f"SELECT st.student_id, st.department, st.year, st.section FROM students st WHERE {s_clause}", tuple(s_params))

    a_clause, a_params = access.student_clause(sc, "st", "a.subject_id")
    class_sessions = {(r["department"], r["year"], r["section"]): r["c"] for r in query_all(
        f"""SELECT st.department, st.year, st.section, COUNT(DISTINCT CONCAT(a.date, '-', a.subject_id)) AS c
            FROM attendance a JOIN students st ON st.student_id = a.student_id
            WHERE {a_clause} GROUP BY st.department, st.year, st.section""", tuple(a_params))}
    present = {r["student_id"]: r["c"] for r in query_all(
        f"""SELECT a.student_id, COUNT(*) AS c FROM attendance a JOIN students st ON st.student_id = a.student_id
            WHERE {a_clause} GROUP BY a.student_id""", tuple(a_params))}

    m_clause, m_params = access.student_clause(sc, "st", "m.subject_id")
    marks_avg = {r["student_id"]: r["a"] for r in query_all(
        f"""SELECT m.student_id, AVG(m.percentage) AS a FROM marks m JOIN students st ON st.student_id = m.student_id
            WHERE {m_clause} GROUP BY m.student_id""", tuple(m_params))}

    high = {r["student_id"] for r in query_all(
        f"""SELECT p.student_id FROM latest_predictions p JOIN students st ON st.student_id = p.student_id
            WHERE p.risk_level = 'High' AND {s_clause}""", tuple(s_params))}

    groups, all_pcts = {}, []
    for s in students:
        key = (s["department"], s["year"], s["section"])
        g = groups.setdefault(key, {"count": 0, "att": [], "marks": [], "high": 0})
        g["count"] += 1
        sessions = class_sessions.get(key, 0)
        if sessions:
            pct = min(100.0, present.get(s["student_id"], 0) / sessions * 100)
            g["att"].append(pct)
            all_pcts.append(pct)
        if marks_avg.get(s["student_id"]) is not None:
            g["marks"].append(max(0.0, min(100.0, marks_avg[s["student_id"]])))
        if s["student_id"] in high:
            g["high"] += 1

    multi_class = len({(k[0], k[1]) for k in groups}) > 1
    stats = []
    for (dept, year, sec), g in sorted(groups.items(), key=lambda kv: (kv[0][2] or "", kv[0][0] or "", kv[0][1] or "")):
        if not sec:
            continue
        stats.append({
            "section": f"{sec} ({dept}, Yr {year})" if multi_class else sec,
            "student_count": g["count"],
            "avg_attendance": round(sum(g["att"]) / len(g["att"]), 1) if g["att"] else 0.0,
            "avg_marks": round(sum(g["marks"]) / len(g["marks"]), 1) if g["marks"] else 0.0,
            "high_risk_count": g["high"],
        })
    overall = round(sum(all_pcts) / len(all_pcts), 1) if all_pcts else 0.0
    return stats, overall


@dashboard_bp.route("/")
@dashboard_bp.route("/dashboard")
@login_required
def index():
    sc = access.scope_id()
    today = datetime.date.today().isoformat()
    s_clause, s_params = access.student_clause(sc, "st")
    a_clause, a_params = access.student_clause(sc, "st", "a.subject_id")

    total_students = query_one(f"SELECT COUNT(*) AS c FROM students st WHERE {s_clause}", tuple(s_params))["c"]

    sessions_today = query_one(
        f"""SELECT COUNT(DISTINCT a.subject_id) AS c FROM attendance a JOIN students st ON st.student_id = a.student_id
            WHERE a.date = ? AND {a_clause}""", tuple([today] + a_params))["c"]
    if sessions_today > 0:
        session_held_today = True
        present_today = query_one(
            f"""SELECT COUNT(DISTINCT a.student_id) AS c FROM attendance a JOIN students st ON st.student_id = a.student_id
                WHERE a.date = ? AND {a_clause}""", tuple([today] + a_params))["c"]
        expected_today = query_one(
            f"""SELECT COUNT(*) AS c FROM students st WHERE {s_clause} AND EXISTS (
                    SELECT 1 FROM attendance a JOIN students s2 ON a.student_id = s2.student_id
                    WHERE a.date = ? AND s2.department = st.department AND s2.year = st.year AND s2.section = st.section)""",
            tuple(s_params + [today]))["c"] or total_students
        absent_today = max(expected_today - present_today, 0)
        today_attendance_pct = round((present_today / expected_today) * 100, 1) if expected_today else 0.0
    else:
        session_held_today = False
        present_today = 0
        absent_today = 0
        today_attendance_pct = 0.0

    section_stats, overall_attendance_pct = _section_and_overall_stats(sc)

    risk_counts = {"Low": 0, "Medium": 0, "High": 0}
    for row in query_all(
        f"""SELECT p.risk_level, COUNT(*) AS c FROM latest_predictions p JOIN students st ON st.student_id = p.student_id
            WHERE {s_clause} GROUP BY p.risk_level""", tuple(s_params)):
        risk_counts[row["risk_level"]] = row["c"]

    req_start = request.args.get("start_date")
    req_end = request.args.get("end_date")
    trend, has_trend_data, trend_error, start_date, end_date = get_attendance_trend_data(req_start, req_end, sc)

    at_risk = query_all(
        f"""SELECT p.student_id, st.name, st.section, p.predicted_score, p.risk_level
            FROM latest_predictions p JOIN students st ON st.student_id = p.student_id
            WHERE p.risk_level IN ('High', 'Medium') AND {s_clause} ORDER BY p.predicted_score ASC LIMIT 6""",
        tuple(s_params))
    from ml import registry
    model_info = registry.get_current_version_info() if access.is_privileged() else None

    db_bounds = query_one(
        f"""SELECT MIN(a.date) AS min_d, MAX(a.date) AS max_d FROM attendance a JOIN students st ON st.student_id = a.student_id
            WHERE {a_clause}""", tuple(a_params))
    min_available_date = db_bounds["min_d"] if db_bounds and db_bounds["min_d"] else (datetime.date.today() - datetime.timedelta(days=30)).isoformat()
    max_available_date = db_bounds["max_d"] if db_bounds and db_bounds["max_d"] else today

    return render_template(
        "dashboard.html", at_risk=at_risk, model_info=model_info, total_students=total_students,
        present_today=present_today, absent_today=absent_today, session_held_today=session_held_today,
        today_attendance_pct=today_attendance_pct, overall_attendance_pct=overall_attendance_pct,
        risk_counts=risk_counts, trend=trend, section_stats=section_stats,
        start_date=start_date, end_date=end_date, has_trend_data=has_trend_data, trend_error=trend_error,
        min_available_date=min_available_date, max_available_date=max_available_date,
        subject_stats=subject_performance(sc), scoped=not access.is_privileged(),
        my_courses=access.assignments_for(sc) if sc else [],
    )


@dashboard_bp.route("/dashboard/attendance-trend")
@login_required
def attendance_trend_api():
    """Dynamic JSON endpoint for asynchronous date-range attendance chart updates."""
    req_start = request.args.get("start_date")
    req_end = request.args.get("end_date")
    trend, has_data, err_msg, resolved_start, resolved_end = get_attendance_trend_data(req_start, req_end, access.scope_id())

    if err_msg:
        return jsonify({"ok": False, "error": err_msg}), 400

    total_attendance = sum(t["count"] for t in trend)
    avg_daily = round(total_attendance / len(trend), 1) if trend else 0.0
    peak_count = max((t["count"] for t in trend), default=0)

    return jsonify({
        "ok": True,
        "labels": [t["date"] for t in trend],
        "counts": [t["count"] for t in trend],
        "has_data": has_data,
        "start_date": resolved_start,
        "end_date": resolved_end,
        "total_days": len(trend),
        "total_attendance": total_attendance,
        "avg_daily": avg_daily,
        "peak_count": peak_count,
    })
