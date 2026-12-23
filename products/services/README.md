# Services

A plain service status page: one box per service area, a coloured status for each service, a
search box and a filter per status. The list and the statuses come from an Excel workbook in
SharePoint, so whoever can edit the workbook can update the page.

- `web/`: the page. It needs `/core` and `/theme`, and reads `/hub/site.json` (`title`, and
  optional `hosts`, which sends a host name to another path, such as a draft).
  Inside an iframe it leaves out the masthead and links to the full page.
- `sharepoint/`: the same list as a SharePoint web part, drawn in the page with no iframe and no
  second sign-in. `node build-ui.mjs <settings.json> <tokens.css> <version>`, then `npm ci` and
  `npm run build` with Node 22, writes `sharepoint/solution/pulse-service-status.sppkg`.
- `api/`: `GET /api/services`, an Azure Static Web Apps managed function (Python 3.11, no
  dependencies beyond `azure-functions`). Deploy `api/` with the site's `services.json` beside
  `host.json`.

`services.json`:

- `tenant`, `drive`, `item`: where the workbook is. `sheet` names the sheet; the first is the default.
- `columns`: the header text of the `area`, `name`, `status` and optional `about` columns.
  Headers are matched by name, so columns can move. No other column leaves the API.
  An optional `upcoming` column holds the status each service will have, such as during a planned
  shutdown. Once one is filled in, the page gets a Current / Upcoming switch and the banner a link
  to the upcoming list, where a blank reads "To be confirmed". Clear the column to remove both.
  An optional `details` column explains the upcoming status in a few words.
- `upcomingUntil`: optional ISO date and time with a UTC offset, such as `2030-01-01T00:00:00+00:00`.
  From then on the page shows only the `status` column: the switch and the banner's link go, even
  with the `upcoming` column still filled in. Move or remove it to announce the next change.
- `statuses`: each with a `label`, a `level` (`ok`, `paused`, `warn` or `bad`), optional
  `aliases` and an optional `about`, which the page lists as its meaning.
- `icons`: optional, a service area's name to one of the icon names in `core/web/service-areas.js`.
- `exclude`: service names to leave out. `note`: a line for the foot of the page.
- `banner`: the name of the sheet holding the optional scope note in A4 and notice banner in A2.
  The scope note appears above the notice. An empty cell hides its own message. A theme can set
  the notice colour with `--banner`.
- `outages`: optional `sheet` and IANA `timeZone` (defaults to UTC). Add one row per notice
  under `Title`, `Start` and `End`. `Affected services`, `Details` and `More info link` are optional.
  Use Excel dates and add times for partial-day windows. A date-only end includes that whole day.
  Future rows appear under Scheduled maintenance, in-progress rows under Active outages,
  and ended rows disappear. Remove a row to withdraw it immediately on the next workbook refresh.
- `cacheSeconds` (10, how often the workbook is checked for an edit; the page asks as often) and `staleSeconds` (600).

A blank status shows as "Not set" and one the site has not configured shows in its own words,
both grey. When the workbook cannot be read the page keeps the last good list and says when it
was checked.

The API signs in as the application in `AZURE_CLIENT_ID` and `AZURE_CLIENT_SECRET`, which needs
the Microsoft Graph application permission `Files.SelectedOperations.Selected` and a `read`
grant on that one file. It does no authorization itself: set the allowed roles for `/api/*` in
`staticwebapp.config.json`.

`POST /api/embedded` gives the same answer to a page on another site, such as the web part. A browser
withholds this site's cookies there, so the page sends an Entra access token for this site's
application as the request body. It needs `embed` in `services.json`:

- `origins`: the pages that may ask. `clients`: the application ids the token may come through,
  such as SharePoint's. `scope`: the delegated permission it must carry.

Expose that scope on the application with access token version 2, grant it to the client, require
user assignment so only the people you assign can get a token, and allow anonymous `POST` on
`/api/embedded` alone in `staticwebapp.config.json`.
