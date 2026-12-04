#!/usr/bin/env python3
"""Print sequential numbers on a Zebra label printer.

Generates native ZPL (Zebra Programming Language) and submits it to a CUPS
queue as a raw job, so it does not depend on a particular printer driver.

Examples:
    ./serial_labels.py print                     # next number
    ./serial_labels.py print --count 10          # next ten numbers
    ./serial_labels.py print --start 500 --count 3
    ./serial_labels.py print --prefix HPV- --start 1 --count 5
    ./serial_labels.py preview --start 7         # PNG, no printing
    ./serial_labels.py status
    ./serial_labels.py reset --next 1000
    ./serial_labels.py test                      # one non-sequence test label
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

try:
    import tomllib
except ModuleNotFoundError:  # pragma: no cover - Python < 3.11
    tomllib = None  # type: ignore[assignment]

APP_DIR = Path(__file__).resolve().parent
DEFAULT_CONFIG = APP_DIR / "config.toml"
DEFAULT_STATE = APP_DIR / "state.json"


class LabelError(RuntimeError):
    """A user-facing error."""


@dataclass(frozen=True)
class LabelConfig:
    queue: str = "ZTC-ZD421-203dpi-ZPL"
    width_mm: float = 104.0
    height_mm: float = 38.1
    dpi: int = 203
    prefix: str = ""
    digits: int = 5
    copies: int = 1
    columns: int = 3
    rows: int = 1
    font: str = "0"
    barcode: bool = False
    barcode_height: int = 70
    media: str = "gap"
    orientation: str = "normal"
    text_rotation: int = 90
    column_offsets_mm: tuple[float, ...] = (0.0, 0.0, 0.0)
    offset_x_mm: float = 0.0
    offset_y_mm: float = 0.0
    side_text: str = "HPV"
    side_gap_mm: float = 1.5
    print_method: str = "transfer"
    print_mode: str = "graphic"
    speed_ips: int | None = 4
    darkness: int | None = 15
    state_file: Path = DEFAULT_STATE

    @property
    def width_dots(self) -> int:
        return round(self.width_mm / 25.4 * self.dpi)

    @property
    def height_dots(self) -> int:
        return round(self.height_mm / 25.4 * self.dpi)


def _number(value: object, kind: type, name: str) -> float | int:
    try:
        return kind(value)  # type: ignore[call-arg]
    except (TypeError, ValueError) as exc:
        raise LabelError(f"config value '{name}' must be a number") from exc


def load_config(path: Path | None = None) -> LabelConfig:
    """Load config.toml, falling back to built-in defaults."""
    config_path = (path or DEFAULT_CONFIG).expanduser().resolve()
    data: dict[str, object] = {}
    if config_path.exists():
        if tomllib is None:
            raise LabelError("Python 3.11+ is required to read config.toml")
        with config_path.open("rb") as fh:
            data = tomllib.load(fh)
    elif path is not None:
        raise LabelError(f"config file not found: {config_path}")

    cfg = LabelConfig()
    if "queue" in data:
        cfg = replace(cfg, queue=str(data["queue"]))
    if "width_mm" in data:
        cfg = replace(cfg, width_mm=float(_number(data["width_mm"], float, "width_mm")))
    if "height_mm" in data:
        cfg = replace(cfg, height_mm=float(_number(data["height_mm"], float, "height_mm")))
    if "dpi" in data:
        cfg = replace(cfg, dpi=int(_number(data["dpi"], int, "dpi")))
    if "prefix" in data:
        cfg = replace(cfg, prefix=str(data["prefix"]))
    if "digits" in data:
        cfg = replace(cfg, digits=int(_number(data["digits"], int, "digits")))
    if "copies" in data:
        cfg = replace(cfg, copies=int(_number(data["copies"], int, "copies")))
    if "columns" in data:
        cfg = replace(cfg, columns=int(_number(data["columns"], int, "columns")))
    if "rows" in data:
        cfg = replace(cfg, rows=int(_number(data["rows"], int, "rows")))
    if "font" in data:
        cfg = replace(cfg, font=str(data["font"]))
    if "barcode" in data:
        cfg = replace(cfg, barcode=bool(data["barcode"]))
    if "barcode_height" in data:
        cfg = replace(
            cfg,
            barcode_height=int(_number(data["barcode_height"], int, "barcode_height")),
        )
    if "media" in data:
        cfg = replace(cfg, media=str(data["media"]).lower())
    if "orientation" in data:
        cfg = replace(cfg, orientation=str(data["orientation"]).lower())
    if "text_rotation" in data:
        cfg = replace(
            cfg, text_rotation=int(_number(data["text_rotation"], int, "text_rotation"))
        )
    if "offset_x_mm" in data:
        cfg = replace(cfg, offset_x_mm=float(_number(data["offset_x_mm"], float, "offset_x_mm")))
    if "offset_y_mm" in data:
        cfg = replace(cfg, offset_y_mm=float(_number(data["offset_y_mm"], float, "offset_y_mm")))
    if "side_text" in data:
        cfg = replace(cfg, side_text=str(data["side_text"]))
    if "side_gap_mm" in data:
        cfg = replace(
            cfg, side_gap_mm=float(_number(data["side_gap_mm"], float, "side_gap_mm"))
        )
    if "column_offsets_mm" in data:
        raw = data["column_offsets_mm"]
        if not isinstance(raw, list):
            raise LabelError("column_offsets_mm must be a list of numbers")
        cfg = replace(
            cfg,
            column_offsets_mm=tuple(
                float(_number(value, float, "column_offsets_mm")) for value in raw
            ),
        )
    if "print_method" in data:
        cfg = replace(cfg, print_method=str(data["print_method"]).lower())
    if "print_mode" in data:
        cfg = replace(cfg, print_mode=str(data["print_mode"]).lower())
    for name in ("speed_ips", "darkness"):
        if name in data:
            raw = data[name]
            if isinstance(raw, str) and raw.strip().lower() in ("printer", "default", ""):
                cfg = replace(cfg, **{name: None})
            else:
                cfg = replace(cfg, **{name: int(_number(raw, int, name))})
    state_name = data.get("state_file")
    if state_name:
        state_path = Path(str(state_name))
        if not state_path.is_absolute():
            state_path = config_path.parent / state_path
        cfg = replace(cfg, state_file=state_path)

    validate_config(cfg)
    return cfg


def save_config(cfg: LabelConfig, path: Path | None = None) -> Path:
    """Write the current settings back to config.toml."""
    config_path = (path or DEFAULT_CONFIG).expanduser().resolve()
    q = lambda value: json.dumps(str(value))
    state_name = Path(cfg.state_file).name
    lines = [
        "# Serial label printer configuration (written by the GUI).",
        "",
        f"queue = {q(cfg.queue)}",
        f"width_mm = {cfg.width_mm:g}",
        f"height_mm = {cfg.height_mm:g}",
        f"dpi = {cfg.dpi}",
        f"columns = {cfg.columns}",
        f"rows = {cfg.rows}",
        "",
        f"prefix = {q(cfg.prefix)}",
        f"digits = {cfg.digits}",
        f"copies = {cfg.copies}",
        "",
        f"media = {q(cfg.media)}",
        f"orientation = {q(cfg.orientation)}",
        f"text_rotation = {cfg.text_rotation}",
        f"print_method = {q(cfg.print_method)}",
        f"print_mode = {q(cfg.print_mode)}",
        f"speed_ips = {cfg.speed_ips if cfg.speed_ips is not None else q('printer')}",
        f"darkness = {cfg.darkness if cfg.darkness is not None else q('printer')}",
        "",
        f"column_offsets_mm = {list(cfg.column_offsets_mm)}",
        f"offset_x_mm = {cfg.offset_x_mm:g}",
        f"offset_y_mm = {cfg.offset_y_mm:g}",
        f"side_text = {q(cfg.side_text)}",
        f"side_gap_mm = {cfg.side_gap_mm:g}",
        "",
        f"font = {q(cfg.font)}",
        f"barcode = {'true' if cfg.barcode else 'false'}",
        f"barcode_height = {cfg.barcode_height}",
        f"state_file = {q(state_name)}",
        "",
    ]
    config_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = config_path.with_suffix(config_path.suffix + ".tmp")
    tmp.write_text("\n".join(lines), encoding="utf-8")
    os.replace(tmp, config_path)
    return config_path


def validate_config(cfg: LabelConfig) -> None:
    if cfg.dpi not in (203, 300, 600):
        raise LabelError("dpi must be 203, 300 or 600")
    if not (10 <= cfg.width_mm <= 300 and 5 <= cfg.height_mm <= 300):
        raise LabelError("label size must be between 10-300 mm wide and 5-300 mm high")
    if not (1 <= cfg.digits <= 12):
        raise LabelError("digits must be between 1 and 12")
    if not (0 <= cfg.copies <= 999):
        raise LabelError("copies must be between 0 and 999")
    if not (1 <= cfg.columns <= 10 and 1 <= cfg.rows <= 10):
        raise LabelError("columns and rows must be between 1 and 10")
    if cfg.width_dots // cfg.columns < 80 or cfg.height_dots // cfg.rows < 60:
        raise LabelError("each label cell must be at least 10 x 7.5 mm")
    if cfg.media not in ("gap", "continuous", "mark"):
        raise LabelError("media must be 'gap', 'continuous' or 'mark'")
    if cfg.orientation not in ("normal", "inverted"):
        raise LabelError("orientation must be 'normal' or 'inverted'")
    if cfg.text_rotation not in (0, 90, 270):
        raise LabelError("text_rotation must be 0, 90 or 270")
    if len(cfg.column_offsets_mm) != cfg.columns:
        raise LabelError("column_offsets_mm needs one value per column")
    if len(cfg.side_text) > 12:
        raise LabelError("side_text must be 12 characters or fewer")
    if cfg.print_method not in ("transfer", "direct", "printer"):
        raise LabelError("print_method must be 'transfer', 'direct' or 'printer'")
    if cfg.print_mode not in ("graphic", "text"):
        raise LabelError("print_mode must be 'graphic' or 'text'")
    if cfg.speed_ips is not None and not (1 <= cfg.speed_ips <= 14):
        raise LabelError("speed_ips must be between 1 and 14, or 'printer'")
    if cfg.darkness is not None and not (0 <= cfg.darkness <= 30):
        raise LabelError("darkness must be between 0 and 30, or 'printer'")
    if cfg.barcode_height < 20:
        raise LabelError("barcode_height must be at least 20 dots")


def format_number(n: int, cfg: LabelConfig) -> str:
    if n < 0:
        raise LabelError("sequence numbers cannot be negative")
    return f"{cfg.prefix}{n:0{cfg.digits}d}"


# --- persistent state -------------------------------------------------------


def read_state(cfg: LabelConfig) -> dict[str, object]:
    path = Path(cfg.state_file)
    if not path.exists():
        return {"next": 1}
    try:
        with path.open(encoding="utf-8") as fh:
            data = json.load(fh)
        next_value = int(data.get("next", 1))
    except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
        raise LabelError(f"cannot read state file {path}: {exc}") from exc
    if next_value < 1:
        raise LabelError(f"state file {path} contains an invalid next number")
    return {"next": next_value, "last_printed": data.get("last_printed")}


def write_state(cfg: LabelConfig, next_value: int, last_printed: str) -> None:
    path = Path(cfg.state_file)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "next": int(next_value),
        "last_printed": last_printed,
        "updated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    fd, tmp_name = tempfile.mkstemp(prefix=".state-", suffix=".json", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2)
            fh.write("\n")
        os.replace(tmp_name, path)
    finally:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)


# --- ZPL --------------------------------------------------------------------


def _escape(value: str) -> str:
    """Escape characters that have special meaning inside ^FD data."""
    return value.replace("^", "^^").replace("~", "~~")


def _font_size(
    text: str,
    cfg: LabelConfig,
    box_width: int | None = None,
    box_height: int | None = None,
) -> tuple[int, int]:
    """Pick a font height/width that keeps the number inside its label cell."""
    usable_w = (box_width or cfg.width_dots) - 16
    usable_h = (box_height or cfg.height_dots) - 12
    if cfg.text_rotation in (90, 270):
        # Rotated text: the string runs along the cell height, glyph height
        # is constrained by the cell width.
        by_length = int(usable_h / (max(len(text), 1) * 0.62))
        by_thickness = int(usable_w * 1.15)
        height = max(14, min(by_length, by_thickness, 500))
        return height, max(10, int(height * 1.1))
    by_width = int(usable_w / (max(len(text), 1) * 0.70))
    by_height = int(usable_h * 0.62) if cfg.barcode else int(usable_h * 0.72)
    height = max(14, min(by_width, by_height, 500))
    # Zebra ^A0 accepts an explicit cell width. A 1.1 ratio fills the label
    # without the glyph overlap that starts above roughly 1.3.
    return height, max(10, int(height * 1.1))


def _cell_field(text: str, cfg: LabelConfig, x: int, y: int, cell_w: int, cell_h: int) -> str:
    escaped = _escape(text)
    if cfg.barcode:
        text_h, text_w = _font_size(text, cfg, cell_w, cell_h)
        text_h = min(text_h, max(18, int(cell_h * 0.28)))
        text_w = max(10, int(text_h * 1.1))
        barcode_h = min(cfg.barcode_height, max(20, cell_h - text_h - 16))
        return (
            f"^FO{x + 8},{y + 20}^FB{cell_w - 16},1,0,C,0"
            f"^A{cfg.font}N,{text_h},{text_w}^FD{escaped}^FS"
            f"^BY2,2,{barcode_h}"
            f"^FO{x + 16},{y + text_h + 28}^BCN,{barcode_h},Y,N,N^FD{escaped}^FS"
        )
    font_h, font_w = _font_size(text, cfg, cell_w, cell_h)
    if cfg.text_rotation in (90, 270):
        length = int(len(text) * 0.605 * font_h)
        ox = (
            x
            + (cell_w - font_h) // 2
            + round(cfg.offset_x_mm * cfg.dpi / 25.4)
        )
        y_offset = round(cfg.offset_y_mm * cfg.dpi / 25.4)
        if cfg.text_rotation == 90:
            oy = y + max(0, (cell_h - length) // 2) + y_offset
            direction = "R"
        else:
            oy = y + min(cell_h, (cell_h + length) // 2) + y_offset
            direction = "B"
        field = (
            f"^FO{ox},{oy}"
            f"^A{cfg.font}{direction},{font_h},{font_w}^FD{escaped}^FS"
        )
        if cfg.side_text:
            side = _escape(cfg.side_text)
            side_h = max(18, int(font_h * 0.62))
            side_w = max(10, int(side_h * 1.1))
            side_len = int(len(cfg.side_text) * 0.605 * side_h)
            side_x = ox + font_h + round(cfg.side_gap_mm * cfg.dpi / 25.4)
            side_y = oy + length // 2 - side_len // 2
            field += (
                f"^FO{side_x},{side_y}"
                f"^A{cfg.font}{direction},{side_h},{side_w}^FD{side}^FS"
            )
        return field
    top = y + max(0, (cell_h - font_h) // 2 - 2)
    return (
        f"^FO{x},{top}^FB{cell_w},1,0,C,0"
        f"^A{cfg.font}N,{font_h},{font_w}^FD{escaped}^FS"
    )


def build_zpl(numbers: Iterable[str], cfg: LabelConfig, copies: int | None = None) -> str:
    copies = cfg.copies if copies is None else copies
    width, height = cfg.width_dots, cfg.height_dots
    capacity = cfg.columns * cfg.rows
    if cfg.barcode and capacity > 1:
        raise LabelError("barcode mode needs columns = 1 and rows = 1")
    # ^MN: N = continuous, Y = non-continuous web/gap, M = mark.
    media = {"gap": "^MNY", "continuous": "^MNN", "mark": "^MNM"}[cfg.media]
    method = {"transfer": "^MTT", "direct": "^MTD", "printer": ""}[cfg.print_method]
    orientation = "^POI" if cfg.orientation == "inverted" else "^PON"
    settings = "".join(
        line + "\n"
        for line in (method, orientation, f"^PR{cfg.speed_ips}" if cfg.speed_ips else "")
        if line
    )
    header = f"~SD{cfg.darkness}\n" if cfg.darkness is not None else ""

    texts = list(numbers)
    pages = [texts[i : i + capacity] for i in range(0, len(texts), capacity)]
    labels: list[str] = []

    if cfg.print_mode == "graphic":
        graphic_settings = "".join(
            line + "\n"
            for line in (method, "^PON", f"^PR{cfg.speed_ips}" if cfg.speed_ips else "")
            if line
        )
        for page in pages:
            labels.append(
                "^XA\n"
                f"^PW{width}\n"
                f"^LL{height}\n"
                f"{media}\n"
                f"{graphic_settings}"
                "^LH0,0\n"
                f"{_graphic_page(page, cfg)}\n"
                f"^PQ{copies},0,1,N\n"
                "^XZ\n"
            )
        return header + "".join(labels)

    for page in pages:
        fields: list[str] = []
        for index, text in enumerate(page):
            visual_row, visual_col = divmod(index, cfg.columns)
            # ^POI rotates the whole page. Pre-rotate the cell coordinates so
            # the first number still appears top-left on the finished label.
            if cfg.orientation == "inverted":
                row = cfg.rows - 1 - visual_row
                col = cfg.columns - 1 - visual_col
            else:
                row, col = visual_row, visual_col
            x_offset = round(cfg.column_offsets_mm[col] * cfg.dpi / 25.4)
            fields.append(
                _cell_field(
                    text,
                    cfg,
                    col * (width // cfg.columns) + x_offset,
                    row * (height // cfg.rows),
                    width // cfg.columns,
                    height // cfg.rows,
                )
            )

        labels.append(
            "^XA\n"
            f"^PW{width}\n"
            f"^LL{height}\n"
            f"{media}\n"
            f"{settings}"
            "^LH0,0\n"
            "^CI28\n"
            + "\n".join(fields)
            + f"\n^PQ{copies},0,1,N\n"
            "^XZ\n"
        )
    return header + "".join(labels)


# --- printing ---------------------------------------------------------------


def _run(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(cmd, text=True, capture_output=True, **kwargs)  # type: ignore[arg-type]
    except FileNotFoundError as exc:
        raise LabelError(f"command not found: {cmd[0]}") from exc


def queue_exists(queue: str) -> bool:
    if shutil.which("lpstat") is None:
        return False
    result = _run(["lpstat", "-p", queue])
    return result.returncode == 0


def printer_ready(queue: str) -> tuple[bool, str]:
    if shutil.which("lp") is None:
        return False, "CUPS 'lp' command is not installed"
    if not queue_exists(queue):
        return False, f"CUPS queue '{queue}' does not exist (check: lpstat -p -d)"
    result = _run(["lpstat", "-p", queue])
    text = (result.stdout + result.stderr).strip()
    if "disabled" in text.lower():
        return False, f"queue '{queue}' is disabled:\n{text}"
    return True, text


def submit_zpl(zpl: str, cfg: LabelConfig, title: str, wait: int = 15) -> str:
    ready, detail = printer_ready(cfg.queue)
    if not ready:
        raise LabelError(detail)

    fd, tmp_name = tempfile.mkstemp(prefix="serial-labels-", suffix=".zpl")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            fh.write(zpl)
        result = _run(
            ["lp", "-d", cfg.queue, "-o", "raw", "-t", title, tmp_name],
        )
    finally:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)

    if result.returncode != 0:
        raise LabelError(f"lp failed: {(result.stderr or result.stdout).strip()}")
    output = (result.stdout or "").strip()
    match = re.search(r"request id is (\S+)", output)
    job_id = match.group(1) if match else output or "submitted"
    if wait > 0 and match:
        if not verify_job(cfg.queue, job_id, wait):
            print(
                f"warning: job {job_id} was accepted but is still pending; "
                f"check 'lpstat -o {cfg.queue}'",
                file=sys.stderr,
            )
    return job_id


def verify_job(queue: str, job_id: str, timeout: int = 15) -> bool:
    """Wait briefly for the queue to finish the job; return True if completed."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        active = _run(["lpstat", "-o", queue]).stdout
        if job_id not in active:
            completed = _run(["lpstat", "-W", "completed", "-o", queue]).stdout
            if job_id in completed:
                return True
            # Some CUPS versions rotate completed jobs very quickly.
            return True
        time.sleep(0.4)
    return False


