"""Browser-camera flow end to end with the REAL ArcFace model: register a face by
posting JPEG frames (exactly what the page does), then take attendance with it.
Skipped when insightface isn't installed. Uses a throw-away DB and temp face storage."""

import os
import sys
import tempfile
import time

import pytest

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import config

pytest.importorskip("insightface")
cv2 = pytest.importorskip("cv2")

TEST_DB = "smartattend_camera_test"


@pytest.fixture(scope="module")
def env():
    import pymysql
    from skimage import data
    config.MYSQL_DATABASE = TEST_DB
    config.CSRF_ENABLED = False
    tmp = tempfile.mkdtemp()
    config.FACES_DIR = os.path.join(tmp, "faces")
    config.FACE_GALLERY_PATH = os.path.join(tmp, "gallery.npz")
    raw = pymysql.connect(host=config.MYSQL_HOST, port=config.MYSQL_PORT, user=config.MYSQL_USER, password=config.MYSQL_PASSWORD)
    raw.cursor().execute(f"DROP DATABASE IF EXISTS `{TEST_DB}`")
    from database import seed
    seed.run(history=False, train=False, log=lambda *_: None)
    ok, buf = cv2.imencode(".jpg", cv2.cvtColor(data.astronaut(), cv2.COLOR_RGB2BGR))
    yield buf.tobytes()
    raw.cursor().execute(f"DROP DATABASE IF EXISTS `{TEST_DB}`")
    raw.close()


def client_for(u, p):
    from app import create_app
    c = create_app().test_client()
    assert c.post("/login", data={"username": u, "password": p}).status_code == 302
    return c


def frame(c, jpg):
    return c.post("/face/frame", data=jpg, content_type="image/jpeg")


def test_no_session_and_bad_frames(env):
    hod = client_for("hod", "hod12345")
    assert frame(hod, env).status_code == 409                    # no active session yet
    hod.post("/face/register/start", data={"student_id": "STU001"})
    assert frame(hod, b"not an image").status_code == 400
    assert frame(hod, b"").status_code == 400
    hod.post("/face/stop")
    from app import create_app
    anon = create_app().test_client()
    assert anon.post("/face/frame", data=env, content_type="image/jpeg").status_code == 302   # login required


def test_register_then_take_attendance(env):
    from database.db import query_one
    hod = client_for("hod", "hod12345")
    assert hod.post("/face/register/start", data={"student_id": "STU001"}).get_json()["ok"]
    done, last = False, None
    for _ in range(40):
        r = frame(hod, env)
        assert r.status_code == 200, r.get_data(as_text=True)
        last = r.get_json()
        assert last["overlay"] and last["overlay"]["frame_w"] > 0          # browser gets a box to draw
        if last["status"]["done"]:
            done = True
            break
        time.sleep(0.32)
    assert done, last
    assert query_one("SELECT face_registered FROM students WHERE student_id='STU001'")["face_registered"] == 1
    assert len(os.listdir(os.path.join(config.FACES_DIR, "STU001"))) == config.FACE_SAMPLES_PER_STUDENT

    # live attendance as HOD -> recognised and marked
    sub = query_one("SELECT id FROM subjects WHERE subject_code='CS301'")["id"]
    assert hod.post("/face/attendance/start", data={"subject_id": sub}).get_json()["ok"]
    r = frame(hod, env).get_json()
    assert r["status"]["marked_students"] == ["STU001"] and "STU001" in r["overlay"]["label"]
    assert query_one("SELECT COUNT(*) AS c FROM attendance WHERE student_id='STU001' AND subject_id=?", (sub,))["c"] == 1
    frame(hod, env)                                                         # same face again: no duplicate
    assert query_one("SELECT COUNT(*) AS c FROM attendance WHERE student_id='STU001'")["c"] == 1
    hod.post("/face/stop")


def test_teacher_only_marks_her_own_class(env):
    from database.db import query_one
    # STU001 is in section A. teacher_c teaches CS301 only to section C -> must NOT be marked.
    tc = client_for("teacher_c", "teacher123")
    sub = query_one("SELECT id FROM subjects WHERE subject_code='CS301'")["id"]
    assert tc.post("/face/attendance/start", data={"subject_id": sub}).get_json()["ok"]
    r = frame(tc, env).get_json()
    assert r["status"]["marked_students"] == [] and "not in your class" in r["overlay"]["label"]
    assert query_one("SELECT COUNT(*) AS c FROM attendance WHERE student_id='STU001' AND subject_id=?", (sub,))["c"] == 1  # only the HOD's mark from before
    # a course she doesn't teach is refused outright
    other = query_one("SELECT id FROM subjects WHERE subject_code='CS302'")["id"]
    assert tc.post("/face/attendance/start", data={"subject_id": other}).status_code == 403
    # teacher_a (sections A,B) CAN mark an A-section student -- and sessions are per-user
    ta = client_for("teacher_a", "teacher123")
    assert ta.post("/face/attendance/start", data={"subject_id": sub}).get_json()["ok"]
    assert "STU001" in frame(ta, env).get_json()["overlay"]["label"]
    assert "not in your class" in frame(tc, env).get_json()["overlay"]["label"]   # tc's session unaffected by ta's


def test_teacher_cannot_register_other_class_face(env):
    tc = client_for("teacher_c", "teacher123")
    assert tc.post("/face/register/start", data={"student_id": "STU001"}).status_code == 403
