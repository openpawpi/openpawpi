"""AprilTag (tag36h11) detector with OpenCV 4.7+ and legacy ArUco compatibility.

Designed for Hiwonder PuppyPi (Raspberry Pi OS / Ubuntu OpenCV builds) as well
as desktop development. Supports both:
- OpenCV 4.7+ ``cv2.aruco.ArucoDetector(dictionary, parameters).detectMarkers(...)``
- Legacy OpenCV <4.7 ``cv2.aruco.detectMarkers(...)``
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional, Sequence, Tuple


DEFAULT_DICTIONARY_NAME = "DICT_APRILTAG_36h11"


@dataclass(frozen=True)
class TagDetection:
    """Structured AprilTag detection suitable for room behaviors and v2 visual servoing."""

    tag_id: int
    center_x: float
    center_y: float
    norm_x: float
    width_px: float
    height_px: float
    corners: Tuple[Tuple[float, float], ...]

    @property
    def area_px(self) -> float:
        return self.width_px * self.height_px

    def to_dict(self) -> dict[str, Any]:
        return {
            "tag_id": self.tag_id,
            "center_x": self.center_x,
            "center_y": self.center_y,
            "norm_x": self.norm_x,
            "width_px": self.width_px,
            "height_px": self.height_px,
            "corners": [list(pt) for pt in self.corners],
        }


def _import_cv2() -> Any:
    try:
        import cv2  # type: ignore

        return cv2
    except Exception as exc:  # pragma: no cover - environment dependent
        raise RuntimeError("OpenCV (cv2) is required for AprilTag detection") from exc


def _resolve_dictionary(aruco: Any, dictionary_name: str = DEFAULT_DICTIONARY_NAME) -> Any:
    if not hasattr(aruco, dictionary_name):
        raise RuntimeError(f"OpenCV aruco module does not support {dictionary_name}")
    dict_id = getattr(aruco, dictionary_name)
    if hasattr(aruco, "getPredefinedDictionary"):
        return aruco.getPredefinedDictionary(dict_id)
    if hasattr(aruco, "Dictionary_get"):
        return aruco.Dictionary_get(dict_id)
    raise RuntimeError("Unsupported cv2.aruco dictionary API")


def _create_detector_parameters(aruco: Any) -> Any:
    if hasattr(aruco, "DetectorParameters"):
        return aruco.DetectorParameters()
    if hasattr(aruco, "DetectorParameters_create"):
        return aruco.DetectorParameters_create()
    raise RuntimeError("Unsupported cv2.aruco DetectorParameters API")


class AprilTagDetector:
    """Detect AprilTag 36h11 markers in BGR, grayscale, or JPEG/PNG-encoded frames."""

    def __init__(
        self,
        dictionary_name: str = DEFAULT_DICTIONARY_NAME,
        *,
        cv2_module: Optional[Any] = None,
    ) -> None:
        self.dictionary_name = dictionary_name
        self._cv2 = cv2_module if cv2_module is not None else _import_cv2()
        aruco = getattr(self._cv2, "aruco", None)
        if aruco is None:
            raise RuntimeError(
                "cv2.aruco is unavailable; install opencv-contrib-python or OpenCV built with aruco"
            )
        self._aruco = aruco
        self._dictionary = _resolve_dictionary(aruco, dictionary_name)
        self._parameters = _create_detector_parameters(aruco)
        if hasattr(aruco, "ArucoDetector"):
            self._detector = aruco.ArucoDetector(self._dictionary, self._parameters)
            self.api_mode = "aruco_detector"
        elif hasattr(aruco, "detectMarkers"):
            self._detector = None
            self.api_mode = "legacy_detect_markers"
        else:
            raise RuntimeError("Neither cv2.aruco.ArucoDetector nor cv2.aruco.detectMarkers is available")

    @staticmethod
    def is_available(dictionary_name: str = DEFAULT_DICTIONARY_NAME) -> bool:
        """Return True if cv2 and cv2.aruco with the requested dictionary are importable."""
        try:
            cv2 = _import_cv2()
            aruco = getattr(cv2, "aruco", None)
            return aruco is not None and hasattr(aruco, dictionary_name)
        except Exception:
            return False

    def _prepare_gray_frame(self, frame: Any) -> Tuple[Any, int, int]:
        if isinstance(frame, (bytes, bytearray, memoryview)):
            try:
                import numpy as np  # type: ignore
            except Exception as exc:  # pragma: no cover
                raise RuntimeError("numpy is required to decode image bytes") from exc
            buf = np.frombuffer(bytes(frame), dtype=np.uint8)
            decoded = self._cv2.imdecode(buf, getattr(self._cv2, "IMREAD_GRAYSCALE", 0))
            if decoded is None:
                raise ValueError("Unable to decode frame bytes into an image")
            frame = decoded

        shape = getattr(frame, "shape", None)
        if shape is None or len(shape) < 2:
            raise ValueError("Frame must be a 2D/3D image array or encoded image bytes")

        height, width = int(shape[0]), int(shape[1])
        if height <= 0 or width <= 0:
            raise ValueError("Frame dimensions must be positive")

        if len(shape) == 3 and shape[2] >= 3 and hasattr(self._cv2, "cvtColor"):
            code = getattr(self._cv2, "COLOR_BGR2GRAY", 6)
            gray = self._cv2.cvtColor(frame, code)
        else:
            gray = frame
        return gray, width, height

    def _detect_raw(self, gray: Any) -> Tuple[Sequence[Any], Any]:
        if self._detector is not None:
            corners, ids, _rejected = self._detector.detectMarkers(gray)
        else:
            corners, ids, _rejected = self._aruco.detectMarkers(
                gray, self._dictionary, parameters=self._parameters
            )
        return corners, ids

    def detect(self, frame: Any) -> list[TagDetection]:
        """Detect all AprilTag markers in ``frame``, sorted largest-first."""
        gray, frame_width, _frame_height = self._prepare_gray_frame(frame)
        corners_list, ids = self._detect_raw(gray)
        if ids is None or len(ids) == 0:
            return []

        half_w = frame_width / 2.0
        detections: list[TagDetection] = []
        for raw_corners, raw_id in zip(corners_list, ids):
            pts = raw_corners[0] if len(raw_corners) == 1 else raw_corners
            corner_tuples = tuple((float(pt[0]), float(pt[1])) for pt in pts)
            if not corner_tuples:
                continue
            xs = [pt[0] for pt in corner_tuples]
            ys = [pt[1] for pt in corner_tuples]
            center_x = sum(xs) / len(xs)
            center_y = sum(ys) / len(ys)
            norm_x = max(-1.0, min(1.0, (center_x - half_w) / half_w))
            width_px = max(xs) - min(xs)
            height_px = max(ys) - min(ys)
            tag_id = int(raw_id[0]) if hasattr(raw_id, "__len__") else int(raw_id)
            detections.append(
                TagDetection(
                    tag_id=tag_id,
                    center_x=round(center_x, 3),
                    center_y=round(center_y, 3),
                    norm_x=round(norm_x, 4),
                    width_px=round(width_px, 3),
                    height_px=round(height_px, 3),
                    corners=corner_tuples,
                )
            )

        detections.sort(key=lambda d: (-d.area_px, d.tag_id))
        return detections

    def generate_tag_image(self, tag_id: int, side_px: int = 200, border_px: int = 40) -> Any:
        """Render a synthetic tag36h11 marker with white quiet-zone border (for testing/printing)."""
        if side_px < 16 or border_px < 0:
            raise ValueError("side_px must be >= 16 and border_px >= 0")
        if hasattr(self._aruco, "generateImageMarker"):
            marker = self._aruco.generateImageMarker(self._dictionary, int(tag_id), int(side_px))
        elif hasattr(self._aruco, "drawMarker"):
            marker = self._aruco.drawMarker(self._dictionary, int(tag_id), int(side_px))
        else:
            raise RuntimeError("cv2.aruco marker generation API is unavailable")
        if border_px == 0:
            return marker
        border_const = getattr(self._cv2, "BORDER_CONSTANT", 0)
        return self._cv2.copyMakeBorder(
            marker,
            border_px,
            border_px,
            border_px,
            border_px,
            border_const,
            value=255,
        )
