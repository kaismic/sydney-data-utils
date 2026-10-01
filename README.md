# Sydney Data Utils

Python utilities for session data collected by
`apps/transport-mode-data-collector`.

## Configuration

All scripts read `session-download.json` by default. Keep this file local; it is
ignored by git because it contains environment-specific AWS resources and output
paths.

Expected keys:

```json
{
  "bucket": "transport-data-sessions-...",
  "table": "TransportSessions",
  "sync-new": true,
  "output-dir": "D:/us-tmd/downloaded_sessions",
  "catalog-file": "D:/us-tmd/downloaded_sessions/.session_catalog.sqlite3"
}
```

Optional keys include `download-s3-key`, `checkpoint-file`, `since-ms`,
`catalog-file`, `decompress`, `overwrite`, and `refresh-metadata`. If
`catalog-file` is omitted, it
defaults to `.session_catalog.sqlite3` inside `output-dir`.

The catalogue stores remote session metadata separately from local payload
download state. It is the primary index for the inspection, plotting, and
reporting scripts. Metadata sidecars are still written for portability and
recovery.

Set `"refresh-metadata": true` alongside `"sync-new": true` after a server
metadata correction. It checks existing downloaded session rows in DynamoDB
and updates changed sidecars and catalogue entries without redownloading sensor
payloads or resetting the checkpoint. The catalogue migrates existing files to
include `collection_country_code`. To inspect one labelled cohort, run
`python inspect_session_stats.py --country-code KR --list-sessions`; omit
`--list-sessions` for participant totals within that cohort. Unlabelled
historical rows remain unlabelled.

## Scripts

Download new uploaded session payloads:

```powershell
python download_sessions.py
```

Inspect participant upload counts and latest upload details from the local
catalogue:

```powershell
python inspect_session_stats.py
```

Print received session metadata rows instead:

```powershell
python inspect_session_stats.py --list-sessions
```

Use `--remote` to query the DynamoDB `received-sync-index` instead:

```powershell
python inspect_session_stats.py --remote
```

Report the minimum and maximum `observed_hz` for every participant, device, and
sensor in the local SQLite catalogue:

```powershell
python report_observed_hz.py
```

The report finishes with global minimum, maximum, mean, and median rates per
sensor across all devices, followed by one overall minimum/maximum range across
every device and sensor. It reads `catalog-file` from `session-download.json`
by default. Displayed rates are rounded to four decimal places. Use
`--decimal-places N` to select another non-negative number of decimal places:

```powershell
python report_observed_hz.py --decimal-places 2
```

Use `--country-code` to include only sessions recorded in one labelled
collection country. The value is case-insensitive and must be a two-letter
code; sessions without a country label are excluded when this filter is used:

```powershell
python report_observed_hz.py --country-code KR
python report_observed_hz.py --country-code AU
```

Use `--unlabelled` instead to include only sessions whose collection country
code is missing or blank. It cannot be combined with `--country-code`:

```powershell
python report_observed_hz.py --unlabelled
```

A catalogue can also be supplied directly:

```powershell
python report_observed_hz.py D:/us-tmd/downloaded_sessions/.session_catalog.sqlite3
```

Use `--latex` to print the same three report sections as LaTeX `table` and
`tabular` environments. LaTeX reserved characters in participant IDs, device
UUIDs, and sensor names are escaped, so the output can be redirected directly
to a `.tex` file:

```powershell
python report_observed_hz.py --latex > observed-hz-report.tex
```

For an existing download directory, build or repair the catalogue once from
the metadata sidecars:

```powershell
python rebuild_session_catalog.py
```

Browse downloaded `.json.gz` payloads recursively as line charts:

```powershell
python plot_session_json.py
```

You can also pass a directory explicitly:

```powershell
python plot_session_json.py D:/us-tmd/downloaded_sessions
```

Use the left and right arrow keys to move between sessions. The viewer title
shows the session id, participant id, session start time, transport mode, and
phone position. The participant dropdown switches to the first session for that
participant and filters the session dropdown; selecting another session switches
the chart. Session dropdown rows show the first 8 characters of the session id,
transport mode, and phone position. The viewer plots the magnitude of xyz
sensor groups with `sqrt(x^2 + y^2 + z^2)` and plots single-value sensors, such
as pressure, directly.

Startup reads the SQLite catalogue rather than recursively traversing payloads
or opening one sidecar per session. Only the currently displayed session is
loaded into memory. If no catalogue exists, the viewer retains its legacy
sidecar fallback. Use `--scan-payloads` to fill metadata from the payloads:

```powershell
python plot_session_json.py --scan-payloads
```

Display local summary tables for downloaded sessions in `output-dir`:

```powershell
python report_downloaded_sessions.py
```

The report includes transport-mode counts by participant, uploaded session
duration by participant, participant totals, mode totals, mode totals split by
barometer availability, phone-position totals, footer totals, and any payload
read/parse errors. Durations use `HH:MM:SS`, including zero-valued fields (for
example, `52:35:00`). Missing or malformed barometer availability is reported
as `unknown`. A directory can also be supplied explicitly:

```powershell
python report_downloaded_sessions.py D:/us-tmd/downloaded_sessions
```

Use `--country-code` to report only sessions from one labelled collection
country. The value is case-insensitive and must be a two-letter code:

```powershell
python report_downloaded_sessions.py --country-code KR
python report_downloaded_sessions.py --country-code AU
```

By default, downloaded sessions are summarized from the SQLite catalogue
without decoding their large sensor arrays. When no catalogue exists, the
legacy sidecar and payload fallbacks remain available. Fields absent from old
metadata are reported as `unknown`. Use `--scan-payloads` when those fields are
required:

```powershell
python report_downloaded_sessions.py --scan-payloads
```

That compatibility mode decodes files sequentially. It does not retain all
payloads, but its runtime scales with the full compressed dataset and peak
memory scales with the largest individual session.

Print the same report as LaTeX `table` and `tabular` environments:

```powershell
python report_downloaded_sessions_latex.py
```

The LaTeX report supports the same optional directory, `--config`,
`--scan-payloads`, and `--country-code` arguments. Its output uses only standard
LaTeX table commands, escapes reserved characters in data, and can be redirected
to a `.tex` file:

```powershell
python report_downloaded_sessions_latex.py D:/us-tmd/downloaded_sessions > session-report.tex
python report_downloaded_sessions_latex.py --country-code AU > au-session-report.tex
```

## Synchronization requirements

The server must be deployed with `received-sync-index`, and existing received
rows must be backfilled once as described in the collector server README. A
legacy timestamp checkpoint is intentionally ignored on the first catalogue
sync so all indexed metadata is captured. Subsequent runs query only rows after
the composite server confirmation cursor. Failed S3 payload downloads remain in
the catalogue and are retried without re-reading old DynamoDB rows.

## Tests

Run the local unit tests with:

```powershell
python -m unittest discover -s . -p "test_*.py"
```
