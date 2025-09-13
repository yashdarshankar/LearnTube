# from fastapi import FastAPI
# from fastapi.middleware.cors import CORSMiddleware

# # Create FastAPI app
# app = FastAPI()

# # Allow Chrome extension (content.js) to call this API
# app.add_middleware(
#     CORSMiddleware,
#     allow_origins=["*"],  # for learning; later restrict to your extension ID
#     allow_credentials=True,
#     allow_methods=["*"],
#     allow_headers=["*"],
# )

# # -----------------------------
# # Fixed playback speed
# # -----------------------------
# FIXED_SPEED = 1.75   # <--- change this value to whatever you want

# @app.get("/speed")
# def get_speed():
#     """
#     Always return the fixed speed as JSON.
#     The Chrome extension polls this endpoint every few seconds.
#     """
#     return {"speed": FIXED_SPEED}

# @app.get("/health")
# def health():
#     """Simple health check."""
#     return {"status": "ok"}
# server.py
import threading
import time
from collections import deque
from typing import Optional

import cv2
import mediapipe as mp
import numpy as np
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

# -----------------------------
# FastAPI app
# -----------------------------
app = FastAPI()
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],   # for learning; restrict later
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# -----------------------------
# Globals updated by the camera thread
# -----------------------------
_current_speed: float = 1.0
_last_update_ts: float = 0.0
_running = True

# Camera control
_use_camera = True          # <-- default: camera enabled
_cap: Optional[cv2.VideoCapture] = None

# Safety bounds for YouTube
MIN_SPEED, MAX_SPEED = 0.1, 16.0

# Fallback when camera is off/unavailable
FALLBACK_SPEED = 1

# -----------------------------
# Math helpers
# -----------------------------
def clamp(x, a, b):
    return max(a, min(b, x))

def smooth(prev, new, alpha=0.2):
    """Exponential moving average."""
    return (1 - alpha) * prev + alpha * new

def l2(p, q):
    return float(np.linalg.norm(np.array(p) - np.array(q)))

# -----------------------------
# Eye/iris landmark sets (MediaPipe Face Mesh)
# -----------------------------
LEFT_EYE = [33, 160, 158, 133, 153, 144]    # [p1, p2, p3, p4, p5, p6]
RIGHT_EYE = [263, 387, 385, 362, 380, 373]  # [p1, p2, p3, p4, p5, p6]
LEFT_IRIS = [468, 469, 470, 471]
RIGHT_IRIS = [473, 474, 475, 476]

def eye_aspect_ratio(landmarks, eye_ids):
    # EAR = (|p2-p6| + |p3-p5|) / (2*|p1-p4|)
    p1, p2, p3, p4, p5, p6 = (landmarks[i] for i in eye_ids)
    return (l2(p2, p6) + l2(p3, p5)) / (2.0 * l2(p1, p4) + 1e-6)

def iris_center(landmarks, iris_ids):
    pts = np.array([landmarks[i] for i in iris_ids])
    return pts.mean(axis=0)

def horizontal_ratio(landmarks, eye_ids, iris_ids):
    """
    0.0 near left corner, 1.0 near right corner (for that eye).
    """
    p1, _, _, p4, _, _ = (landmarks[i] for i in eye_ids)  # corners
    ic = iris_center(landmarks, iris_ids)
    eye_width = l2(p1, p4) + 1e-6
    ratio = l2(p1, ic) / eye_width
    return float(clamp(ratio, 0.0, 1.0))

def map_focus_to_speed(ear_left, ear_right, gaze_ratio, face_conf, prev_speed):
    """
    Simple heuristic:
    - If no face reliably detected → slow (0.75)
    - If eyes closed (low EAR) → slow (0.75)
    - Otherwise map gaze to ~[0.9, 1.5], slightly biased fast for study
    """
    if face_conf < 0.5:
        target = 0.75
    else:
        EAR = (ear_left + ear_right) / 2.0
        eyes_closed = EAR < 0.18
        if eyes_closed:
            target = 0.75
        else:
            target = 0.9 + (gaze_ratio * 0.6)  # 0.9 .. 1.5
            target += 0.1                      # slight bias
            target = clamp(target, 0.75, 1.5)

    speed = smooth(prev_speed, target, alpha=0.25)
    return clamp(speed, 0.1, 2.0)

