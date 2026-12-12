# Pulse core

The contract every Pulse product shares, and the Python package `pulse_core` that
implements the parts of it that are logic rather than data.

## Agent events

A ComputersPulse agent sends one JSON event to `POST /api/ingest` every 60 seconds
(`heartbeat`) and whenever something changes (`login`, `logout`, `lock`, `unlock`,
`boot`, `shutdown`, `sleep`, `wake`). The shape is [`contract/event.schema.json`](contract/event.schema.json);
[`contract/examples/heartbeat.json`](contract/examples/heartbeat.json) is a full example.

An event never carries a username or anything else about the person at the machine.
The schema rejects unknown fields, so adding one is a contract change, not a quiet extra.

## Seat states

`pulse_core.state.seat_state` turns a seat's last event into one of four states:

| State | When |
|---|---|
| `out_of_service` | The site config marks the seat out of service |
| `offline` | No event for 5 minutes, never seen, or the last event was `shutdown` |
| `available` | Nobody is signed in, no input for at least 15 minutes (locked sessions included), or the last event was `sleep` within 3 days |
| `in_use` | Someone is signed in with input in the last 15 minutes, including a brief lock |

Available means likely unattended; it does not guarantee that the previous session has
signed out. Offline and out-of-service take precedence over inactivity. The existing
`possibly_free` count field is retained as zero for compatibility.

## Space catalog

A product shows spaces (a lab, a row of open-access stations, a kiosk, a podium) and
the seats in each. The catalog is built, not hand-written:

- The **inventory system** supplies every device: hostname, asset tag, serial,
  platform, category, room and group.
- A **site config** (TOML, kept in the deploy repo) says which groups are shared spaces
  (`[auto.groups]`, one space per group and room) or lists spaces by hand (`[[spaces]]`),
  pins seat positions (`[positions]`) and marks seats out of service.
  [`contract/examples/site.toml`](contract/examples/site.toml) shows the hand-listed form.
- A **plan index** (`[plans] index`) lists the floors, each with a plan image, and every
  room's floor, label point and outline as fractions of the plan. `room_pattern` pulls the
  room code out of an inventory location, and `[plans.rooms]` adds rooms the index lacks.
  `[plans] positions` names the JSON file the seat editor saves; its positions win over
  `[positions]`, and any seat in neither is laid out in a grid inside its room.

Seats with no pinned position are laid out in a grid inside their room's outline, or under
the room's label when there is no outline. Every x and y in the catalog is in plan pixels.

Run the builder with a read-only inventory token in the environment:

```bash
PULSE_INVENTORY_TOKEN=... python -m pulse_core.catalog site.toml --out catalog.json
```

It writes the catalog, which follows [`contract/catalog.schema.json`](contract/catalog.schema.json),
and lists on stderr every seat the inventory has but the config has not placed, and
every placed seat the inventory no longer has. `--strict` turns either into a failure.

### Inventory providers

Providers live in `pulse_core/inventory/` and all return the same `Device` record, so
changing inventory systems means adding a provider and changing one line of the site
config. `snipeit` reads `/api/v1/hardware`; the custom-field names it reads for hostname,
platform and group are set under `[inventory.fields]`, and `device_id_fields` lists any that
hold the ids a device's certificates carry (an Intune or Entra device id). Those land in
the seat's `deviceIds`, which the ingest service uses to tie a certificate to a seat. Any inventory serving the same
API can use it unchanged.

`ledgine` reads Ledgine's flat item feed (`GET /items/feed`) with a bearer token. `url` is the API
origin, and `[inventory.fields]` takes `domain` (the Ledgine inventory domain, default `its`) and
`device_id_fields`, which names the management ids by their Ledgine source (`intune`, `entra`); the
Snipe-IT labels `Intune ID` and `Entra ID` are accepted for those two. Hostname, platform, fleet and
catalog are fields of the feed, so the Snipe-IT custom-field names are ignored.

## History export

Each product keeps every event it receives in an append-only table and serves it to the
data warehouse from `GET /api/export/events?since=<RFC 3339 time>`, as newline-delimited
JSON in the event shape plus a `receivedAt` field, oldest first. Callers authenticate with
an Entra token carrying the export role; there is no shared key. Pulse holds live state;
long-term history and reporting belong to the warehouse.

## Infrastructure

[`terraform/pulse-product`](terraform/pulse-product) is the Terraform module that creates one
product's Azure resources: storage, Function App, Static Web App and an optional custom domain.

## Tests

```bash
pip install -e '.[test]' && pytest
```
