from datetime import date

from pydantic import BaseModel, Field


class CurrentStreakResponse(BaseModel):
    current_streak: int = Field(
        ge=0, description="Consecutive active days ending today or yesterday"
    )
    active_today: bool = Field(description="At least one review was accepted today")
    today: date
    timezone: str = Field(description="Current profile IANA zone, defaulting to UTC")


class ActivityCalendarResponse(BaseModel):
    year: int = Field(ge=1, le=9999)
    month: int = Field(ge=1, le=12)
    today: date = Field(description="Current local date, independent of the selected month")
    timezone: str = Field(description="Current profile IANA zone, defaulting to UTC")
    active_dates: list[date] = Field(description="Distinct active dates in ascending order")


class StatsSummaryResponse(CurrentStreakResponse):
    best_streak: int = Field(
        ge=0, description="Longest run of active local days, including the current run"
    )
    reviews_this_week: int = Field(
        ge=0, description="Answers accepted since local Monday, inclusive"
    )
    reviews_this_month: int = Field(
        ge=0, description="Answers accepted since the first day of the local month, inclusive"
    )
