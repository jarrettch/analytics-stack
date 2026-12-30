"""Frame access for OBS recordings."""

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np


@dataclass(frozen=True)
class VideoInfo:
    path: Path
    width: int
    height: int
    fps: float
    frame_count: int

    @property
    def duration(self) -> float:
        return self.frame_count / self.fps if self.fps else 0.0


class Video:
    def __init__(self, path: str | Path):
        self.path = Path(path).expanduser()
        self._cap = cv2.VideoCapture(str(self.path))
        if not self._cap.isOpened():
            raise FileNotFoundError(f"cannot open video {self.path}")
        self.info = VideoInfo(
            path=self.path,
            width=int(self._cap.get(cv2.CAP_PROP_FRAME_WIDTH)),
            height=int(self._cap.get(cv2.CAP_PROP_FRAME_HEIGHT)),
            fps=self._cap.get(cv2.CAP_PROP_FPS),
            frame_count=int(self._cap.get(cv2.CAP_PROP_FRAME_COUNT)),
        )

    def frame_at(self, seconds: float) -> np.ndarray:
        self._cap.set(cv2.CAP_PROP_POS_FRAMES, round(seconds * self.info.fps))
        ok, frame = self._cap.read()
        if not ok:
            raise ValueError(f"no frame at {seconds}s in {self.path} ({self.info.duration:.1f}s long)")
        return frame

    def frames(self, start: float = 0.0, step: int = 1) -> Iterator[tuple[float, np.ndarray]]:
        """Yield (timestamp_seconds, frame) for every `step`-th frame from `start`.

        Timestamps come from the stream, not index / fps, so they stay aligned
        with OBS chapter markers if frames were dropped.
        """
        first = round(start * self.info.fps)
        self._cap.set(cv2.CAP_PROP_POS_FRAMES, first)
        index = first
        while self._cap.grab():  # grab() skips colour conversion for frames we don't use
            if (index - first) % step == 0:
                ok, frame = self._cap.retrieve()
                if not ok:
                    return
                msec = self._cap.get(cv2.CAP_PROP_POS_MSEC)
                yield (msec / 1000.0 if msec > 0 or index == 0 else index / self.info.fps), frame
            index += 1

    def close(self) -> None:
        self._cap.release()

    def __enter__(self) -> "Video":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()
