"""Browser-camera sessions.

The camera is opened by the *user's browser* (getUserMedia) and each frame is
POSTed to the server as a JPEG. That is what makes face registration and live
attendance work when the site is hosted online -- a cloud server has no webcam.

Each logged-in user gets their own session (registration OR attendance), so two
teachers can take attendance at the same time. Inference is serialised with a
lock because the ArcFace model is shared. Idle sessions are dropped after 30 min.
"""

import threading
import time

import cv2
import numpy as np

MAX_FRAME_WIDTH = 960
IDLE_SECONDS = 30 * 60

_sessions = {}                 # user_id -> {"kind", "processor", "touched"}
_sessions_lock = threading.Lock()
_infer_lock = threading.Lock()


def _purge_idle(now):
    for uid in [u for u, s in _sessions.items() if now - s["touched"] > IDLE_SECONDS]:
        del _sessions[uid]


def start(user_id, kind, processor):
    now = time.time()
    with _sessions_lock:
        _purge_idle(now)
        _sessions[user_id] = {"kind": kind, "processor": processor, "touched": now}
    return processor


def get(user_id, kind=None):
    with _sessions_lock:
        s = _sessions.get(user_id)
        if s and (kind is None or s["kind"] == kind):
            return s["processor"]
    return None


def stop(user_id):
    with _sessions_lock:
        _sessions.pop(user_id, None)


def kind_of(user_id):
    with _sessions_lock:
        s = _sessions.get(user_id)
        return s["kind"] if s else None


def process_jpeg(user_id, jpeg_bytes):
    """Runs one browser frame through the user's session.
    Returns (status_dict, overlay_dict_or_None). Raises LookupError if there is
    no active session, ValueError if the bytes aren't a decodable image."""
    with _sessions_lock:
        s = _sessions.get(user_id)
        if s:
            s["touched"] = time.time()
    if not s:
        raise LookupError("No active camera session. Start one first.")
    arr = np.frombuffer(jpeg_bytes, dtype=np.uint8)
    frame = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if frame is None:
        raise ValueError("That isn't a valid image frame.")
    h, w = frame.shape[:2]
    if w > MAX_FRAME_WIDTH:
        scale = MAX_FRAME_WIDTH / w
        frame = cv2.resize(frame, (MAX_FRAME_WIDTH, int(h * scale)))
        h, w = frame.shape[:2]

    proc = s["processor"]
    with _infer_lock:
        proc.process(frame)
    overlay = getattr(proc, "overlay", None)
    if overlay:
        overlay = dict(overlay, frame_w=w, frame_h=h)
    return proc.status(), overlay, getattr(proc, "message", "")
