import io
import json
import sys
import zipfile
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
pytest.importorskip("azure.functions")
from services.outages import read_outages, visible_outages  # noqa: E402
from services.source import Source  # noqa: E402
from services.workbook import banners, services  # noqa: E402

M = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
CONFIG = {
    "tenant": "t", "drive": "b!d", "item": "i",
    "columns": {"area": "Area", "name": "Service", "about": "Systems", "status": "Status"},
    "cacheSeconds": 60,
    "exclude": ["Back office"],
    "icons": {"files": "folder"},
    "statuses": [{"label": "Fully operational", "level": "ok", "aliases": ["Operational"], "about": "Works"},
                 {"label": "Offline", "level": "bad"}],
}
HEADER = ["Area", "Service", "Systems", "Owner", "Status"]


def book(table, sheet="A"):
    strings, body = [], ""
    for r, row in enumerate(table, 1):
        if row is None:
            continue
        body += f'<row r="{r}">'
        for c, value in enumerate(row):
            if value:
                strings.append(value)
                body += f'<c r="{chr(65 + c)}{r}" t="s"><v>{len(strings) - 1}</v></c>'
        body += "</row>"
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("xl/workbook.xml", f'<workbook {M} xmlns:r="{R}"><sheets><sheet name="{sheet}" r:id="r1"/></sheets></workbook>')
        z.writestr("xl/_rels/workbook.xml.rels", '<Relationships><Relationship Id="r1" Target="worksheets/sheet1.xml"/></Relationships>')
        z.writestr("xl/sharedStrings.xml", f"<sst {M}>" + "".join(f"<si><t>{s}</t></si>" for s in strings) + "</sst>")
        z.writestr("xl/worksheets/sheet1.xml", f"<worksheet {M}><sheetData>{body}</sheetData></worksheet>")
    return out.getvalue()


SHEET = book([HEADER,
              ["Files", "Cloud storage", "Drive", "Pat Owner", " operational "],
              ["Network", "Wi-Fi", "To be confirmed", "Pat Owner", ""],
              ["Files ", "Archive", "", "", "OFFLINE"],
              ["Network", "VPN", "", "", "Back Monday"],
              ["Network", "Back office", "", "", "Offline"]])


def test_groups_keep_sheet_order_and_match_statuses():
    files, network = services(SHEET, CONFIG)
    assert [s["name"] for s in files["services"]] == ["Cloud storage", "Archive"]
    assert files["services"][0]["status"] == {"label": "Fully operational", "level": "ok"}
    assert files["services"][1]["status"]["level"] == "bad"
    assert [s["name"] for s in network["services"]] == ["Wi-Fi", "VPN"]
    assert files["icon"] == "folder" and "icon" not in network


def test_blank_and_unknown_statuses_are_never_healthy():
    wifi, vpn = services(SHEET, CONFIG)[1]["services"]
    assert wifi == {"name": "Wi-Fi", "status": {"label": "Not set", "level": "idle"}}
    assert vpn["status"] == {"label": "Back Monday", "level": "idle"}


def test_other_columns_and_excluded_services_stay_private():
    text = json.dumps(services(SHEET, CONFIG))
    assert "Pat Owner" not in text and "Back office" not in text


def test_a_moved_column_is_found_and_a_missing_one_is_an_error():
    moved = book([["Status", "Service", "Area"], ["Offline", "Mail", "Talk"]])
    assert services(moved, CONFIG)[0]["services"][0]["status"]["level"] == "bad"
    with pytest.raises(ValueError, match="Status"):
        services(book([["Area", "Service"], ["a", "b"]]), CONFIG)


