from __future__ import annotations
from dataclasses import dataclass, field
from datetime import time

@dataclass
class Weights:
    attendees: float = 1.0
    keyword_boost: float = 1.0
    long_penalty: float = 0.5   # je länger, desto weniger verschiebbar
    external_lock: bool = True  # Events mit >1 Teilnehmern locken
    lock_keywords: tuple[str, ...] = ("fix", "deadline", "arzt", "flug")

@dataclass
class WorkSchedule:
    start: time = time(9, 0)
    end:   time = time(17, 0)

@dataclass
class FocusBlockConfig:
    summary: str
    color_id: str | None
    duration_min: int
    min_block_min: int = 30
    daily_max_blocks: int = 1
    preferred_windows: list[tuple[time, time]] = field(default_factory=list)
    # Beispiele preferred_windows: [(time(9,0), time(12,0))] für Vormittag
