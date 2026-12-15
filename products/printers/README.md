# PrintersPulse

Shows which printers are ready, printing, need attention, are stopped or are not responding,
on the same floorplans as ComputersPulse, with each printer's supplies, paper and queue.

The default Public map keeps all floorplans in a single 2×2 canvas. Selecting a floor
animates the camera to it; selecting it again zooms back out. Moving between floors pans
the same canvas. Pan, zoom, keyboard navigation and reduced-motion preferences are
preserved. No separate All floors filter is needed.

The printers, their models, rooms and queues come from the inventory. What each one is doing
comes from a source, chosen with `PULSE_SOURCE`:

- `live`: what a poller beside the print server posts to `POST /api/ingest/health` (below).
- `sample` (the default): made up from the printer's id and the clock
  (`api/pulse_printers/service.py`), so the page can be shown before a sender exists. Every
  API response then carries `"sample": true` and the page says so in a banner.

- `api/pulse_printers/catalog.py`: builds the catalog from the inventory: printers in service, their kind (colour, inkjet), audience, queues and place on the plans.
- `api/pulse_printers/service.py`: status and summary from a catalog and a source; the sample generator.
- `api/pulse_printers/live.py`: the `live` source, the push parser, queue matching and the store.
- `api/pulse_printers/alerts.py`: printer alerts. An alert opens when a printer stays in a fault (attention, error, offline) for `PULSE_ALERT_HOLD_SECONDS` (default 300) and closes once it is healthy for `PULSE_ALERT_CLEAR_SECONDS` (default 120). A stale or unknown report changes nothing.
- `api/pulse_printers/auth.py`: the push token check.
- `api/function_app.py`: the Azure Functions host; `api/pack.sh` builds its package.
- `api/pulse_printers/devserver.py`: the page and the API on one local port.
- `web/`: the page, on the shared shell in `core/web`: a tab per floor with each printer on the plan, a centered room dialog with responsive printer cards, and a list view.

## Endpoints

| Method and path | Who calls it | Returns |
|---|---|---|
| `GET /api/status` | The page, every 15 seconds | Authorized printers with state, detail, supplies, trays, queue and jobs today; server-derived audience capabilities |
| `GET /api/summary` | The hub | One line, a level (`ok`, `warn`, `bad`, `idle`) and the counts |
| `GET /api/alerts` | The page, with each status refresh | Open printer alerts, worst and oldest first, and alerts closed in the last day |
| `POST /api/GetRoles` | The Static Web App's sign-in | The Static Web App roles for the user's app roles |
| `POST /api/ingest/health` | The print server's poller, directly on the Function App host | `202` with matched, unmatched and ambiguous queue counts |

Read routes require the authenticated Static Web App principal, protected by App Service's
SWA-only identity provider. `PULSE_PUBLIC_ROLE` (default `everyone`) permits public printers;
`PULSE_STAFF_ROLE` (default `its`) additionally permits staff printers. Status, summary and
alert projections filter on the server. A public-only viewer receives no staff data or audience
control; a privileged hash never grants access. Ingest authorization is independent.

The room dialog separates ink or toner, paper, and other device information. Colour labels
omit repeated material names. One checked time uses the oldest available measurement-group
observation; group expiry and unavailable readings remain explicit.

## Run it locally

```bash
python -m venv .venv && . .venv/bin/activate && pip install -e core -e 'products/printers/api[test]'
```

Build the catalog from the inventory with the site config the module docstring describes:

```bash
PULSE_INVENTORY_TOKEN=... python -m pulse_printers.catalog site/printers.toml --out site/catalog.json
```

```bash
python -m pulse_printers.devserver --catalog site/catalog.json --assets site
```

Open http://localhost:8401/printers/. `--assets` is the folder holding the catalog's plan
images, `--theme` a site theme and `--timezone` the campus time zone the sample day follows.

## Deploy on Azure

The same [`pulse-product`](../../core/terraform/pulse-product) module as ComputersPulse; the
module's example has a printers call in live mode. App settings: `PULSE_CATALOG_PATH`,
`PULSE_TITLE`, `PULSE_TIMEZONE` (the time zone the sample day follows), `PULSE_SWA_ROLES`,
and for the live source `PULSE_SOURCE=live`, `PULSE_TENANT_ID`, `PULSE_INGEST_AUDIENCES` and
optionally `PULSE_STALE_SECONDS`. The module sets `PULSE_STORAGE_ACCOUNT` and
`PULSE_STATE_TABLE`. The push is reached directly rather than through the Static Web App, so
the site lists `/api/ingest/health` in the module's `browser_paths` (no client certificate)
and `unauthenticated_paths` (no Static Web App sign-in); the code checks the token.

To deliver printer incidents through an Entra-authenticated card relay, configure
`PULSE_ALERT_RELAY_URL`, `PULSE_ALERT_RELAY_AUDIENCE` and `PULSE_ALERT_CHANNEL`, optionally
`PULSE_ALERT_TEAM` and `PULSE_ALERT_PAGE_URL`. The Function identity needs access to that relay.
An opened or changed fault and its recovery share one incident key per printer. Health and
alert state are saved independently of delivery. One pending notification per printer survives
failed sends and is retried on later health pushes, including unchanged reports. New conditions
replace stale unsent details; this is current-condition delivery, not an event-history queue.
Successful delivery acknowledges only the stored version read. Delivery is at least once: a
crash after posting and before acknowledgement can repeat a card in the same incident thread.

