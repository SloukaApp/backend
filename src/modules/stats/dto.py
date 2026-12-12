from datetime import date

from pydantic import BaseModel


class CurrentStreak(BaseModel):
    current_streak: int
    active_today: bool
    today: date
    timezone: str


class ActivityCalendar(BaseModel):
    year: int
    month: int
    today: date
    timezone: str
    active_dates: list[date]
