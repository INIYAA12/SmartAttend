"""Role-based access (admin / hod / teacher), teacher-course mapping, and the
validated student / syllabus / mapping imports.

Needs a MySQL/MariaDB server (see MYSQL_SETUP.md). It creates and drops its own
throw-away database, so it never touches your real data."""

import io
import os
import re
import sys

import pytest

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import config

TEST_DB = "smartattend_roles_test"


@pytest.fixture(scope="module")
def env():
    import pymysql
    config.MYSQL_DATABASE = TEST_DB
    config.CSRF_ENABLED = False        # plain POSTs in tests (test_security.py covers CSRF itself)
    raw = pymysql.connect(host=config.MYSQL_HOST, port=config.MYSQL_PORT, user=config.MYSQL_USER, password=config.MYSQL_PASSWORD)
    raw.cursor().execute(f"DROP DATABASE IF EXISTS `{TEST_DB}`")
    raw.close()
    from database import seed
    seed.run(history=True, train=False, log=lambda *_: None)
    yield
    raw = pymysql.connect(host=config.MYSQL_HOST, port=config.MYSQL_PORT, user=config.MYSQL_USER, password=config.MYSQL_PASSWORD)
    raw.cursor().execute(f"DROP DATABASE IF EXISTS `{TEST_DB}`")
    raw.close()


def client_for(username, password):
    from app import create_app
    c = create_app().test_client()
    r = c.post("/login", data={"username": username, "password": password})
    assert r.status_code == 302, r.data
    return c


def upload(c, url, text, **extra):
    data = {"csv_file": (io.BytesIO(text.encode()), "x.csv"), **extra}
    return c.post(url, data=data, content_type="multipart/form-data")


# ------------------------------------------------------------------ roles
def test_page_access_by_role(env):
    admin, hod, teacher = (client_for("admin", "admin123"), client_for("hod", "hod12345"),
                           client_for("teacher_a", "teacher123"))
    assert admin.get("/admin/users").status_code == 200
    assert admin.get("/hod/teachers").status_code == 200
    assert hod.get("/hod/teachers").status_code == 200
    assert hod.get("/admin/users").status_code == 302          # HOD can't manage accounts
    assert hod.get("/admin/audit").status_code == 302
    assert hod.get("/ml/train").status_code == 200
    for url in ("/hod/teachers", "/admin/users", "/ml/train", "/students/add"):
        assert teacher.get(url).status_code == 302, url
    assert hod.get("/students/add").status_code == 200
    # every role can open its dashboard
    for c in (admin, hod, teacher):
        assert c.get("/dashboard").status_code == 200


def test_hod_sees_everything_teacher_sees_part(env):
    from database.db import query_one
    total = query_one("SELECT COUNT(*) AS c FROM students")["c"]
    hod = client_for("hod", "hod12345")
    html = hod.get("/students").get_data(as_text=True)
    assert len(set(re.findall(r"STU\d{3}", html))) == total


# ------------------------------------------------- HOD mapping CSV -> logins
MAPPING = """teacher_name,teacher_email,subject_code,department,year,section
Kavitha Menon,kavitha.menon@college.edu,CS301,AI & ML,3,A
Kavitha Menon,kavitha.menon@college.edu,cs301,ai & ml,3,A
Ravi Teja,ravi.teja@college.edu,CS302,AI & ML,3,B
Bad Subject,bad.subject@college.edu,ZZ999,AI & ML,3,A
Num3 Name,num.name@college.edu,CS301,AI & ML,3,A
Fake Mail,fake@mailinator.com,CS301,AI & ML,3,A
Wrong Year,wrong.year@college.edu,CS301,AI & ML,7,A
"""


@pytest.fixture(scope="module")
def mapped(env):
    hod = client_for("hod", "hod12345")
    r = upload(hod, "/hod/teachers/upload", MAPPING)
    assert r.status_code == 200
    html = r.get_data(as_text=True)
    creds = dict(re.findall(r"<td><code>([a-z0-9._-]+)</code></td><td><code>([A-Za-z0-9]+)</code></td>", html))
    return hod, creds, html


def test_mapping_creates_logins_and_reports_bad_rows(mapped):
    hod, creds, html = mapped
    assert set(creds) == {"kavitha.menon", "ravi.teja"}           # one login per teacher, not per row
    assert "ZZ999" in html and "Disposable" in html and "Num3" in html and "Year must be" in html
    from database.db import query_all
    n = query_all("SELECT COUNT(*) AS c FROM teacher_assignments ta JOIN users u ON u.id=ta.user_id WHERE u.username='kavitha.menon'")
    assert n[0]["c"] == 1                                         # duplicate row in the file collapsed