## Live state

A poller beside the print server reads every queue's state every couple of minutes and posts
it to `POST /api/ingest/health` with an Entra ID app-only access token for this API's
application holding the `Pulse.Ingest` app role. The token's signature, issuer (the tenant in
`PULSE_TENANT_ID`), audience (one of `PULSE_INGEST_AUDIENCES`) and expiry are checked; a
delegated (user) token is refused.

```json
{
  "contract": "pulse.printer-health/1",
  "generated_at": "2026-01-05T15:00:00Z",
  "source": "data-platform",
  "printers": [{
    "key": { "print_queue": "PRINTSRV\\Lab-Colour" },
    "state": "attention",
    "detail": "Low toner (0%)",
    "held_jobs": 2,
    "jobs_today": 41,
    "pages_today": 180,
    "checked_at": "2026-01-05T14:59:30Z"
  }]
}
```

`state` is one of `ready`, `printing`, `attention`, `stopped`, `offline` and `unknown`;
`detail`, the counts and `checked_at` may be null (a null `checked_at` means `generated_at`).
Anything else is refused with `400`, as is a body over 2 MB or more than 5000 entries. A
queue is matched case-insensitively to its full server and queue in the catalog's `queues`.
Queue URLs and Windows UNC routes are accepted. A legacy queue-only name can match only
one physical printer, and a fallback never overrides a contradictory explicit server.
Server aliases must be resolved by the caller's configuration; they are not guessed.
Shared or otherwise ambiguous routes update no printer. The response's `ambiguous` count
is a subset of `unmatched`; unresolved entries are counted and dropped.
A push is a snapshot: each matched printer's stored queues are replaced by the ones it
carried, retaining distinct servers even when their queue names are equal.

The live page shows the worst state among a printer's queues reported within
`PULSE_STALE_SECONDS` (default 600), with held jobs, jobs and pages today summed across them.
A printer with no report that recent is `unknown`, marked `"stale": true`, and keeps only when
it was last heard from; its old state is never shown as current. `stopped` reads as the page's
"Stopped". All distinct fresh fault details are also returned in `warnings`, so a worse
queue fault does not hide another queue's warning. Responses carry `"sample": false`.

Independent hardware collectors post `pulse.printer-consumables/1` to the same
authenticated ingestion route. Each entry has a `key.print_queue` and one or more
`supplies`, `trays`, `receptacles`, or `alerts` groups. Every group contains its own
`checked_at` (an ISO timestamp with timezone) and `items`. The document's
`generated_at` never renews a measurement. Groups expire after 90 minutes.

Supply items contain `name` and `level` (0–100 or null). Tray items also require
`state`: `measured`, `empty`, `some_remaining`, or `unknown`. An explicitly empty
tray can have an unknown capacity and null percentage. Receptacle percentages
mean capacity remaining, separate from usable ink or toner. Alert items contain
numeric `code`, nullable numeric `severity`, and `scope: "printer_mib_entry"`;
they can include historical events and do not open or clear queue-health alerts.

Measurements are stored separately from health snapshots. Updates merge by source
time per group, so delayed replays and concurrent updates cannot erase newer
readings. A successful empty group clears its previous entries; an omitted group
retains its original timestamp and expires normally. Measurement pushes cannot
carry health state or make a printer appear ready. Physical identity uses the
same unambiguous catalog health-route matching as health pushes.

Collectors may optionally include `supplies` and `trays`, each a list of up to 32
`{"name": "Black", "level": 25}` readings. Names are bounded to 80 characters; levels
must be percentages from 0 to 100, or null for unknown. Zero means empty. Raw device
sentinels, counts, booleans and strings must not be passed as percentages. Each included
list requires its own `supplies_checked_at` or `trays_checked_at` observation time. Do not
substitute the health-push time for a cached measurement's time.

The newest measurement for each group is returned independently of queue health, with
`suppliesLastSeen`/`traysLastSeen` and `suppliesStale`/`traysStale`. Readings expire after
24 hours; expired values become null while their observation time remains visible. A
fresh health push cannot renew an old measurement. Missing telemetry is explicitly
shown as not reported, never a full bar. This optional transport does not collect
measurements: the deployment needs a verified consumable source.

Links preserve the list/map view, floor, audience, selected room and individual printer together. A printer link opens the room drawer and highlights that printer. Copy-link icons appear on room headings, printer names and the filter toolbar on hover or keyboard focus, and remain visible on touch devices. Browser Back/Forward restores the selected view.

A five-minute timer can pull the independent consumables contract from a governed
API. It is disabled while `PULSE_CONSUMABLES_URL` is empty. Configure the URL, an
explicit `PULSE_CONSUMABLES_CLIENT_ID`, `PULSE_CONSUMABLES_SCOPE` ending in
`/.default`, and `PULSE_CONSUMABLES_PURPOSE`. The optional
`PULSE_CONSUMABLES_PURPOSE_HEADER` defaults to `X-Data-Purpose`. The API must return
`pulse.printer-consumables/1` for the requested
`application/vnd.pulse.printer-consumables+json` representation.

The reader uses only the selected managed identity, never local-user credentials.
It refuses redirects and oversized or invalid responses. Failed reads retain
previous observations with their original clocks. Additional managed identities
can be attached using the product module's
`additional_user_assigned_identity_ids`; these receive no storage grants and do
not change the host's primary storage identity.
