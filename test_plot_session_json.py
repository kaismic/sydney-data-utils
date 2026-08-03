import gzip
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock


MODULE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(MODULE_DIR))

import plot_session_json
import session_catalog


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

    def test_build_session_records_uses_sidecars_without_loading_payloads(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            path = Path(tmp_dir) / "raw" / "participant_001" / "device-a" / "session.json.gz"
            path.parent.mkdir(parents=True)
            path.write_bytes(b"payload is deliberately not read")
            path.with_suffix(".gz.metadata.json").write_text(
                json.dumps(
                    {
                        "session_id": "session-1",
                        "participant_id": "participant_001",
                        "vehicle_type": "bus",
                        "started_at_ms": 1000,
                    }
                ),
                encoding="utf-8",
            )

            with mock.patch.object(
                plot_session_json,
                "load_payload",
                side_effect=AssertionError("payload should not be loaded at startup"),
            ):
                records = plot_session_json.build_session_records([path])

        self.assertEqual(len(records), 1)
        self.assertEqual(records[0].session_id, "session-1")
        self.assertEqual(records[0].vehicle_type, "bus")

    def test_build_session_records_can_scan_payloads_on_request(self):
        path = Path("raw/participant_001/device-a/session.json.gz")
        payload = {
            "session_id": "payload-session",
            "vehicle_type": "train",
            "phone_position": "pocket",
        }
        with mock.patch.object(
            plot_session_json,
            "load_payload",
            return_value=payload,
        ) as load_payload:
            records = plot_session_json.build_session_records(
                [path],
                scan_payloads=True,
            )

        load_payload.assert_called_once_with(path)
        self.assertEqual(records[0].session_id, "payload-session")
        self.assertEqual(records[0].phone_position, "pocket")

    def test_build_catalog_records_does_not_read_sidecars(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            payload_path = root / "raw" / "participant_001" / "device-a" / "session.json.gz"
            payload_path.parent.mkdir(parents=True)
            payload_path.write_bytes(b"payload")
            catalog_file = root / "catalog.sqlite3"
            item = {
                "session_id": "session-1",
                "participant_id": "participant_001",
                "vehicle_type": "bus",
                "phone_position": "hand",
                "started_at_ms": 1000,
                "s3_key": "raw/participant_001/device-a/session.json.gz",
                "status": "received",
            }
            with session_catalog.connect(catalog_file) as catalog:
                session_catalog.upsert_sessions(catalog, [item])
                session_catalog.record_download(
                    catalog,
                    "session-1",
                    {
                        "payload_path": str(payload_path),
                        "metadata_path": None,
                        "json_path": None,
                    },
                    root,
                )

            with mock.patch.object(
                plot_session_json,
                "load_sidecar_metadata",
                side_effect=AssertionError("sidecar should not be read"),
            ):
                records = plot_session_json.build_catalog_session_records(
                    catalog_file, root
                )

        self.assertEqual(records[0].session_id, "session-1")
        self.assertEqual(records[0].vehicle_type, "bus")

    def test_session_title_includes_participant_and_start_time(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            path = Path(tmp_dir) / "raw" / "participant_001" / "device-a" / "session.json.gz"
            path.parent.mkdir(parents=True)
            metadata_path = path.with_suffix(".gz.metadata.json")
            metadata_path.write_text(
                json.dumps(
                    {
                        "participant_id": "participant_009",
                        "started_at_ms": 1000,
                    }
                ),
                encoding="utf-8",
            )

            title = plot_session_json.session_title(
                {
                    "session_id": "abcdef123456",
                    "vehicle_type": "Bus",
                    "phone_position": "Hand",
                },
                path,
            )

        self.assertEqual(
            title,
            "abcdef123456 | participant_009 | start: 1970-01-01T00:00:01+00:00 | bus | hand",
        )

    def test_session_dropdown_label_uses_short_id_mode_and_position(self):
        record = plot_session_json.SessionRecord(
            path=Path("session.json.gz"),
            session_id="abcdef123456",
            participant_id="participant_001",
            vehicle_type="train",
            phone_position="pocket",
            started_at_ms=None,
        )

        self.assertEqual(
            plot_session_json.session_dropdown_label(record),
            "abcdef12 | train | pocket",
        )

    def test_participant_selection_renders_first_session_for_participant(self):
        records = [
            plot_session_json.SessionRecord(
                path=Path("first.json.gz"),
                session_id="first-session",
                participant_id="participant_001",
                vehicle_type="bus",
                phone_position="hand",
                started_at_ms=None,
            ),
            plot_session_json.SessionRecord(
                path=Path("second.json.gz"),
                session_id="second-session",
                participant_id="participant_002",
                vehicle_type="train",
                phone_position="pocket",
                started_at_ms=None,
            ),
        ]
        browser = plot_session_json.SessionPlotBrowser(
            records=records,
            tk=FakeTkModule(),
            ttk=FakeTtkModule(),
            figure_cls=FakeFigure,
            canvas_cls=FakeCanvas,
        )
        initial_draw_count = browser.canvas.draw_count

        browser.participant_var.set("participant_002")
        browser.on_participant_selected()

        self.assertEqual(browser.index, 1)
        self.assertGreater(browser.canvas.draw_count, initial_draw_count)
        self.assertEqual(
            browser.session_combo.values,
            ["second-s | train | pocket"],
        )
        self.assertEqual(browser.session_var.get(), "second-s | train | pocket")


class FakeTkModule:
    TOP = "top"
    LEFT = "left"
    BOTH = "both"
    X = "x"
    W = "w"

    Tk = None
    StringVar = None

    def __init__(self):
        self.Tk = FakeRoot
        self.StringVar = FakeStringVar


class FakeRoot:
    def title(self, _value):
        pass

    def geometry(self, _value):
        pass

    def bind(self, _event, _callback):
        pass

    def mainloop(self):
        pass

    def destroy(self):
        pass


class FakeStringVar:
    def __init__(self):
        self.value = ""

    def set(self, value):
        self.value = value

    def get(self):
        return self.value


class FakeWidget:
    def __init__(self, *_args, **_kwargs):
        self.configs = {}

    def pack(self, *_args, **_kwargs):
        pass

    def bind(self, *_args, **_kwargs):
        pass

    def config(self, **kwargs):
        self.configs.update(kwargs)


class FakeCombobox(FakeWidget):
    def __init__(self, *_args, textvariable=None, values=None, **_kwargs):
        super().__init__()
        self.textvariable = textvariable
        self.values = list(values or [])
        self.current_index = -1

    def config(self, **kwargs):
        super().config(**kwargs)
        if "values" in kwargs:
            self.values = list(kwargs["values"])

    def current(self, index=None):
        if index is None:
            return self.current_index
        self.current_index = index
        if 0 <= index < len(self.values) and self.textvariable is not None:
            self.textvariable.set(self.values[index])


class FakeTtkModule:
    Frame = FakeWidget
    Label = FakeWidget
    Button = FakeWidget
    Combobox = FakeCombobox


class FakeCanvas:
    def __init__(self, _figure, master=None):
        self.widget = FakeWidget()
        self.draw_count = 0

    def get_tk_widget(self):
        return self.widget

    def draw_idle(self):
        self.draw_count += 1


class FakeFigure:
    def __init__(self, *_args, **_kwargs):
        pass

    def clear(self):
        pass

    def subplots(self, *_args, **_kwargs):
        return FakeAxis()


class FakeAxis:
    def axis(self, *_args, **_kwargs):
        pass

    def text(self, *_args, **_kwargs):
        pass


if __name__ == "__main__":
    unittest.main()