def test_reupload_does_not_duplicate_accounts(mapped):
    hod, creds, _ = mapped
    html = upload(hod, "/hod/teachers/upload", MAPPING).get_data(as_text=True)
    assert "teacher login(s) created" in html and "0 new teacher login" in html
    from database.db import query_one
    assert query_one("SELECT COUNT(*) AS c FROM users WHERE email='kavitha.menon@college.edu'")["c"] == 1


def test_first_login_forces_password_change(mapped):
    from app import create_app
    _, creds, _ = mapped
    c = create_app().test_client()
    r = c.post("/login", data={"username": "kavitha.menon", "password": creds["kavitha.menon"]})
    assert r.status_code == 302 and "/account/password" in r.headers["Location"]
    assert c.get("/students").status_code == 302                    # blocked until password changed
    assert "/account/password" in c.get("/students").headers["Location"]
    r = c.post("/account/password", data={"current_password": creds["kavitha.menon"],
                                          "new_password": "BrandNewPass1", "confirm_password": "BrandNewPass1"})
    assert r.status_code == 302
    assert c.get("/students").status_code == 200


# ------------------------------------------------------ teacher data scoping
@pytest.fixture(scope="module")
def kav(mapped):
    return client_for("kavitha.menon", "BrandNewPass1") if _pw_changed(mapped) else None


def _pw_changed(mapped):
    from app import create_app
    _, creds, _ = mapped
    c = create_app().test_client()
    r = c.post("/login", data={"username": "kavitha.menon", "password": "BrandNewPass1"})
    if r.status_code == 302 and "/account/password" not in r.headers["Location"]:
        return True
    r = c.post("/login", data={"username": "kavitha.menon", "password": creds["kavitha.menon"]})
    c.post("/account/password", data={"current_password": creds["kavitha.menon"],
                                      "new_password": "BrandNewPass1", "confirm_password": "BrandNewPass1"})
    return True


def _ids(html):
    return set(re.findall(r"STU\d{3}", html))


def test_teacher_sees_only_her_class(kav):
    from database.db import query_all
    sec_a = {r["student_id"] for r in query_all("SELECT student_id FROM students WHERE section='A'")}
    sec_b = {r["student_id"] for r in query_all("SELECT student_id FROM students WHERE section='B'")}
    ids = _ids(kav.get("/students").get_data(as_text=True))
    assert ids == sec_a
    # direct URL to another class's student is refused
    assert kav.get(f"/students/{sorted(sec_b)[0]}").status_code == 403
    assert kav.get(f"/students/{sorted(sec_a)[0]}").status_code == 200


def test_teacher_only_gets_her_course(kav):
    html = kav.get("/academic").get_data(as_text=True)
    assert "Big Data Technologies" in html and "Machine Learning" not in html and "Operating Systems" not in html
    from database.db import query_one
    ml = query_one("SELECT id FROM subjects WHERE subject_code='CS302'")["id"]
    bd = query_one("SELECT id FROM subjects WHERE subject_code='CS301'")["id"]
    assert kav.get(f"/academic?subject_id={ml}&exam_name=X&total_marks=10").status_code == 403
    assert kav.get(f"/reports?subject_id={ml}").status_code == 403
    assert kav.get(f"/reports?subject_id={bd}").status_code == 200
    assert kav.post("/face/attendance/start", data={"subject_id": ml}).status_code == 403
    assert kav.get(f"/academic/export.csv?subject_id={ml}&exam_name=Mid%20Term").status_code == 403


def test_teacher_marks_only_for_own_students(kav):
    from database.db import query_all, query_one
    bd = query_one("SELECT id FROM subjects WHERE subject_code='CS301'")["id"]
    mine = query_all("SELECT student_id FROM students WHERE section='A' ORDER BY student_id")[0]["student_id"]
    other = query_all("SELECT student_id FROM students WHERE section='B' ORDER BY student_id")[0]["student_id"]
    r = kav.post("/academic/save_sheet", data={"subject_id": bd, "exam_name": "Pop Quiz", "total_marks": "20",
                                               "student_id": [mine, other], "obtained_marks": ["15", "18"]},
                 follow_redirects=True)
    assert "Saved 1" in r.get_data(as_text=True) and "not one of your students" in r.get_data(as_text=True)
    assert query_one("SELECT COUNT(*) AS c FROM marks WHERE exam_name='Pop Quiz'")["c"] == 1
    assert query_one("SELECT COUNT(*) AS c FROM marks WHERE exam_name='Pop Quiz' AND student_id=?", (other,))["c"] == 0


