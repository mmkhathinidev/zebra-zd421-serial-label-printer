from __future__ import annotations

import json
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import serial_labels as sl


def cfg(**kwargs):
    base = sl.LabelConfig(
        state_file=Path(tempfile.mkdtemp()) / "state.json", print_mode="text"
    )
    return replace(base, **kwargs)


class NumberFormatTests(unittest.TestCase):
    def test_zero_padded_default(self):
        self.assertEqual(sl.format_number(7, cfg()), "00007")
        self.assertEqual(sl.format_number(1, cfg()), "00001")

    def test_prefix_and_digits(self):
        self.assertEqual(sl.format_number(42, cfg(prefix="HPV-", digits=5)), "HPV-00042")
        self.assertEqual(sl.format_number(42, cfg(prefix="A/", digits=3)), "A/042")

    def test_overflow_is_not_truncated(self):
        self.assertEqual(sl.format_number(123456, cfg(digits=5)), "123456")

    def test_negative_rejected(self):
        with self.assertRaises(sl.LabelError):
            sl.format_number(-1, cfg())


class ZplTests(unittest.TestCase):
    def test_dimensions_and_sequence(self):
        c = cfg(width_mm=50, height_mm=25, dpi=203)
        zpl = sl.build_zpl(["00001", "00002", "00003"], c)
        self.assertIn("^PW400", zpl)
        self.assertIn("^LL200", zpl)
        self.assertEqual(zpl.count("^XA"), 1)
        self.assertEqual(zpl.count("^XZ"), 1)
        self.assertEqual(zpl.count("^FD"), 6)
        self.assertEqual(zpl.count("^FDHPV^FS"), 3)
        self.assertIn("^FD00001^FS", zpl)
        self.assertIn("^FD00003^FS", zpl)

    def test_copies_and_media(self):
        zpl = sl.build_zpl(["00001"], cfg(copies=3, media="continuous"))
        self.assertIn("^PQ3,0,1,N", zpl)
        self.assertIn("^MNN", zpl)
        self.assertIn("^MNY", sl.build_zpl(["00001"], cfg(media="gap")))
        self.assertIn("^MNM", sl.build_zpl(["00001"], cfg(media="mark")))

    def test_one_row_per_label(self):
        c = cfg(columns=3, rows=1, orientation="normal", text_rotation=90)
        zpl = sl.build_zpl([f"{i:05d}" for i in range(1, 8)], c)
        self.assertEqual(zpl.count("^XA"), 3)
        self.assertEqual(zpl.count("^FD"), 14)
        self.assertIn("^LL305", zpl)
        self.assertIn("^FO91,10^A0R", zpl)
        self.assertIn("^FO368,10^A0R", zpl)
        self.assertIn("^FO645,10^A0R", zpl)

    def test_inverted_row_pre_rotates_order(self):
        c = cfg(columns=3, rows=1, orientation="inverted", text_rotation=90)
        zpl = sl.build_zpl(["00001", "00002"], c)
        # 00001 goes bottom-right before ^POI so it lands top-left after rotation.
        self.assertIn("^FO645,10^A0R", zpl)
        self.assertIn("^FD00001^FS", zpl.split("^FD00002")[0])

    def test_horizontal_text_when_rotation_zero(self):
        c = cfg(columns=3, rows=2, orientation="normal", text_rotation=0)
        zpl = sl.build_zpl(["00001"], c)
        self.assertIn("^A0N,", zpl)
        self.assertIn("^FB277,1,0,C,0", zpl)

    def test_work_printer_settings(self):
        c = cfg(
            orientation="inverted",
            print_method="transfer",
            speed_ips=4,
            darkness=15,
        )
        zpl = sl.build_zpl(["00001"], c)
        self.assertTrue(zpl.startswith("~SD15\n^XA"))
        for command in ("^POI", "^MTT", "^PR4", "^MNY"):
            self.assertIn(command, zpl)

    def test_printer_defaults_omit_overrides(self):
        zpl = sl.build_zpl(
            ["00001"],
            cfg(orientation="normal", print_method="printer", speed_ips=None, darkness=None),
        )
        self.assertIn("^PON", zpl)
        self.assertNotIn("~SD", zpl)
        self.assertNotIn("^MT", zpl)
        self.assertNotIn("^PR", zpl)

    def test_special_characters_escaped(self):
        zpl = sl.build_zpl(["A^B~C"], cfg())
        self.assertIn("^FDA^^B~~C^FS", zpl)

    def test_graphic_mode_emits_gfa(self):
        c = cfg(print_mode="graphic", columns=3, rows=1)
        zpl = sl.build_zpl(["00001", "00002"], c)
        self.assertIn("^GFA,", zpl)
        self.assertNotIn("^FD00001", zpl)

    def test_barcode_mode(self):
        zpl = sl.build_zpl(["00001"], cfg(barcode=True, columns=1, rows=1))
        self.assertIn("^BCN,", zpl)
        self.assertIn("^FD00001^FS", zpl)

    def test_text_fits_width(self):
        c = cfg()
        for text in ("00001", "HPV-00001", "ABCDEFGHIJKL"):
            height, width = sl._font_size(text, c)
            # Measured Zebra ^A0 advance is ~0.55 of the width parameter.
            self.assertLessEqual(len(text) * width * 0.56, c.width_dots * 0.90)


class StateTests(unittest.TestCase):
    def test_round_trip(self):
        c = cfg()
        self.assertEqual(sl.read_state(c)["next"], 1)
        sl.write_state(c, 12, "00011")
        state = sl.read_state(c)
        self.assertEqual(state["next"], 12)
        self.assertEqual(state["last_printed"], "00011")
        self.assertEqual(json.loads(Path(c.state_file).read_text())["next"], 12)

    def test_sequence_resumes(self):
        c = cfg()
        sl.write_state(c, 8, "00007")
        self.assertEqual(sl.format_number(sl.read_state(c)["next"], c), "00008")


class ConfigTests(unittest.TestCase):
    def test_load_defaults_without_file(self):
        c = sl.load_config(None)
        self.assertEqual(c.digits, 5)
        self.assertEqual(c.queue, "ZTC-ZD421-203dpi-ZPL")
        self.assertEqual(c.width_mm, 104.0)
        self.assertEqual(c.height_mm, 38.1)
        self.assertEqual(c.orientation, "normal")
        self.assertEqual(c.media, "gap")
        self.assertEqual(c.columns, 3)
        self.assertEqual(c.rows, 1)
        self.assertEqual(c.text_rotation, 90)

    def test_explicit_missing_config_is_error(self):
        with self.assertRaises(sl.LabelError):
            sl.load_config(Path("/nonexistent/config.toml"))

    def test_validation(self):
        for bad in (
            cfg(dpi=100),
            cfg(width_mm=1),
            cfg(digits=0),
            cfg(media="roll"),
            cfg(columns=0),
            cfg(rows=0),
            cfg(width_mm=50, columns=6),
            cfg(text_rotation=45),
        ):
            with self.assertRaises(sl.LabelError):
                sl.validate_config(bad)


if __name__ == "__main__":
    unittest.main()
