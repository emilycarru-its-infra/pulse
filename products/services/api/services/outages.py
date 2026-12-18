"""Parse and classify the manually maintained service outage schedule."""

from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from .workbook import rows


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


def read_outages(data: bytes, sheet: str, zone: ZoneInfo) -> list[tuple[datetime, datetime, dict]]:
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
        notices.append((start, cutoff, notice))
    return sorted(notices, key=lambda entry: entry[0].astimezone(timezone.utc))


def visible_outages(notices: list[tuple[datetime, datetime, dict]], now: datetime) -> list[dict]:
    now = now.astimezone(timezone.utc)
    visible = []
    for start, cutoff, notice in notices:
        if now >= cutoff:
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
