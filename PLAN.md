- This submodule project contains utils (mainly python scripts) regarding the data collected by `apps/transport-mode-data-collector`
- For now, it should have python scripts to:
    - Download uploaded data
    - Inspect uploaded session stats from the local SQLite catalogue, with an explicit DynamoDB fallback.
    - View individual downloaded session data as line charts with tkinter and matplotlib, with keyboard arrow navigation. Given a directory, it goes through each `.json.gz` sequentially and recursively and display the data. For sensor data with xyz components, it should display the euclidean distance (sqrt(x^2 + y^2 + z^2)) instead of individual axes.
    - Report local downloaded session summaries as terminal or LaTeX tables, including transport-mode counts and uploaded session durations by participant.
- Each scripts should utilize `session-download.json`
- Reference `apps\transport-mode-data-collector\server\scripts`

## Status

- Implemented shared `session-download.json` config loading.
- Implemented `download_sessions.py`, `inspect_session_stats.py`, `plot_session_json.py`, `report_downloaded_sessions.py`, and `report_downloaded_sessions_latex.py`.
- Added unit tests for config dispatch, DynamoDB session filtering/stat summaries, recursive file discovery, gzipped payload loading, xyz magnitude series generation, and downloaded session report aggregation.
- Changed plot startup and downloaded-session reporting to use the small metadata sidecars by default, avoiding an eager full-dataset decompression pass. Full payload metadata scanning remains available with `--scan-payloads`.
- Added a persistent SQLite session catalogue with indexed metadata and separate payload download state. Incremental sync upserts metadata before downloading, advances an ordered server-confirmation cursor, and retries failed payloads from local state.
- Changed plotting, local reporting, and upload-stat inspection to use the catalogue by default. Sidecars remain as a compatibility and catalogue-rebuild source.
- Added `rebuild_session_catalog.py` for one-time import or repair of existing downloaded datasets.
- Added transport-mode summary reporting grouped by barometer availability, with an `unknown` group for missing metadata.
- Added optional LaTeX output for the observed sensor-rate range report.
- Added global mean and median observed-rate statistics for each sensor.
- Added labelled-country and unlabelled-session filtering to the observed
  sensor-rate report.
- Added labelled-country filtering to the downloaded-session terminal and
  LaTeX reports.
