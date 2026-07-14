import gzip
import json
import sys
import tempfile
import unittest
from pathlib import Path


MODULE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(MODULE_DIR))

import plot_session_json


class PlotSessionJsonTests(unittest.TestCase):
    def test_list_session_files_finds_json_gz_recursively_in_sorted_order(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            (root / "nested").mkdir()
            first = root / "a.json.gz"
            second = root / "nested" / "b.json.gz"
            ignored = root / "nested" / "c.json"
            first.write_bytes(b"")
            second.write_bytes(b"")
            ignored.write_text("{}", encoding="utf-8")

            self.assertEqual(
                plot_session_json.list_session_files(root),
                [first, second],
            )

    def test_prepare_series_uses_xyz_magnitude(self):
        samples = [
            {
                "ts": 1000,
                "ax": 3,
                "ay": 4,
                "az": 12,
                "gx": 1,
                "gy": 2,
                "gz": 2,
                "p": 1012.5,
            },
            {
                "ts": 2000,
                "ax": 0,
                "ay": 0,
                "az": 5,
                "gx": 0,
                "gy": 0,
                "gz": 0,
                "p": 1013.0,
            },
        ]

        series = plot_session_json.prepare_series(samples)

        self.assertEqual(series[0]["time_s"], [0.0, 1.0])
        self.assertEqual(series[0]["values"], [13.0, 5.0])
        self.assertEqual(series[1]["values"], [3.0, 0.0])
        self.assertEqual(series[3]["values"], [1012.5, 1013.0])

    def test_load_payload_reads_gzipped_json(self):
        payload = {"session_id": "session-1", "samples": [{"ts": 1}]}
        with tempfile.TemporaryDirectory() as tmp_dir:
            path = Path(tmp_dir) / "session.json.gz"
            with gzip.open(path, "wt", encoding="utf-8") as f:
                json.dump(payload, f)

            self.assertEqual(plot_session_json.load_payload(path), payload)


if __name__ == "__main__":
    unittest.main()
