"""串口会话录制与回放。"""

import json
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class RecordedFrame:
    elapsed: float
    direction: str
    raw_hex: str
    timestamp: str = ""

    @property
    def raw_data(self) -> bytes:
        return bytes.fromhex(self.raw_hex)


@dataclass
class SessionRecording:
    frames: list[RecordedFrame] = field(default_factory=list)
    max_frames: int = 100000
    _started_at: float | None = field(default=None, init=False, repr=False)
    _lock: threading.RLock = field(default_factory=threading.RLock, init=False, repr=False)

    @property
    def enabled(self) -> bool:
        with self._lock:
            return self._started_at is not None

    @property
    def duration(self) -> float:
        with self._lock:
            return self.frames[-1].elapsed if self.frames else 0.0

    def start(self):
        with self._lock:
            if self._started_at is None:
                self.frames.clear()
                self._started_at = time.monotonic()

    def stop(self):
        with self._lock:
            self._started_at = None

    def clear(self):
        with self._lock:
            self.frames.clear()
            self._started_at = None

    def replace_frames(self, frames: list[RecordedFrame]):
        with self._lock:
            self.frames = list(frames)
            self._started_at = None

    def snapshot(self) -> list[RecordedFrame]:
        with self._lock:
            return list(self.frames)

    def record(self, data: bytes, direction: str):
        if direction not in {"RX", "TX"}:
            raise ValueError("direction must be RX or TX")
        from datetime import datetime

        with self._lock:
            started_at = self._started_at
            if started_at is None:
                return
            elapsed = time.monotonic() - started_at
            self.frames.append(
                RecordedFrame(
                    elapsed=elapsed,
                    direction=direction,
                    raw_hex=data.hex(" ").upper(),
                    timestamp=datetime.now().isoformat(timespec="milliseconds"),
                )
            )
            if len(self.frames) > self.max_frames:
                del self.frames[: len(self.frames) - self.max_frames]

    def save(self, filepath: str | Path):
        with self._lock:
            frames = list(self.frames)
            duration = frames[-1].elapsed if frames else 0.0
        payload = {
            "version": 1,
            "duration": duration,
            "record_count": len(frames),
            "frames": [
                {
                    "elapsed": frame.elapsed,
                    "timestamp": frame.timestamp,
                    "direction": frame.direction,
                    "raw_hex": frame.raw_hex,
                }
                for frame in frames
            ],
        }
        Path(filepath).write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    @classmethod
    def load(cls, filepath: str | Path) -> "SessionRecording":
        payload = json.loads(Path(filepath).read_text(encoding="utf-8"))
        if payload.get("version") != 1 or not isinstance(payload.get("frames"), list):
            raise ValueError("不支持的录制文件格式")
        frames = []
        for item in payload["frames"]:
            frame = RecordedFrame(
                elapsed=float(item["elapsed"]),
                direction=item["direction"],
                raw_hex=item["raw_hex"],
                timestamp=item.get("timestamp", ""),
            )
            if frame.elapsed < 0 or frame.direction not in {"RX", "TX"}:
                raise ValueError("录制文件包含无效帧")
            bytes.fromhex(frame.raw_hex)
            frames.append(frame)
        frames.sort(key=lambda frame: frame.elapsed)
        return cls(frames=frames)
