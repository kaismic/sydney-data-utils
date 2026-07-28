- This submodule project contains utils (mainly python scripts) regarding the data collected by `apps/transport-mode-data-collector`
- For now, it should have python scripts to:
    - Download uploaded data
    - Inspect uploaded session stats without downloading payloads, list participant upload stats from DynamoDB.
    - View individual downloaded session data as line charts with tkinter and matplotlib, with keyboard arrow navigation. Given a directory, it goes through each `.json.gz` sequentially and recursively and display the data. For sensor data with xyz components, it should display the euclidean distance (sqrt(x^2 + y^2 + z^2)) instead of individual axes.
    - Report local downloaded session summaries as terminal tables, including transport-mode counts and uploaded session durations by participant.
- Each scripts should utilize `session-download.json`
- Reference `apps\transport-mode-data-collector\server\scripts`

## Status

- Implemented shared `session-download.json` config loading.
- Implemented `download_sessions.py`, `inspect_session_stats.py`, `plot_session_json.py`, and `report_downloaded_sessions.py`.
- Added unit tests for config dispatch, DynamoDB session filtering/stat summaries, recursive file discovery, gzipped payload loading, xyz magnitude series generation, and downloaded session report aggregation.
- Changed plot startup and downloaded-session reporting to use the small metadata sidecars by default, avoiding an eager full-dataset decompression pass. Full payload metadata scanning remains available with `--scan-payloads`.
