"""Parse and classify the manually maintained service outage schedule."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from .workbook import rows


@dataclass(frozen=True)
class Outage:
    start: datetime
    cutoff: datetime
    notice: dict
    resolved_until: datetime | None


def _date(value: str, zone: ZoneInfo) -> tuple[datetime, bool]:
    try:
        serial = float(value)
    except ValueError:
        date = datetime.fromisoformat(value)
        date_only = len(value) == 10
    else:
        date = datetime(1899, 12, 30) + timedelta(days=serial)
        date_only = serial.is_integer()
    return date.replace(tzinfo=zone) if date.tzinfo is None else date, date_only


def read_outages(data: bytes, sheet: str, zone: ZoneInfo) -> list[Outage]:
    try:
        table = list(rows(data, sheet).values())
    except ValueError:
        return []
    if not table:
        return []
    columns = {value.casefold(): key for key, value in table[0].items()}
    if not {"title", "start", "end"}.issubset(columns):
        return []

    notices = []
    for row in table[1:]:
        title = row.get(columns["title"], "")
        if not title:
            continue
        try:
            start, start_date_only = _date(row.get(columns["start"], ""), zone)
            end, end_date_only = _date(row.get(columns["end"], ""), zone)
            cutoff = (end + timedelta(days=1) if end_date_only else end).astimezone(timezone.utc)
        except (ValueError, OverflowError):
            continue
        if cutoff <= start.astimezone(timezone.utc):
            continue
        repeat_daily = row.get(columns.get("repeat daily", ""), "").casefold() in {"yes", "true", "1"}
        if repeat_daily:
            start, end = start.astimezone(zone), end.astimezone(zone)
            if not end_date_only and end.time() <= start.time():
                continue
        notice = {
            "title": title[:160], "start": start.isoformat(), "end": end.isoformat(),
            "startDateOnly": start_date_only, "endDateOnly": end_date_only,
        }
        if repeat_daily:
            notice["repeatDaily"] = True
        for key, limit in (("details", 1000), ("affected services", 200)):
            text = row.get(columns.get(key, ""), "")
            if text:
                notice["affected" if key == "affected services" else key] = text[:limit]
        link = row.get(columns.get("more info link", ""), "")
        if link:
            try:
                parsed = urlsplit(link)
                if parsed.scheme == "https" and parsed.hostname and len(link) <= 2048:
                    notice["link"] = link
            except ValueError:
                pass
        resolved_until = None
        show_until = row.get(columns.get("show resolved until", ""), "")
        if show_until:
            try:
                until, date_only = _date(show_until, zone)
                resolved_until = (until + timedelta(days=1) if date_only else until).astimezone(timezone.utc)
            except (ValueError, OverflowError):
                pass
        notices.append(Outage(start, cutoff, notice, resolved_until))
    return sorted(notices, key=lambda outage: outage.start.astimezone(timezone.utc))


def visible_outages(notices: list[Outage], now: datetime) -> list[dict]:
    now = now.astimezone(timezone.utc)
    visible = []
    for outage in notices:
        start, cutoff, notice = outage.start, outage.cutoff, outage.notice
        if now >= cutoff:
            if outage.resolved_until and now < outage.resolved_until:
                visible.append(dict(notice, active=False, resolved=True))
            continue
        active = start.astimezone(timezone.utc) <= now
        if active and notice.get("repeatDaily"):
            local_day = now.astimezone(start.tzinfo).date()
            daily_start = datetime.combine(local_day, start.timetz()).astimezone(timezone.utc)
            active = daily_start <= now
            if not notice["endDateOnly"]:
                end_time = cutoff.astimezone(start.tzinfo).timetz()
                daily_end = datetime.combine(local_day, end_time).astimezone(timezone.utc)
                active = active and now < daily_end
        visible.append(dict(notice, active=active))
    return visible