# -----------------------------
# Camera worker thread
# -----------------------------
def _release_cap():
    global _cap
    if _cap is not None:
        try:
            _cap.release()
        except Exception:
            pass
        _cap = None

def camera_loop():
    global _current_speed, _last_update_ts, _running, _use_camera, _cap

    mp_face = mp.solutions.face_mesh

    with mp_face.FaceMesh(
        max_num_faces=1,
        refine_landmarks=True,  # enables iris landmarks
        min_detection_confidence=0.5,
        min_tracking_confidence=0.5,
    ) as face_mesh:

        recent_speeds = deque(maxlen=5)
        prev_speed = 1.0

        while _running:
            # If camera is disabled, make sure it's released and serve fallback
            if not _use_camera:
                _release_cap()
                _current_speed = FALLBACK_SPEED
                _last_update_ts = time.time()
                time.sleep(0.25)
                continue

            # Ensure camera is opened
            if _cap is None:
                cap = cv2.VideoCapture(0)
                if not cap.isOpened():
                    # camera unavailable; serve fallback
                    _current_speed = FALLBACK_SPEED
                    _last_update_ts = time.time()
                    time.sleep(0.5)
                    continue
                _cap = cap

            ok, frame = _cap.read()
            if not ok:
                # transient failure
                time.sleep(0.02)
                continue

            rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            results = face_mesh.process(rgb)

            if not results.multi_face_landmarks:
                new_speed = 0.75
            else:
                face_landmarks = results.multi_face_landmarks[0]
                ih, iw = frame.shape[:2]

                pts = []
                for lm in face_landmarks.landmark:
                    pts.append(np.array([lm.x * iw, lm.y * ih], dtype=np.float32))

                ear_l = eye_aspect_ratio(pts, LEFT_EYE)
                ear_r = eye_aspect_ratio(pts, RIGHT_EYE)
                gaze_l = horizontal_ratio(pts, LEFT_EYE, LEFT_IRIS)

                # crude confidence proxy
                face_conf = 1.0 if 0.05 < ear_l < 0.6 and 0.05 < ear_r < 0.6 else 0.3
                new_speed = map_focus_to_speed(ear_l, ear_r, gaze_l, face_conf, prev_speed)

            recent_speeds.append(new_speed)
            smoothed = float(np.mean(recent_speeds))
            prev_speed = smoothed

            _current_speed = clamp(smoothed, MIN_SPEED, MAX_SPEED)
            _last_update_ts = time.time()

            # ~30fps target
            time.sleep(0.03)

# Start camera thread
_thread = threading.Thread(target=camera_loop, daemon=True)
_thread.start()

# -----------------------------
# API Endpoints
# -----------------------------
@app.get("/speed")
def get_speed():
    """
    Returns the current speed.
    If camera is off or stale, returns FALLBACK_SPEED.
    """
    stale = (time.time() - _last_update_ts > 3.0)
    if stale or not _use_camera:
        return {"speed": float(FALLBACK_SPEED), "camera": "off" if not _use_camera else "stale"}
    return {"speed": float(clamp(_current_speed, MIN_SPEED, MAX_SPEED)), "camera": "on"}

@app.get("/camera/status")
def camera_status():
    return {"enabled": bool(_use_camera), "fallback_speed": FALLBACK_SPEED}

@app.post("/camera/enable")
def camera_enable():
    global _use_camera
    _use_camera = True
    return {"ok": True, "enabled": True}

@app.post("/camera/disable")
def camera_disable():
    global _use_camera
    _use_camera = False
    _release_cap()
    return {"ok": True, "enabled": False}

@app.post("/fallback/set")
def set_fallback(speed: float):
    """
    Set the fallback fixed speed used when camera is OFF or stale.
    Example: POST /fallback/set?speed=0.75
    """
    global FALLBACK_SPEED
    FALLBACK_SPEED = float(clamp(speed, 0.1, 16.0))
    return {"ok": True, "fallback_speed": FALLBACK_SPEED}

@app.get("/health")
def health():
    return {"status": "ok", "updated": _last_update_ts}