def test_upcoming_statuses_show_once_one_is_filled_in():
    config = {**CONFIG, "columns": {**CONFIG["columns"], "upcoming": "Upcoming", "details": "Details"}}
    head = ["Area", "Service", "Status", "Upcoming", "Details"]
    mail, wiki = services(book([head, ["Talk", "Mail", "Operational", "offline", "Until Monday"],
                                ["Talk", "Wiki", "Operational", "", ""]]),
                          config)[0]["services"]
    assert mail["status"]["level"] == "ok" and mail["upcoming"] == {"label": "Offline", "level": "bad",
                                                                         "details": "Until Monday"}
    assert wiki["upcoming"] == {"label": "To be confirmed", "level": "idle"}
    # Nothing to show: an empty column, no such column, or only a service the page leaves out.
    for rest in (["Talk", "Mail", "Operational", ""], ["Talk", "Mail", "Operational", "TBD", "Until Monday"]):
        table = [head, rest, ["Talk", "Back office", "Operational", "Offline"]]
        assert "upcoming" not in services(book(table), config)[0]["services"][0]
    assert "upcoming" not in json.dumps(services(SHEET, config))


def test_banners_use_independent_fixed_cells():
    config = {**CONFIG, "banner": "Notes"}
    table = [["Notice"], ["Closed for the break"], ["Scope"], ["Digital services only"]]
    assert banners(book(table, "Notes"), config) == {
        "banner": "Closed for the break", "scopeNote": "Digital services only"
    }
    assert banners(book(table[:2], "Notes"), config) == {"banner": "Closed for the break"}
    table[1] = None
    assert banners(book(table, "Notes"), config) == {"scopeNote": "Digital services only"}
    assert banners(book([["Notice"]], "Notes"), config) == {}
    assert banners(SHEET, config) == {} and banners(SHEET, CONFIG) == {}


def test_outages_change_from_scheduled_to_active_and_expire():
    zone = ZoneInfo("America/Vancouver")
    table = [
        ["Title", "Start", "End", "Affected services", "Details", "More info link"],
        ["Network work", "2026-12-18T18:00", "2026-12-18T20:00", "Wi-Fi", "Brief interruptions",
         "https://example.org/notice"],
        ["All-day work", "46375", "46375", "", "", "javascript:alert(1)"],
        ["Incomplete", "", "2026-12-20"],
        ["Backwards", "2026-12-21", "2026-12-20"],
        ["No dates", "", ""],
    ]
    notices = read_outages(book(table, "Outages"), "Outages", zone)
    assert len(notices) == 2
    timed = next(outage.notice for outage in notices if outage.notice["title"] == "Network work")
    assert timed["affected"] == "Wi-Fi" and timed["link"] == "https://example.org/notice"
    date_only = next(outage.notice for outage in notices if outage.notice["title"] == "All-day work")
    assert date_only["startDateOnly"] and date_only["endDateOnly"] and "link" not in date_only
    before = visible_outages(notices, datetime(2026, 12, 18, 17, 59, tzinfo=zone))
    running = visible_outages(notices, datetime(2026, 12, 18, 18, tzinfo=zone))
    after = visible_outages(notices, datetime(2026, 12, 18, 20, tzinfo=zone))
    assert next(row for row in before if row["title"] == "Network work")["active"] is False
    assert next(row for row in running if row["title"] == "Network work")["active"] is True
    assert all(row["title"] != "Network work" for row in after)
    assert read_outages(SHEET, "Outages", zone) == []


def test_date_only_outage_end_includes_the_entire_last_day():
    zone = ZoneInfo("America/Vancouver")
    table = [["Title", "Start", "End"], ["Weekend work", "2026-12-18", "2026-12-20"]]
    notices = read_outages(book(table, "Outages"), "Outages", zone)
    assert visible_outages(notices, datetime(2026, 12, 20, 23, 59, tzinfo=zone))[0]["active"]
    assert visible_outages(notices, datetime(2026, 12, 21, tzinfo=zone)) == []


@pytest.mark.parametrize("end", ["2026-12-21", "2026-12-21T22:00"])
def test_daily_outage_uses_one_notice_with_separate_evening_windows(end):
    zone = ZoneInfo("America/Vancouver")
    table = [
        ["Title", "Start", "End", "Repeat daily"],
        ["Network work", "2026-12-18T18:00", end, "Yes"],
    ]
    notices = read_outages(book(table, "Outages"), "Outages", zone)
    for day, hour, active in [
        (17, 20, False), (18, 17, False), (18, 18, True), (19, 0, False),
        (19, 18, True), (19, 22, len(end) == 10), (21, 17, False), (21, 18, True),
    ]:
        notice, = visible_outages(notices, datetime(2026, 12, day, hour, tzinfo=zone))
        assert notice["repeatDaily"] and notice["active"] is active

    after = datetime(2026, 12, 22, tzinfo=zone) if len(end) == 10 else datetime.fromisoformat(end).replace(tzinfo=zone)
    assert visible_outages(notices, after) == []


