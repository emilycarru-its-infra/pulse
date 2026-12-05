"""Qualified queue identities never pick a physical printer by catalog order."""

from datetime import datetime, timezone

from pulse_printers import live

NOW = datetime(2026, 1, 5, tzinfo=timezone.utc)


def catalog(*printers):
    return {"printers": [{"id": key, "queues": routes} for key, routes in printers]}


def record(store, matcher, *routes):
    entries = [
        {
            "print_queue": route,
            "state": state,
            "detail": None,
            "held_jobs": 1,
            "jobs_today": None,
            "pages_today": None,
            "checked_at": "2026-01-05T00:00:00Z",
        }
        for route, state in routes
    ]
    return live.record_push(store, matcher, entries)


def test_equal_queue_names_on_distinct_servers_match_distinct_printers():
    matcher = live.Matcher(catalog(("a", [r"print-a\Colour"]), ("b", [r"print-b\Colour"])))
    assert matcher.match(r"PRINT-A\colour") == "a"
    assert matcher.match("lpd://PRINT-B/Colour") == "b"
    assert matcher.match("Colour") is None
    assert matcher.match(r"print-c\Colour") is None


def test_qualified_conflict_cannot_fall_back_to_a_unique_queue_name():
    matcher = live.Matcher(catalog(("a", [r"print-a\Colour"])))
    assert matcher.match(r"print-b\Colour") is None
    assert matcher.match("Colour") == "a"


def test_legacy_queue_only_matching_requires_one_physical_printer():
    unique = live.Matcher(catalog(("a", ["Colour"])))
    assert unique.match(r"print-a\Colour") == "a"
    ambiguous = live.Matcher(catalog(("a", ["Colour"]), ("b", ["Colour"])))
    assert ambiguous.match(r"print-a\Colour") is None


def test_ambiguous_events_are_counted_without_updating_inventory_health():
    matcher = live.Matcher(catalog(("a", [r"print-a\Shared"]), ("b", [r"print-a\Shared"])))
    store = live.MemoryStore()
    result = record(store, matcher, (r"print-a\Shared", "offline"), ("Shared", "ready"))
    assert result == {"matched": 0, "unmatched": 2, "ambiguous": 2, "printers": 0}
    assert store.rows() == {}


def test_one_printers_equal_queue_names_on_different_servers_remain_separate():
    matcher = live.Matcher(catalog(("a", [r"print-a\Colour", r"print-b\Colour"])))
    store = live.MemoryStore()
    result = record(store, matcher, (r"print-a\Colour", "offline"), (r"print-b\Colour", "ready"))
    assert result["matched"] == 2
    assert set(store.rows()["a"]) == {r"print-a\colour", r"print-b\colour"}
    status = live.LiveSource(store)({"id": "a"}, NOW)
    assert status["state"] == "offline" and status["queue"] == 2


def test_queue_urls_and_unc_names_have_the_same_qualified_identity():
    matcher = live.Matcher(catalog(("a", ["lpd://print-a/Shared%20Queue"])))
    assert matcher.match(r"\\PRINT-A\Shared Queue") == "a"
    assert matcher.match("lpd://print-a/Shared%20Queue") == "a"
    assert matcher.match("lpd://print-b/Shared%20Queue") is None


def test_exact_routes_take_precedence_over_legacy_names():
    matcher = live.Matcher(catalog(("a", [r"print-a\Colour"]), ("b", ["Colour"])))
    assert matcher.match(r"print-a\Colour") == "a"
    assert matcher.match("Colour") is None
    assert matcher.match(r"print-b\Colour") is None


def test_multiple_routes_for_one_printer_are_not_an_ambiguity():
    matcher = live.Matcher(catalog(("a", [r"print-a\Colour", r"print-b\Colour", "Colour"])))
    assert matcher.match("Colour") == "a"


def test_url_credentials_and_incomplete_routes_do_not_match():
    matcher = live.Matcher(catalog(("a", ["Colour"])))
    for value in ("lpd://user:password@print-a/Colour", "lpd:///Colour", "print-a\\", "\\"):
        assert matcher.match(value) is None
