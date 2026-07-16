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
  "output-dir": "D:/us-tmd/downloaded_sessions"
}
```

Optional keys include `download-s3-key`, `checkpoint-file`, `since-ms`,
`decompress`, and `overwrite`.

## Scripts

Download new uploaded session payloads:

```powershell
python download_sessions.py
```

Inspect participant upload counts and latest upload details from DynamoDB
without downloading payloads:

```powershell
python inspect_session_stats.py
```

Print received session metadata rows instead:

```powershell
python inspect_session_stats.py --list-sessions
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

Display local summary tables for downloaded sessions in `output-dir`:

```powershell
python report_downloaded_sessions.py
```

The report includes transport-mode counts by participant, uploaded session
duration by participant, participant totals, mode totals, phone-position totals,
footer totals, and any payload read/parse errors. A directory can also be
supplied explicitly:

```powershell
python report_downloaded_sessions.py D:/us-tmd/downloaded_sessions
```

## Tests

Run the local unit tests with:

```powershell
python -m unittest discover -s . -p "test_*.py"
```