def test_teacher_attendance_and_reports_scoped(kav):
    from database.db import query_all
    html = kav.get("/attendance").get_data(as_text=True)
    sec_a = {r["student_id"] for r in query_all("SELECT student_id FROM students WHERE section='A'")}
    assert _ids(html) <= sec_a and _ids(html)
    assert "Machine Learning" not in html.split("<table")[1]
    csv_text = kav.get("/attendance/export.csv").get_data(as_text=True)
    assert "Machine Learning" not in csv_text and "Cyber Security" not in csv_text
    assert kav.get("/reports/chart/feature_importance.png").status_code == 404
    assert kav.get("/reports/chart/attendance_trend.png").status_code == 200
    assert kav.get("/reports/pdf").status_code == 200


def test_teacher_dashboard_and_prediction_scoped(kav):
    html = kav.get("/dashboard").get_data(as_text=True)
    assert "Big Data Technologies" in html and "Cyber Security" not in html and "Live model" not in html
    from database.db import query_all
    other = query_all("SELECT student_id FROM students WHERE section='B' ORDER BY student_id")[0]["student_id"]
    assert kav.post("/prediction", data={"student_id": other}).status_code == 403
    assert kav.post("/prediction/run_all").status_code == 302         # HOD/admin only
    assert kav.post("/face/register/start", data={"student_id": other}).status_code == 403


def test_teacher_cannot_modify_students_or_syllabus(kav):
    assert kav.post("/students/import").status_code == 302
    assert kav.post("/syllabus/add", data={"subject_code": "XX101", "subject_name": "Hack"}).status_code == 302
    from database.db import query_one
    assert query_one("SELECT 1 FROM subjects WHERE subject_code='XX101'") is None


# ---------------------------------------------------------- student add / CSV
def test_manual_add_generates_id_and_alphabetical_roll(env):
    from database.db import query_all
    hod = client_for("hod", "hod12345")
    for name in ("Zara Khan", "Aaron Dsouza"):
        r = hod.post("/students/add", data={"name": name, "department": "AI & ML", "year": "3", "section": "D",
                                            "semester": "5", "email": f"{name.split()[0].lower()}@college.edu",
                                            "previous_gpa": "8.1"}, follow_redirects=True)
        assert "roll number" in r.get_data(as_text=True), r.get_data(as_text=True)[:800]
    rows = query_all("SELECT name, student_id, roll_number FROM students WHERE section='D' ORDER BY roll_number")
    assert [r["name"] for r in rows] == ["Aaron Dsouza", "Zara Khan"]          # alphabetical, even though Zara was added first
    assert rows[0]["roll_number"] == "AIML-3D-01" and rows[1]["roll_number"] == "AIML-3D-02"
    assert rows[1]["student_id"] < "STU999" and re.fullmatch(r"STU\d{3}", rows[0]["student_id"])


@pytest.mark.parametrize("field,value,msg", [
    ("name", "John3 Smith", "letters"), ("name", "A", "2"), ("name", "!!!", "start with a letter"),
    ("email", "not-an-email", "valid email"), ("email", "x@mailinator.com", "Disposable"),
    ("email", "test@test.com", "placeholder"), ("previous_gpa", "11", "0"), ("previous_gpa", "nan", "number"),
    ("previous_gpa", "-2", "number"), ("previous_gpa", "1e1", "number"), ("year", "9", "Year"),
    ("semester", "8", "match year"), ("section", "A1", "Section"), ("department", "CS101", "Department"),
])
def test_student_validation_rejects(env, field, value, msg):
    hod = client_for("hod", "hod12345")
    data = {"name": "Valid Person", "department": "AI & ML", "year": "3", "section": "E", "semester": "5",
            "email": "valid.person@college.edu", "previous_gpa": "7.5"}
    data[field] = value
    from database.db import query_one
    before = query_one("SELECT COUNT(*) AS c FROM students")["c"]
    html = hod.post("/students/add", data=data).get_data(as_text=True)
    assert msg.lower() in html.lower()
    assert query_one("SELECT COUNT(*) AS c FROM students")["c"] == before


def test_duplicate_email_rejected(env):
    hod = client_for("hod", "hod12345")
    data = {"name": "Another Person", "department": "AI & ML", "year": "3", "section": "E", "semester": "5",
            "email": "AARON@college.edu"}
    assert "already exists" in hod.post("/students/add", data=data).get_data(as_text=True)


