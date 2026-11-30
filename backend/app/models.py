from dataclasses import dataclass


@dataclass
class Word:
    start: float
    end: float
    text: str


@dataclass
class Moment:
    start: float
    end: float
    score: float
    text: str
    title: str
    caption: str | None = None  # set when an AI picked the moment

    @property
    def duration(self) -> float:
        return self.end - self.start