def test_resolved_outage_remains_visible_until_its_publication_date():
    zone = ZoneInfo("America/Vancouver")
    table = [
        ["Title", "Start", "End", "Show resolved until"],
        ["Completed work", "2026-12-18T12:30", "2026-12-18T13:26", "2026-12-18"],
    ]
    notices = read_outages(book(table, "Outages"), "Outages", zone)
    active, = visible_outages(notices, datetime(2026, 12, 18, 13, tzinfo=zone))
    assert active["active"] and "resolved" not in active
    resolved, = visible_outages(notices, datetime(2026, 12, 18, 13, 26, tzinfo=zone))
    assert resolved["resolved"] and not resolved["active"]
    assert resolved["end"] == "2026-12-18T13:26:00-07:00"
    assert visible_outages(notices, datetime(2026, 12, 19, tzinfo=zone)) == []


class Graph:
    def __init__(self):
        self.calls, self.tag, self.down = [], "1", False

    def __call__(self, request):
        self.calls.append(request)
        if self.down:
            raise OSError("no network")
        if "oauth2" in request.full_url:
            return b'{"access_token": "T", "expires_in": 3600}'
        if "graph.microsoft.com" in request.full_url:
            return json.dumps({"cTag": self.tag, "lastModifiedDateTime": "2030-01-01T00:00:00Z",
                               "@microsoft.graph.downloadUrl": "https://files.example/x"}).encode()
        assert not request.has_header("Authorization")
        return SHEET


def test_source_caches_rereads_on_change_and_keeps_the_last_good_copy(monkeypatch):
    monkeypatch.setenv("AZURE_CLIENT_ID", "c")
    monkeypatch.setenv("AZURE_CLIENT_SECRET", "s")
    graph, now = Graph(), [1000.0]
    source = Source(CONFIG, fetch=graph, clock=lambda: now[0])
    assert source.read()["stale"] is False
    assert len(graph.calls) == 3
    source.read()
    assert len(graph.calls) == 3
    now[0] += 61
    source.read()
    assert len(graph.calls) == 4  # unchanged: metadata only
    now[0] += 61
    graph.tag = "2"
    source.read()
    assert len(graph.calls) == 6
    graph.down = True
    now[0] += 700
    answer = source.read()
    assert answer["stale"] is True and answer["groups"]


def test_upcoming_statuses_retire_at_the_configured_time(monkeypatch):
    monkeypatch.setenv("AZURE_CLIENT_ID", "id")
    monkeypatch.setenv("AZURE_CLIENT_SECRET", "secret")
    config = {**CONFIG, "columns": {**CONFIG["columns"], "upcoming": "Upcoming"},
              "upcomingUntil": "2030-01-01T00:00:00-08:00"}
    data = book([["Area", "Service", "Status", "Upcoming"], ["Talk", "Mail", "Operational", "Offline"]])

    def fetch(request):
        if "oauth2" in request.full_url:
            return b'{"access_token": "x"}'
        if "/items/" in request.full_url:
            return b'{"cTag": "1", "@microsoft.graph.downloadUrl": "https://files.example/x"}'
        return data

    start = datetime.fromisoformat(config["upcomingUntil"]).timestamp()
    now = [start - 1]
    source = Source(config, fetch=fetch, clock=lambda: now[0])
    assert source.read()["groups"][0]["services"][0]["upcoming"]["label"] == "Offline"
    now[0] = start
    assert source.read()["groups"][0]["services"] == [
        {"name": "Mail", "status": {"label": "Fully operational", "level": "ok"}}]


def test_source_with_nothing_to_show_fails(monkeypatch):
    monkeypatch.setenv("AZURE_CLIENT_ID", "c")
    monkeypatch.setenv("AZURE_CLIENT_SECRET", "s")
    graph = Graph()
    graph.down = True
    with pytest.raises(OSError):
        Source(CONFIG, fetch=graph).read()
