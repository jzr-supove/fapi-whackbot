"""Session statistics and the end-of-run report."""

from __future__ import annotations

import time
from dataclasses import dataclass, field


@dataclass
class GameRecord:
    clicks: int
    duration: float
    ended_by: str


@dataclass
class SessionStats:
    session_start: float = field(default_factory=time.time)
    games: list[GameRecord] = field(default_factory=list)
    frames: int = 0
    frame_time: float = 0.0  # grab + detect, summed over frames
    misses: int = 0          # bad potatoes recognised and left alone

    def add_game(self, clicks: int, duration: float, ended_by: str) -> None:
        self.games.append(GameRecord(clicks, duration, ended_by))

    def add_frame(self, elapsed: float) -> None:
        self.frames += 1
        self.frame_time += elapsed

    @property
    def games_played(self) -> int:
        return len(self.games)

    @property
    def total_clicks(self) -> int:
        return sum(g.clicks for g in self.games)

    @property
    def total_play_time(self) -> float:
        return sum(g.duration for g in self.games)

    @property
    def session_time(self) -> float:
        return time.time() - self.session_start

    @property
    def avg_frame_ms(self) -> float:
        return (self.frame_time / self.frames * 1000) if self.frames else 0.0

    @property
    def effective_fps(self) -> float:
        return (self.frames / self.frame_time) if self.frame_time else 0.0

    def report(self) -> str:
        games = max(1, self.games_played)
        play = max(1e-6, self.total_play_time)
        session = max(1e-6, self.session_time)
        endings: dict[str, int] = {}
        for g in self.games:
            endings[g.ended_by] = endings.get(g.ended_by, 0) + 1
        ending_line = ", ".join(f"{k}: {v}" for k, v in sorted(endings.items())) or "none"

        width = 62
        lines = [
            "=" * width,
            "FAPI-WHACK SESSION REPORT".center(width),
            "=" * width,
            "Session",
            f"  Games played .......... {self.games_played}",
            f"  Session duration ...... {session / 60:.1f} min",
            f"  Time in game .......... {self.total_play_time:.1f} s",
            f"  Round endings ......... {ending_line}",
            "",
            "Whacking",
            f"  Total clicks .......... {self.total_clicks}",
            f"  Clicks per game ....... {self.total_clicks / games:.1f}",
            f"  Clicks per second ..... {self.total_clicks / play:.2f}",
            f"  Games per hour ........ {self.games_played / (session / 3600):.1f}",
            "",
            "Detector",
            f"  Frames scanned ........ {self.frames}",
            f"  Avg grab + detect ..... {self.avg_frame_ms:.2f} ms",
            f"  Detector headroom ..... {self.effective_fps:.0f} fps",
            f"  Bad potatoes avoided .. {self.misses}",
            "=" * width,
        ]
        return "\n".join(lines)
