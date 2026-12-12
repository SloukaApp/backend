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


class StatsSummary(CurrentStreak):
    best_streak: int
    reviews_this_week: int
    reviews_this_month: int
