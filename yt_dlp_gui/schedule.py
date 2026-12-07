"""Calendar calculations for persisted download windows."""

from dataclasses import asdict, dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo


@dataclass(frozen=True)
class Schedule:
    enabled: bool = False
    start: str = '23:00'
    end: str = '06:00'
    daily: bool = True
    one_date: str = ''
    timezone: str = 'Asia/Kabul'
    paused_until: str = ''

    def __post_init__(self):
        for value in (self.start, self.end):
            parsed = time.fromisoformat(value)
            if parsed.second or parsed.microsecond or len(value) != 5:
                raise ValueError('Times must use HH:MM')
        if self.start == self.end:
            raise ValueError('Start and end must differ')
        ZoneInfo(self.timezone)
        if not self.daily:
            date.fromisoformat(self.one_date)
        if self.paused_until and datetime.fromisoformat(self.paused_until).tzinfo is None:
            raise ValueError('Pause timestamp must include a timezone')

    def to_dict(self):
        return asdict(self)

    def window_for(self, day):
        zone = ZoneInfo(self.timezone)
        start = datetime.combine(day, time.fromisoformat(self.start), zone)
        end = datetime.combine(day, time.fromisoformat(self.end), zone)
        if end <= start:
            end += timedelta(days=1)
        return start, end

    def local(self, now):
        if now.tzinfo is None:
            raise ValueError('The current time must include a timezone')
        return now.astimezone(ZoneInfo(self.timezone))

    def active_window(self, now):
        now = self.local(now)
        if not self.enabled:
            return None
        if self.paused_until and now < datetime.fromisoformat(self.paused_until):
            return None
        days = (now.date() - timedelta(days=1), now.date()) if self.daily else (date.fromisoformat(self.one_date),)
        for day in days:
            start, end = self.window_for(day)
            if start <= now < end:
                return start, end
        return None

    def next_window(self, now):
        now = self.local(now)
        if not self.enabled:
            return None
        active = self.active_window(now)
        if active:
            return active
        days = [now.date() + timedelta(days=i) for i in range(3)] if self.daily else [date.fromisoformat(self.one_date)]
        for day in days:
            window = self.window_for(day)
            if window[0] > now and (not self.paused_until or window[0] >= datetime.fromisoformat(self.paused_until)):
                return window
        return None

    def expired(self, now):
        return (self.enabled and not self.daily
                and self.local(now) >= self.window_for(date.fromisoformat(self.one_date))[1])
