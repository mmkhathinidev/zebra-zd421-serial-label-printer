# Sequential label printer

A small standalone tool that prints sequential numbers on the Zebra ZD421
(`ZTC-ZD421-203dpi-ZPL`) attached to this PC. It sends native ZPL directly to
CUPS, so it does not depend on the printer's installed PPD/driver.

- Configurable **prefix** (for example `HPV-`) and **5-digit zero padding** by default.
- Remembers the next number between runs (`state.json`).
- Prints rows of three sequential values, two copies of each. A full 76.2 mm page is two 38.1 mm rows.
- PNG preview before printing, so you can check the fit without wasting labels.
  The preview approximates the Zebra's built-in font; it is calibrated to the
  printed width and height but is not a pixel-exact proof.
- Label size, gaps, copies and optional Code 128 barcode are configurable.

## Quick start

From the repository root:

```bash
./print-labels status          # printer, grid + next number
./print-labels print           # one row: 00001–00003
./print-labels print --count 6  # two pages
./print-labels preview --count 3
```


### Desktop interface

```bash
./print-labels-gui
```

![Desktop interface](artifacts/gui.png)

The GUI shows a live sticker preview. Drag a number left/right to move its
column, or up/down to move all rows. Fine-tune with the millimetre spin boxes,
change copies/side text/rotation, then hit **Print** or **Test row**. Changes
stay active for the session; **Save settings** writes them to `config.toml`.

No command opens an interactive prompt:

```bash
./print-labels
```

```text
Prefix [ ]: HPV-
Start number [1]: 1
How many labels [3]: 3
```

## Common commands

| Command | Result |
|---|---|
| `./print-labels print` | Print one row: next 3 numbers |
| `./print-labels print --count 1` | Print only one label (2 cells blank) |
| `./print-labels print --count 6` | Print two pages (12 labels) |
| `./print-labels print --prefix HPV-` | Prefix this run only (set it in `config.toml` to keep it) |
| `./print-labels print --start 500 --count 3` | Print 500–502 and set the next number to 503 |
| `./print-labels print --start 42 --no-advance` | Reprint 42 without changing the sequence |
| `./print-labels preview --start 42` | Write `label_preview.png` for 42–44, no printing |
| `./print-labels status` | Show queue, grid, size, prefix and next number |
| `./print-labels reset --next 1000` | Set the next number (asks for confirmation) |
| `./print-labels print --config hpv.toml` | Use an alternative config/state (separate series) |
| `./print-labels test` | Print one row of `TEST` cells without touching the sequence |

`--dry-run` shows what would print; it never prints or advances the state.

> **Prefixes:** the prefix is part of the label text, not the saved counter. The
> counter is a single sequence. A one-off `--prefix` therefore does not stick.
> For two independent series (for example `HPV-` and `LAB-`), keep two config
> files with different `state_file` values and call
> `./print-labels print --config hpv.toml`.

## Printer settings

The defaults match the work-printer configuration and the 3-across roll:
one **104 × 38.1 mm row** containing **3 values × 2 copies**, upright, web/gap sensing,
thermal transfer, 4 ips and darkness 15. Each sticker is about
**34.7 × 38.1 mm**. Numbers are rotated 90° so each is one vertical line.
Two rows make the physical 76.2 mm page (2 × 38.1 mm).

| Setting | Value | ZPL sent |
|---|---|---|
| Row size | 104 × 38.1 mm | `^PW831` / `^LL305` |
| Grid | 3 across, 1 row per ZPL label | three field blocks per row |
| Orientation | Normal (upright) | `^PON` |
| Number rotation | 90° vertical | `^A0R` |
| Media | Web sensing (gaps) | `^MNY` |
| Print mode | Thermal transfer | `^MTT` |
| Speed | 101.6 mm/s (4 ips) | `^PR4` |
| Darkness | 15 | `~SD15` |

These live in `config.toml`:

