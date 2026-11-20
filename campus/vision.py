"""Optional FaceNet adapter for the supervised check-in station."""

import base64
import binascii
import math
from threading import Lock


_detector_lock = Lock()
_detector = None


class FrameError(ValueError):
    pass


def decode_frame(data):
    import cv2
    import numpy as np

    if not isinstance(data, str) or len(data) > 500_000:
        raise FrameError("Invalid camera frame.")
    try:
        raw = base64.b64decode(data, validate=True)
    except (ValueError, binascii.Error) as exc:
        raise FrameError("Invalid camera frame.") from exc
    if not raw.startswith(b"\xff\xd8"):
        raise FrameError("Use a JPEG camera frame.")
    from PIL import Image
    from io import BytesIO
    try:
        with Image.open(BytesIO(raw)) as image:
            if image.width > 1280 or image.height > 960:
                raise FrameError("The camera frame is too large.")
    except (OSError, Image.DecompressionBombError) as exc:
        raise FrameError("Invalid JPEG camera frame.") from exc
    frame = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
    if frame is None:
        raise FrameError("Invalid JPEG camera frame.")
    return frame


def locate_face(data):
    import cv2

    frame = decode_frame(data)
    height, width = frame.shape[:2]
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    global _detector
    with _detector_lock:
        if _detector is None:
            _detector = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
        faces = _detector.detectMultiScale(gray, scaleFactor=1.15, minNeighbors=5, minSize=(30, 30))
    if len(faces) != 1:
        return None
    x, y, face_width, face_height = map(int, faces[0])
    return [x / width, y / height, face_width / width, face_height / height]


def face_sample(data):
    from deepface import DeepFace

    frame = decode_frame(data)
    try:
        faces = DeepFace.represent(frame, model_name="Facenet", detector_backend="opencv", align=True)
    except ValueError as exc:
        raise FrameError("Position one face clearly in front of the camera.") from exc
    if len(faces) != 1:
        raise FrameError("Only one student should stand in front of the camera.")
    area = faces[0]["facial_area"]
    if min(area["w"], area["h"]) < 80:
        raise FrameError("Move closer to the camera.")
    height, width = frame.shape[:2]
    box = [area["x"] / width, area["y"] / height, area["w"] / width, area["h"] / height]
    return faces[0]["embedding"], box


def normalized(vector):
    size = math.sqrt(sum(value * value for value in vector))
    if not math.isfinite(size) or not size:
        raise FrameError("No usable face was captured.")
    return [value / size for value in vector]


def distance(first, second):
    return 1 - sum(x * y for x, y in zip(first, second, strict=True))


def match(vector, candidates):
    ranked = sorted((distance(vector, template), student_id) for student_id, template in candidates)
    if not ranked or ranked[0][0] > 0.35:
        return None
    if len(ranked) > 1 and ranked[1][0] - ranked[0][0] < 0.08:
        return None
    return ranked[0][1]
