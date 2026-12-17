from datetime import UTC, datetime, timedelta

from pulse_websites import plugin_observations as plugins
from pulse_websites.service import WebsitesService


def inventory(name, version, collected, **fields):
    return {
        "name": name,
        "is_live": name == "live",
        "status": "complete",
        "collected_at": collected.isoformat(),
        "plugins": [{"slug": "sample-forms", "version": version, "private_note": "discard"}],
        **fields,
    }


def test_runtime_inventory_merges_by_environment_without_resetting_newer_evidence():
    now = datetime.now(UTC)
    morning = now - timedelta(hours=5)
    midday = now - timedelta(minutes=30)
    fresh = inventory("live", "2", midday)
    failed = inventory("live", "missing", now, status="incomplete")
    old = inventory("live", "1", morning)
    staging = inventory("staging", "3", morning)
    store = plugins.Store()
    for item in (fresh, failed, old):
        [(site_id, value, data)] = plugins.parse(
            {"observations": [{"site_id": "example", "environment": item}]}, now
        )
        assert site_id == "example"
        store.put("one", value, data)

    catalog = {"websites": [{"id": "one", "plugin_inventory": {"environments": [old, staging]}}]}

    def health(*_args):
        return {"state": "up"}

    [site] = WebsitesService(catalog, health, plugin_store=store).status(now)["websites"]
    [live, staging] = site["plugin_inventory"]["environments"]
    assert live["plugins"][0]["version"] == "2"
    assert "private_note" not in live["plugins"][0]
    assert staging["plugins"][0]["version"] == "3"
