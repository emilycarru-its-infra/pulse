# Services

A plain service status page: one box per service area, a coloured status for each service, a
search box and a filter per status. The list and the statuses come from an Excel workbook in
SharePoint, so whoever can edit the workbook can update the page.

- `web/`: the page. It needs `/core` and `/theme`, and reads `/hub/site.json` (`title`, and
  optional `hosts`, which sends a host name to another path, such as a draft).
  Inside an iframe it leaves out the masthead and links to the full page.
- `api/`: `GET /api/services`, an Azure Static Web Apps managed function (Python 3.11, no
  dependencies beyond `azure-functions`). Deploy `api/` with the site's `services.json` beside
  `host.json`.

`services.json`:

- `tenant`, `drive`, `item`: where the workbook is. `sheet` names the sheet; the first is the default.
- `columns`: the header text of the `area`, `name`, `status` and optional `about` columns.
  Headers are matched by name, so columns can move. No other column leaves the API.
- `statuses`: each with a `label`, a `level` (`ok`, `paused`, `warn` or `bad`), optional
  `aliases` and an optional `about`, which the page lists as its meaning.
- `icons`: optional, a service area's name to one of the icon names in `core/web/service-areas.js`.
- `exclude`: service names to leave out. `note`: a line for the foot of the page.
- `banner`: the name of a sheet whose cell A2 is shown across the top of the page. An empty cell,
  or no such sheet, shows nothing. A theme can set its colour with `--banner`.
- `cacheSeconds` (10, how often the workbook is checked for an edit; the page asks as often) and `staleSeconds` (600).

A blank status shows as "Not set" and one the site has not configured shows in its own words,
both grey. When the workbook cannot be read the page keeps the last good list and says when it
was checked.

The API signs in as the application in `AZURE_CLIENT_ID` and `AZURE_CLIENT_SECRET`, which needs
the Microsoft Graph application permission `Files.SelectedOperations.Selected` and a `read`
grant on that one file. It does no authorization itself: set the allowed roles for `/api/*` in
`staticwebapp.config.json`.
