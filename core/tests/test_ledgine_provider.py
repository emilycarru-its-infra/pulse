import pytest

from pulse_core.inventory import PROVIDERS, LedgineProvider


def row(n, **over):
    base = {
        "id": f"00000000-0000-0000-0000-{n:012d}",
        "asset_tag": f"A{n}",
        "serial": f"S{n}",
        "name": f"Seat {n}",
        "hostname": f"lab-mac-{n:02d}",
        "class_name": "Desktop",
        "status_stage": "in_use",
        "platform": "Macintosh",
        "location": "A1100",
        "fleet": "Open Mac Lab",
        "catalog": "Curriculum",
        "references": {"intune": "ABC-1", "entra": "DEF-2"},
    }
    base.update(over)
    return base


def fetcher(rows, total=None, header=True):
    calls = []

    def fetch(url, headers):
        calls.append((url, headers))
        start = int(url.split("offset=")[1].split("&")[0])
        limit = int(url.split("limit=")[1].split("&")[0])
        return rows[start : start + limit], (len(rows) if total is None else total) if header else None

    fetch.calls = calls
    return fetch


def provider(rows, **kw):
    fetch = kw.pop("fetch", None) or fetcher(rows)
    return LedgineProvider("https://ledgine.example/api/v1/", "tok", fetch=fetch, **kw)


def test_registered_under_its_name():
    assert PROVIDERS["ledgine"] is LedgineProvider


def test_pages_and_maps_a_device():
    p = provider([row(n) for n in range(1, 8)], page_size=3, device_id_fields=["Intune ID", "Entra ID"])
    devices = list(p.devices())
    assert len(devices) == 7
    assert [c[0].split("offset=")[1].split("&")[0] for c in p.fetch.calls] == ["0", "3", "6"]
    first = p.fetch.calls[0]
    assert first[0].startswith("https://ledgine.example/api/v1/items/feed?")
    assert "domain=its" in first[0] and "deleted=exclude" in first[0]
    assert first[1]["Authorization"] == "Bearer tok"
    d = devices[0]
    assert (d.hostname, d.platform, d.category, d.location, d.group, d.catalog) == (
        "LAB-MAC-01", "mac", "Desktop", "A1100", "Open Mac Lab", "Curriculum")
    assert d.deployed and d.device_ids == ("abc-1", "def-2") and d.name == "Seat 1"


def test_leaves_out_no_hostname_and_retired():
    rows = [row(1), row(2, hostname=""), row(3, status_stage="retired"), row(4, status_stage="in_stock")]
    got = {d.hostname: d for d in provider(rows).devices()}
    assert set(got) == {"LAB-MAC-01", "LAB-MAC-04"}
    assert got["LAB-MAC-04"].deployed is False


def test_a_checked_out_device_is_deployed_whatever_its_status():
    rows = [
        row(1, status_stage="in_stock", checked_out=True),
        row(2, status_stage="in_stock", checked_out=False),
        row(3, status_stage="in_use", checked_out=False),
        row(4, status_stage="retired", checked_out=True),
    ]
    got = {d.hostname: d.deployed for d in provider(rows).devices()}
    assert got == {"LAB-MAC-01": True, "LAB-MAC-02": False, "LAB-MAC-03": True}


def test_the_status_group_decides_what_has_left_service():
    rows = [
        row(1, status_group="Storage", status_stage="in_stock", checked_out=True),
        row(2, status_group="Archived", status_stage="lost", checked_out=True),
        row(3, status_group="Processing", status_stage="disposed", checked_out=True),
        row(4, status_group="Missing", status_stage="lost", checked_out=True),
        row(5, status_group="Active", status_stage="in_stock", checked_out=True),
        row(6, status_group=None, status_stage="disposed", checked_out=True),
    ]
    assert {d.hostname for d in provider(rows).devices()} == {"LAB-MAC-03", "LAB-MAC-04", "LAB-MAC-05"}


def test_the_snipeit_field_options_are_accepted_and_ignored():
    p = provider([row(1)], hostname_field="Hostname", platform_field="Platform",
                 group_field="Fleet", catalog_field="Catalog", device_id_fields=["Entra ID"])
    assert list(p.devices())[0].device_ids == ("def-2",)


def test_a_short_read_is_an_error():
    p = provider([], fetch=fetcher([row(1), row(2)], total=5))
    with pytest.raises(RuntimeError):
        list(p.devices())


def test_without_a_total_it_stops_on_a_short_page():
    p = provider([row(n) for n in range(1, 5)], page_size=3, fetch=fetcher([row(n) for n in range(1, 5)], header=False))
    assert len(list(p.devices())) == 4