# --- preview ----------------------------------------------------------------


def render_preview(
    numbers: str | Iterable[str],
    cfg: LabelConfig,
    out_path: Path,
    scale: int = 3,
    repeat: int = 1,
) -> Path:
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError as exc:  # pragma: no cover - optional dependency
        raise LabelError("preview needs Pillow (pip install pillow)") from exc

    texts = [numbers] if isinstance(numbers, str) else list(numbers)
    capacity = cfg.columns * cfg.rows
    texts = texts[:capacity]
    width, height = cfg.width_dots * scale, cfg.height_dots * scale
    image = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(image)

    candidates = [
        "/usr/share/fonts/truetype/liberation/LiberationSansNarrow-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "C:/Windows/Fonts/arialbd.ttf",
    ]
    font_path = next((p for p in candidates if Path(p).exists()), None)

    def fitted(size: int) -> "ImageFont.FreeTypeFont | ImageFont.ImageFont":
        if font_path:
            return ImageFont.truetype(font_path, size)
        return ImageFont.load_default()

    def draw_cell(text: str, box_x: int, box_y: int, box_w: int, box_h: int) -> None:
        zpl_h, _ = _font_size(text, cfg, box_w // scale, box_h // scale)
        if cfg.barcode:
            zpl_h = min(zpl_h, max(18, int(cfg.height_dots * 0.28)))
        # Zebra's font is wider than a normal text font; the narrow preview
        # face plus this factor approximates the printed size.
        font_size = max(10, int(zpl_h * 1.32 * scale))
        font = fitted(font_size)
        box = draw.textbbox((0, 0), text, font=font)
        text_w, text_h = box[2] - box[0], box[3] - box[1]
        if text_w > box_w * 0.94:
            font_size = max(8, int(font_size * (box_w * 0.94 / text_w)))
            font = fitted(font_size)
            box = draw.textbbox((0, 0), text, font=font)
            text_w, text_h = box[2] - box[0], box[3] - box[1]

        if cfg.text_rotation in (90, 270):
            layer = Image.new("L", (text_w, text_h), 0)
            ImageDraw.Draw(layer).text(
                (-box[0], -box[1]), text, font=font, fill=255
            )
            rotated = layer.rotate(-90 if cfg.text_rotation == 90 else 90, expand=True)
            if rotated.width > box_w * 0.94 or rotated.height > box_h * 0.94:
                factor = min(
                    box_w * 0.94 / rotated.width, box_h * 0.94 / rotated.height
                )
                rotated = rotated.resize(
                    (max(1, int(rotated.width * factor)), max(1, int(rotated.height * factor)))
                )
            paste_x = (
                box_x
                + (box_w - rotated.width) // 2
                + round(cfg.offset_x_mm * cfg.dpi / 25.4) * scale
            )
            paste_y = (
                box_y
                + (box_h - rotated.height) // 2
                + round(cfg.offset_y_mm * cfg.dpi / 25.4) * scale
            )
            image.paste("black", (paste_x, paste_y), rotated)
            if cfg.side_text:
                side_h = max(18, int(zpl_h * 0.62))
                side_font = fitted(max(8, int(side_h * 1.32 * scale)))
                side_box = draw.textbbox((0, 0), cfg.side_text, font=side_font)
                sw, sh = side_box[2] - side_box[0], side_box[3] - side_box[1]
                side_layer = Image.new("L", (sw, sh), 0)
                ImageDraw.Draw(side_layer).text(
                    (-side_box[0], -side_box[1]), cfg.side_text, font=side_font, fill=255
                )
                side_rot = side_layer.rotate(
                    -90 if cfg.text_rotation == 90 else 90, expand=True
                )
                side_x = paste_x + rotated.width + round(cfg.side_gap_mm * cfg.dpi / 25.4) * scale
                side_y = paste_y + (rotated.height - side_rot.height) // 2
                image.paste("black", (side_x, side_y), side_rot)
            return

        if cfg.barcode:
            text_x = box_x + (box_w - text_w) / 2
            draw.text(
                (text_x, box_y + 20 * scale - box[1]), text, font=font, fill="black"
            )
            barcode_top = box_y + 20 * scale + text_h + 8 * scale
            barcode_h = min(
                cfg.barcode_height * scale, box_y + box_h - barcode_top - 10 * scale
            )
            margin = 16 * scale
            # Simple visual stand-in for the Code 128 symbol.
            draw.rectangle(
                [box_x + margin, barcode_top, box_x + box_w - margin, barcode_top + barcode_h],
                outline="black",
                width=max(1, scale),
            )
            step = max(3, 2 * scale)
            x = box_x + margin + 4 * scale
            while x < box_x + box_w - margin - 3 * scale:
                bar_w = (x // step) % 3 + 1
                draw.rectangle(
                    [
                        x,
                        barcode_top + 4 * scale,
                        x + bar_w,
                        barcode_top + barcode_h - 4 * scale,
                    ],
                    fill="black",
                )
                x += bar_w + step
        else:
            draw.text(
                (
                    box_x + (box_w - text_w) / 2,
                    box_y + (box_h - text_h) / 2 - box[1],
                ),
                text,
                font=font,
                fill="black",
            )

    cell_w = cfg.width_dots // cfg.columns
    cell_h = cfg.height_dots // cfg.rows
    for index, text in enumerate(texts):
        visual_row, visual_col = divmod(index, cfg.columns)
        if cfg.orientation == "inverted":
            row = cfg.rows - 1 - visual_row
            col = cfg.columns - 1 - visual_col
        else:
            row, col = visual_row, visual_col
        x_offset = round(cfg.column_offsets_mm[col] * cfg.dpi / 25.4) * scale
        draw_cell(
            text,
            col * cell_w * scale + x_offset,
            row * cell_h * scale,
            cell_w * scale,
            cell_h * scale,
        )

    if cfg.orientation == "inverted":
        image = image.rotate(180)
    if repeat > 1:
        tiled = Image.new("RGB", (image.width, image.height * repeat), "white")
        for index in range(repeat):
            tiled.paste(image, (0, index * image.height))
        image = tiled
    out_path.parent.mkdir(parents=True, exist_ok=True)
    image.save(out_path, dpi=(cfg.dpi, cfg.dpi))
    return out_path


def render_page_image(numbers: str | Iterable[str], cfg: LabelConfig, scale: int = 1):
    """Render one ZPL label row to a PIL image at printer resolution."""
    fd, tmp_name = tempfile.mkstemp(prefix="label-render-", suffix=".png")
    os.close(fd)
    path = Path(tmp_name)
    try:
        render_preview(numbers, cfg, path, scale=scale, repeat=1)
        from PIL import Image

        return Image.open(path).copy()
    finally:
        if path.exists():
            path.unlink()


def _graphic_zpl(image, x: int = 0, y: int = 0) -> str:
    """Return a ^GFA field for a 1-bit label image (ZPL black = 1)."""
    width, height = image.size
    bytes_per_row = (width + 7) // 8
    pixels = image.convert("L").load()
    data = bytearray()
    for y in range(height):
        for byte_index in range(bytes_per_row):
            value = 0
            for bit in range(8):
                x = byte_index * 8 + bit
                if x < width and pixels[x, y] < 160:
                    value |= 1 << (7 - bit)
            data.append(value)
    return (
        f"^FO{x},{y}^GFA,{len(data)},{bytes_per_row},{height},"
        f"{data.hex().upper()}^FS"
    )


def _graphic_page(numbers: list[str], cfg: LabelConfig) -> str:
    image = render_page_image(numbers, cfg, scale=1)
    cell_w = cfg.width_dots // cfg.columns
    cell_h = cfg.height_dots // cfg.rows
    fields = []
    for index in range(len(numbers)):
        row, col = divmod(index, cfg.columns)
        cell = image.crop(
            (col * cell_w, row * cell_h, (col + 1) * cell_w, (row + 1) * cell_h)
        )
        fields.append(_graphic_zpl(cell, col * cell_w, row * cell_h))
    return "".join(fields)


# --- CLI --------------------------------------------------------------------


def _add_layout_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--prefix", help="text before every number (default from config)")
    parser.add_argument("--digits", type=int, help="zero-padding width (default 5)")
    parser.add_argument("--width", type=float, metavar="MM", help="label width in mm")
    parser.add_argument("--height", type=float, metavar="MM", help="label height in mm")
    parser.add_argument("--queue", help="CUPS queue name")
    parser.add_argument("--copies", type=int, help="copies per number")
    parser.add_argument("--barcode", action="store_true", help="also print a Code 128 barcode")
    parser.add_argument("--media", choices=["gap", "continuous", "mark"], help="media tracking")
    parser.add_argument("--config", type=Path, help="alternative config.toml")


def _apply_overrides(cfg: LabelConfig, args: argparse.Namespace) -> LabelConfig:
    changes: dict[str, object] = {}
    for name in ("prefix", "digits", "queue", "copies", "media"):
        value = getattr(args, name, None)
        if value is not None:
            changes[name] = value
    if getattr(args, "width", None) is not None:
        changes["width_mm"] = args.width
    if getattr(args, "height", None) is not None:
        changes["height_mm"] = args.height
    if getattr(args, "barcode", False):
        changes["barcode"] = True
    cfg = replace(cfg, **changes)
    validate_config(cfg)
    return cfg


def _next_from_args(cfg: LabelConfig, start: int | None) -> int:
    if start is not None:
        if start < 1:
            raise LabelError("start must be 1 or greater")
        return start
    return int(read_state(cfg)["next"])


def cmd_print(args: argparse.Namespace) -> int:
    cfg = _apply_overrides(load_config(args.config), args)
    count = args.count if args.count is not None else cfg.columns * cfg.rows
    if count < 1:
        raise LabelError("count must be 1 or greater")
    current_next = int(read_state(cfg)["next"])
    start = _next_from_args(cfg, args.start)
    if args.start is not None and start < current_next:
        print(
            f"warning: start {start} is below the saved next number {current_next}; "
            "this will re-use numbers",
            file=sys.stderr,
        )
    numbers = [format_number(n, cfg) for n in range(start, start + count)]
    zpl = build_zpl(numbers, cfg)

    if args.zpl:
        Path(args.zpl).write_text(zpl, encoding="utf-8")
        print(f"ZPL written to {args.zpl}")

    if args.preview:
        path = render_preview(numbers, cfg, Path(args.preview))
        print(f"Preview written to {path}")

    capacity = cfg.columns * cfg.rows
    pages = (count + capacity - 1) // capacity
    if args.dry_run:
        print(
            f"Dry run: would print {count} value(s) x {cfg.copies} copies "
            f"on {pages} row(s), {numbers[0]} .. {numbers[-1]}"
        )
        print(
            f"Queue: {cfg.queue}  Size: {cfg.width_mm:g}x{cfg.height_mm:g} mm  "
            f"Grid: {cfg.columns}x{cfg.rows} ({capacity} per page)"
        )
        if count % capacity:
            print(f"Last page: {capacity - count % capacity} cell(s) left blank")
        return 0

    title = f"serial labels {numbers[0]}-{numbers[-1]}" if count > 1 else f"serial label {numbers[0]}"
    job_id = submit_zpl(zpl, cfg, title, wait=0 if args.no_wait else 15)
    last = numbers[-1]
    if args.no_advance:
        print(
            f"Printed {count} value(s) x {cfg.copies} copies on {pages} row(s): "
            f"{numbers[0]} .. {last} (state unchanged)"
        )
    else:
        write_state(cfg, start + count, last)
        print(
            f"Printed {count} value(s) x {cfg.copies} copies on {pages} row(s): {numbers[0]} .. {last}"
        )
        print(f"Next number: {format_number(start + count, cfg)}")
    print(f"CUPS job: {job_id}")
    return 0


def cmd_preview(args: argparse.Namespace) -> int:
    cfg = _apply_overrides(load_config(args.config), args)
    start = _next_from_args(cfg, args.start)
    count = args.count if args.count is not None else cfg.columns * cfg.rows
    if count < 1:
        raise LabelError("count must be 1 or greater")
    numbers = [format_number(n, cfg) for n in range(start, start + count)]
    out = Path(args.out or "label_preview.png")
    path = render_preview(numbers, cfg, out, scale=args.scale)
    print(
        f"Preview: {path} ({cfg.width_dots}x{cfg.height_dots} dots, "
        f"{cfg.columns}x{cfg.rows} grid, {numbers[0]} .. {numbers[-1]})"
    )
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    cfg = _apply_overrides(load_config(args.config), args)
    state = read_state(cfg)
    print(f"Queue:       {cfg.queue}")
    ready, detail = printer_ready(cfg.queue)
    print(f"Printer:     {'ready' if ready else 'NOT READY'}")
    if detail:
        print(f"             {detail.splitlines()[0]}")
    print(f"Row size:    {cfg.width_mm:g} x {cfg.height_mm:g} mm "
          f"({cfg.width_dots} x {cfg.height_dots} dots @ {cfg.dpi} dpi)")
    print(
        f"Grid:        {cfg.columns} x {cfg.rows} "
        f"({cfg.columns * cfg.rows} labels per row, "
        f"~{cfg.width_mm / cfg.columns:.1f} x {cfg.height_mm / cfg.rows:.1f} mm each)"
    )
    print(f"Prefix:      {cfg.prefix!r}   digits: {cfg.digits}   copies: {cfg.copies}")
    print(
        f"Media:       {cfg.media}   method: {cfg.print_method}   "
        f"orientation: {cfg.orientation}"
    )
    print(
        f"Speed:       {cfg.speed_ips if cfg.speed_ips else 'printer'} ips   "
        f"darkness: {cfg.darkness if cfg.darkness is not None else 'printer'}"
    )
    print(f"Next number: {format_number(int(state['next']), cfg)}")
    if state.get("last_printed"):
        print(f"Last printed: {state['last_printed']}")
    print(f"State file:  {cfg.state_file}")
    return 0 if ready else 1


def cmd_reset(args: argparse.Namespace) -> int:
    cfg = _apply_overrides(load_config(args.config), args)
    if args.next < 1:
        raise LabelError("next must be 1 or greater")
    if not args.yes:
        answer = input(
            f"Set next number to {format_number(args.next, cfg)}? [y/N] "
        ).strip().lower()
        if answer not in ("y", "yes"):
            print("Cancelled.")
            return 1
    write_state(cfg, args.next, "")
    print(f"Next number set to {format_number(args.next, cfg)}")
    return 0


def cmd_test(args: argparse.Namespace) -> int:
    cfg = _apply_overrides(load_config(args.config), args)
    text = args.text or "TEST-LABEL"
    zpl = build_zpl([text] * (cfg.columns * cfg.rows), cfg, copies=1)
    job_id = submit_zpl(zpl, cfg, "serial label printer test", wait=15)
    print(
        f"Test row sent to {cfg.queue}: {text} in "
        f"{cfg.columns}x{cfg.rows} cells"
    )
    print(f"CUPS job: {job_id}")
    return 0


def _interactive() -> int:
    cfg = load_config()
    state = read_state(cfg)
    print("Sequential label printer")
    print(f"Queue {cfg.queue}, label {cfg.width_mm:g}x{cfg.height_mm:g} mm")
    prefix = input(f"Prefix [{cfg.prefix}]: ").strip() or cfg.prefix
    start_raw = input(f"Start number [{state['next']}]: ").strip()
    count_raw = input(f"How many labels [{cfg.columns * cfg.rows}]: ").strip()
    prefix_cfg = replace(cfg, prefix=prefix)
    validate_config(prefix_cfg)
    start = int(start_raw) if start_raw else int(state["next"])
    count = int(count_raw) if count_raw else cfg.columns * cfg.rows
    if start < 1 or count < 1:
        raise LabelError("start and count must be 1 or greater")
    numbers = [format_number(n, prefix_cfg) for n in range(start, start + count)]
    preview_path = Path("label_preview.png")
    render_preview(numbers, prefix_cfg, preview_path)
    print(f"Preview: {preview_path.resolve()}")
    print(f"Will print: {numbers[0]} .. {numbers[-1]} ({count} label(s))")
    answer = input("Print now? [Y/n] ").strip().lower()
    if answer not in ("", "y", "yes"):
        print("Cancelled.")
        return 1
    zpl = build_zpl(numbers, prefix_cfg)
    job_id = submit_zpl(zpl, prefix_cfg, f"serial labels {numbers[0]}-{numbers[-1]}")
    write_state(prefix_cfg, start + count, numbers[-1])
    print(f"Printed {count} value(s) x {prefix_cfg.copies} copies. Next number: {format_number(start + count, prefix_cfg)}")
    print(f"CUPS job: {job_id}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="serial_labels.py",
        description="Print sequential numbers on a Zebra label printer.",
        epilog="Run with no command for an interactive prompt.",
    )
    sub = parser.add_subparsers(dest="command")

    p_print = sub.add_parser("print", help="print the next sequential labels")
    p_print.add_argument("--start", type=int, help="override the starting number")
    p_print.add_argument(
        "--count",
        type=int,
        default=None,
        help="number of labels (default: one full page)",
    )
    p_print.add_argument("--dry-run", action="store_true", help="show what would be printed")
    p_print.add_argument("--no-advance", action="store_true", help="do not update the next number")
    p_print.add_argument("--no-wait", action="store_true", help="do not wait for the queue")
    p_print.add_argument("--zpl", metavar="FILE", help="also save the generated ZPL")
    p_print.add_argument("--preview", metavar="PNG", help="also write a PNG preview")
    _add_layout_args(p_print)
    p_print.set_defaults(func=cmd_print)

    p_preview = sub.add_parser("preview", help="render a PNG preview without printing")
    p_preview.add_argument("--start", type=int, help="first number to preview")
    p_preview.add_argument(
        "--count", type=int, default=None, help="labels to preview (default: one page)"
    )
    p_preview.add_argument("--out", metavar="PNG", default="label_preview.png")
    p_preview.add_argument("--scale", type=int, default=3, help="pixels per dot (default 3)")
    _add_layout_args(p_preview)
    p_preview.set_defaults(func=cmd_preview)

    p_status = sub.add_parser("status", help="show printer and sequence status")
    _add_layout_args(p_status)
    p_status.set_defaults(func=cmd_status)

    p_reset = sub.add_parser("reset", help="set the next sequence number")
    p_reset.add_argument("--next", type=int, required=True, metavar="N")
    p_reset.add_argument("--yes", action="store_true", help="skip confirmation")
    _add_layout_args(p_reset)
    p_reset.set_defaults(func=cmd_reset)

    p_test = sub.add_parser("test", help="print one non-sequence test label")
    p_test.add_argument("--text", default="TEST-LABEL")
    _add_layout_args(p_test)
    p_test.set_defaults(func=cmd_test)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command is None:
            if sys.stdin.isatty():
                return _interactive()
            parser.print_help()
            return 2
        if args.command == "preview" and args.scale < 1:
            raise LabelError("scale must be 1 or greater")
        return int(args.func(args))
    except LabelError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\ncancelled", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