def test_student_csv_import(env):
    from database.db import query_all
    hod = client_for("hod", "hod12345")
    text = ("name,department,year,section,semester,email,cgpa\n"
            "Meena Pillai,AI & ML,2,A,3,meena@college.edu,9.1\n"
            "Bala Sundar,ai & ml,2,A,3,bala@college.edu,\n"
            "Chitra Rao,AI & ML,2,A,3,chitra@college.edu,8\n"
            "Dup Mail,AI & ML,2,A,3,bala@college.edu,7\n"
            "Bad9 Name,AI & ML,2,A,3,bad9@college.edu,7\n"
            "No Mail,AI & ML,2,A,3,,7\n"
            "Over Gpa,AI & ML,2,A,3,over@college.edu,12\n"
            "Wrong Sem,AI & ML,2,A,5,wrong@college.edu,7\n")
    html = upload(hod, "/students/import", text).get_data(as_text=True)
    assert ">3<" in html and ">5<" in html                         # 3 imported, 5 rejected
    rows = query_all("SELECT name, roll_number, department FROM students WHERE year='2' AND section='A' ORDER BY roll_number")
    assert [r["name"] for r in rows] == ["Bala Sundar", "Chitra Rao", "Meena Pillai"]   # alphabetical roll order
    assert {r["department"] for r in rows} == {"AI & ML"}                               # 'ai & ml' normalised
    assert rows[0]["roll_number"] == "AIML-2A-01"


def test_csv_bad_files(env):
    hod = client_for("hod", "hod12345")
    for body, fname in [("", "a.csv"), ("name,email\nA B,a@b.com\n", "a.csv"), ("name,department,year,section,semester,email\n", "a.csv")]:
        r = hod.post("/students/import", data={"csv_file": (io.BytesIO(body.encode()), fname)},
                     content_type="multipart/form-data", follow_redirects=True)
        assert r.status_code == 200 and "alert-danger" in r.get_data(as_text=True)
    r = hod.post("/students/import", data={"csv_file": (io.BytesIO(b"x"), "evil.exe")},
                 content_type="multipart/form-data", follow_redirects=True)
    assert "Only .csv" in r.get_data(as_text=True)


# -------------------------------------------------------------------- syllabus
def test_syllabus_csv_and_validation(env):
    from database.db import query_one
    hod = client_for("hod", "hod12345")
    html = upload(hod, "/syllabus/import",
                  "subject_code,subject_name\nCS401,Deep Learning Systems\nCS401,Duplicate Code\n9999,Numbers Only\nCS402,12345\nCS403,Data Mining\n").get_data(as_text=True)
    assert query_one("SELECT 1 FROM subjects WHERE subject_code='CS401'") and query_one("SELECT 1 FROM subjects WHERE subject_code='CS403'")
    assert query_one("SELECT 1 FROM subjects WHERE subject_code='9999'") is None
    assert query_one("SELECT 1 FROM subjects WHERE subject_code='CS402'") is None
    r = hod.post("/syllabus/add", data={"subject_code": "x", "subject_name": "Bad"}, follow_redirects=True)
    assert "Subject code" in r.get_data(as_text=True)


# --------------------------------------------------------------- marks / misc
def test_marks_validation_nan_and_range(env):
    from database.db import query_all, query_one
    admin = client_for("admin", "admin123")
    sub = query_one("SELECT id FROM subjects WHERE subject_code='CS308'")["id"]
    sid = query_all("SELECT student_id FROM students ORDER BY student_id")[0]["student_id"]
    for total in ("nan", "inf", "0", "-5", "abc", "5000"):
        r = admin.post("/academic/save_sheet", data={"subject_id": sub, "exam_name": "E1", "total_marks": total,
                                                     "student_id": [sid], "obtained_marks": ["5"]}, follow_redirects=True)
        assert "alert-danger" in r.get_data(as_text=True), total
    assert query_one("SELECT COUNT(*) AS c FROM marks WHERE exam_name='E1'")["c"] == 0
    r = admin.post("/academic/save_sheet", data={"subject_id": sub, "exam_name": "E1", "total_marks": "20",
                                                 "student_id": [sid, "NOPE"], "obtained_marks": ["25", "5"]}, follow_redirects=True)
    assert "above the maximum" in r.get_data(as_text=True)
    assert query_one("SELECT COUNT(*) AS c FROM marks WHERE exam_name='E1'")["c"] == 0


def test_user_management_validation(env):
    from database.db import query_one
    admin = client_for("admin", "admin123")
    r = admin.post("/admin/users/add", data={"username": "1bad", "password": "longenough1", "role": "hod",
                                             "full_name": "Some Body", "email": "s@college.edu"}, follow_redirects=True)
    assert "Username must" in r.get_data(as_text=True)
    r = admin.post("/admin/users/add", data={"username": "newhod", "password": "longenough1", "role": "hod",
                                             "full_name": "New Hod", "email": "newhod@college.edu"}, follow_redirects=True)
    assert "HOD account" in r.get_data(as_text=True) and query_one("SELECT role FROM users WHERE username='newhod'")["role"] == "hod"


def test_csv_formula_injection_neutralised():
    from services.validators import csv_safe
    assert csv_safe("=HYPERLINK(1)") == "'=HYPERLINK(1)" and csv_safe("@x") == "'@x" and csv_safe("Anita") == "Anita"