```toml
width_mm = 104.0
height_mm = 38.1           # one row, not the full 76.2 mm page
columns = 3                # labels across
rows = 1                   # one row per ZPL label
orientation = "normal"     # "normal" or "inverted"
text_rotation = 90         # 0, 90 or 270
copies = 2                 # two identical labels per number
media = "gap"              # "gap", "continuous" or "mark"
print_method = "transfer"  # "transfer", "direct" or "printer"
print_mode = "text"        # "text" (ZPL) or "graphic" (experimental raster)
speed_ips = 4              # or "printer"
darkness = 15              # or "printer"
```

`print_method = "printer"` leaves the printer's own setting alone. Use
`"direct"` for direct-thermal stock without a ribbon. If labels come out upside
down for how you apply them, set `orientation = "inverted"`.

The ZD421 is 203 dpi (8 dots/mm), so each row is 831 × 203 dots and each sticker
is roughly 277 × 203 dots. Numbers fill left-to-right, one row at a time. This
per-row label length is what keeps the gap sensor aligned; a 76.2 mm `^LL`
would span two stickers and cause text to duplicate.

To print fewer/more across, adjust `columns`. If you prefer horizontal numbers,
set `text_rotation = 0`. Partial rows leave the remaining cells blank. The
preview shows the first row plus its copies; use `--count 6` for two pages.

### Check the physical alignment

```bash
./print-labels preview --count 3 --out my-page.png
./print-labels test
```

The preview is shown as it will print. Check the test page for clipping, drift,
or two numbers sharing a sticker; keep `height_mm = 38.1` and `rows = 1` so
each ZPL label is exactly one physical row.

## Number format

```toml
prefix = "HPV-"
digits = 5
```

produces `HPV-00001`, `HPV-00002`, … Change `digits` to 4 for `HPV-0001`.
Prefixes can also be passed per run with `--prefix`.

The sequence is stored in `state.json` next to the config:

```json
{
  "next": 43,
  "last_printed": "00042",
  "updated": "2026-12-04T11:20:00+00:00"
}
```

Back up that file if the numbering must be preserved across reinstalls.

## Optional barcode

```bash
./print-labels print --barcode
```

or set `barcode = true` in `config.toml`. Barcode mode requires a single label
per page (`columns = 1`, `rows = 1`); the number is printed above a Code 128
barcode. The PNG preview draws a placeholder pattern, not a scannable barcode.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `CUPS queue ... does not exist` | Check `lpstat -p -d`; update `queue` in `config.toml` |
| `queue ... is disabled` | `cupsenable <queue>` (may need `sudo`) |
| Label prints but is blank/misaligned | Run `./print-labels test`, check size and `media`; recalibrate the printer (hold Feed + power, or run the printer's calibration) |
| Prints blank on direct-thermal stock | Set `print_method = "direct"`; transfer mode needs a ribbon |
| Printer ignores speed/darkness | Set `speed_ips = "printer"` / `darkness = "printer"` to leave its settings alone |
| Number clipped at the edges | Reduce `width_mm` slightly or use a shorter prefix |
| Numbers cross label boundaries | Correct `columns` / `rows` for the physical roll, then re-run `test` |
| Numbers print upside down | Set `orientation = "inverted"` (the Windows driver's setting is not the same as raw ZPL) |
| Two numbers on one sticker | Keep `height_mm = 38.1` and `rows = 1`; a 76.2 mm label spans two stickers |
| Number runs across a sticker edge | Set `text_rotation = 90` to run along the 38.1 mm height |
| Job says pending | Check `lpstat -o`; power/paper/USB issue |
| Preview won't render | `python3 -m pip install pillow` (only needed for previews) |

Raw ZPL bypasses the CUPS driver. The existing queue is used only as the USB
transport, which is why the installed PPD does not matter.

## Requirements

- Python 3.11+ (uses `tomllib`); the CLI has no third-party dependencies.
- Tkinter and Pillow for the desktop interface (`python3-tk`, `python3-pil`).
- CUPS (`lp`, `lpstat`) and the configured queue.
- Pillow only for PNG previews.

## Tests

```bash
cd label_printer
python3 -m unittest discover -s tests -v
```
