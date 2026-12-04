#!/usr/bin/env python3
"""Graphical front end for the Zebra sequential label printer."""

from __future__ import annotations

import tkinter as tk
from dataclasses import replace
from pathlib import Path
from tkinter import messagebox, ttk

from PIL import Image

import serial_labels as sl

APP_DIR = Path(__file__).resolve().parent
PREVIEW_FILE = APP_DIR / "gui-preview.png"
DISPLAY_FILE = APP_DIR / "gui-preview-display.png"


class LabelApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("Serial Label Printer")
        self.root.geometry("1180x880")
        self.root.minsize(980, 640)

        self.cfg = sl.load_config()
        state = sl.read_state(self.cfg)
        self.drag_start: tuple[int, int] | None = None
        self.drag_col = 0
        self.drag_x0 = 0.0
        self.drag_y0 = 0.0
        self.display_scale = 1.0
        self.image_origin = (0, 0)
        self.preview_photo: tk.PhotoImage | None = None
        self._preview_job: str | None = None
        self._resize_job: str | None = None

        self._build_variables(state)
        self._build_ui()
        self.root.after(150, self.refresh_preview)

    # ------------------------------------------------------------------ UI
    def _build_variables(self, state: dict[str, object]) -> None:
        c = self.cfg
        self.prefix_var = tk.StringVar(value=c.prefix)
        self.start_var = tk.IntVar(value=int(state["next"]))
        self.count_var = tk.IntVar(value=c.columns * c.rows)
        self.copies_var = tk.IntVar(value=c.copies)
        self.columns_var = tk.IntVar(value=c.columns)
        self.rows_var = tk.IntVar(value=c.rows)
        self.width_var = tk.DoubleVar(value=c.width_mm)
        self.height_var = tk.DoubleVar(value=c.height_mm)
        self.rotation_var = tk.IntVar(value=c.text_rotation)
        self.side_var = tk.StringVar(value=c.side_text)
        self.gap_var = tk.DoubleVar(value=c.side_gap_mm)
        self.offx_var = tk.DoubleVar(value=c.offset_x_mm)
        self.offy_var = tk.DoubleVar(value=c.offset_y_mm)
        self.queue_var = tk.StringVar(value=c.queue)
        self.status_var = tk.StringVar(value="")
        self.hint_var = tk.StringVar(
            value="Drag a number left/right to move its column; drag up/down to move all rows."
        )
        self.col_offset_vars = [
            tk.DoubleVar(value=(c.column_offsets_mm[i] if i < len(c.column_offsets_mm) else 0.0))
            for i in range(3)
        ]

    def _build_ui(self) -> None:
        style = ttk.Style()
        style.configure("Heading.TLabel", font=("TkDefaultFont", 11, "bold"))

        outer = ttk.Frame(self.root, padding=10)
        outer.pack(fill="both", expand=True)

        left = ttk.Frame(outer, width=340)
        left.pack(side="left", fill="y", padx=(0, 12))
        left.pack_propagate(False)

        right = ttk.Frame(outer)
        right.pack(side="left", fill="both", expand=True)

        # --- number values -------------------------------------------------
        numbers = ttk.LabelFrame(left, text="Numbers", padding=8)
        numbers.pack(fill="x", pady=(0, 8))
        self._field(numbers, 0, "Prefix", ttk.Entry(numbers, textvariable=self.prefix_var, width=18))
        self._field(numbers, 1, "Start", ttk.Spinbox(numbers, from_=1, to=999999, textvariable=self.start_var, width=10))
        self._field(numbers, 2, "Labels", ttk.Spinbox(numbers, from_=1, to=60, textvariable=self.count_var, width=10))
        self._field(numbers, 3, "Copies", ttk.Spinbox(numbers, from_=1, to=20, textvariable=self.copies_var, width=10))

        # --- geometry ------------------------------------------------------
        geometry = ttk.LabelFrame(left, text="Sticker layout", padding=8)
        geometry.pack(fill="x", pady=(0, 8))
        self._field(geometry, 0, "Columns", ttk.Spinbox(geometry, from_=1, to=6, textvariable=self.columns_var, width=8))
        self._field(geometry, 1, "Rows", ttk.Spinbox(geometry, from_=1, to=6, textvariable=self.rows_var, width=8))
        self._field(geometry, 2, "Width mm", ttk.Spinbox(geometry, from_=10, to=300, increment=0.1, textvariable=self.width_var, width=8))
        self._field(geometry, 3, "Height mm", ttk.Spinbox(geometry, from_=5, to=300, increment=0.1, textvariable=self.height_var, width=8))
        self._field(
            geometry,
            4,
            "Rotation",
            ttk.Combobox(geometry, values=(0, 90, 270), state="readonly", textvariable=self.rotation_var, width=6),
        )
        self._field(geometry, 5, "Side text", ttk.Entry(geometry, textvariable=self.side_var, width=12))
        self._field(geometry, 6, "Side gap", ttk.Spinbox(geometry, from_=0, to=20, increment=0.1, textvariable=self.gap_var, width=8))

        # --- offsets -------------------------------------------------------
        offsets = ttk.LabelFrame(left, text="Graphical position (mm)", padding=8)
        offsets.pack(fill="x", pady=(0, 8))
        self._field(offsets, 0, "All X", self._offset_spin(offsets, self.offx_var))
        self._field(offsets, 1, "All Y", self._offset_spin(offsets, self.offy_var))
        self.col_labels = []
        for index in range(3):
            spin = self._offset_spin(offsets, self.col_offset_vars[index])
            self._field(offsets, 2 + index, f"Column {index + 1}", spin)
            self.col_labels.append(spin)
        ttk.Button(offsets, text="Reset offsets", command=self.reset_offsets).grid(
            row=6, column=0, columnspan=2, sticky="w", pady=(6, 0)
        )

        # --- printer -------------------------------------------------------
        printer = ttk.LabelFrame(left, text="Printer", padding=8)
        printer.pack(fill="x", pady=(0, 8))
        self._field(printer, 0, "Queue", ttk.Entry(printer, textvariable=self.queue_var, width=24))
        self.printer_status = ttk.Label(printer, text="", wraplength=290, justify="left")
        self.printer_status.grid(row=1, column=0, columnspan=2, sticky="w", pady=(4, 0))
        self.update_printer_status()

        # --- actions -------------------------------------------------------
        actions = ttk.Frame(left)
        actions.pack(fill="x", pady=(4, 0))
        ttk.Button(actions, text="Preview", command=self.refresh_preview).grid(row=0, column=0, sticky="ew", padx=2, pady=2)
        ttk.Button(actions, text="Print", command=self.print_labels).grid(row=0, column=1, sticky="ew", padx=2, pady=2)
        ttk.Button(actions, text="Test row", command=self.print_test).grid(row=1, column=0, sticky="ew", padx=2, pady=2)
        ttk.Button(actions, text="Save settings", command=self.save_settings).grid(row=1, column=1, sticky="ew", padx=2, pady=2)
        actions.columnconfigure(0, weight=1)
        actions.columnconfigure(1, weight=1)

        # --- preview -------------------------------------------------------
        preview_frame = ttk.LabelFrame(right, text="Preview", padding=8)
        preview_frame.pack(fill="both", expand=True)
        self.canvas = tk.Canvas(preview_frame, background="#e9e9e9", highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<ButtonPress-1>", self.on_press)
        self.canvas.bind("<B1-Motion>", self.on_drag)
        self.canvas.bind("<ButtonRelease-1>", self.on_release)
        self.canvas.bind("<Configure>", self._on_resize)

        ttk.Label(preview_frame, textvariable=self.hint_var, foreground="#555").pack(anchor="w", pady=(6, 0))
        ttk.Label(self.root, textvariable=self.status_var, anchor="w").pack(fill="x", padx=12, pady=(0, 6))

    @staticmethod
    def _offset_spin(parent: ttk.Frame, var: tk.DoubleVar) -> ttk.Spinbox:
        return ttk.Spinbox(
            parent, from_=-50, to=50, increment=0.5, textvariable=var, width=8
        )

    @staticmethod
    def _field(parent: ttk.Frame, row: int, label: str, widget: tk.Widget) -> None:
        ttk.Label(parent, text=label).grid(row=row, column=0, sticky="w", pady=2)
        widget.grid(row=row, column=1, sticky="w", pady=2, padx=(8, 0))

    # ------------------------------------------------------------- config
    def collect_config(self) -> sl.LabelConfig:
        c = self.cfg
        columns = max(1, int(self.columns_var.get()))
        offsets = tuple(
            float(self.col_offset_vars[i].get()) if i < columns else 0.0
            for i in range(columns)
        )
        cfg = replace(
            c,
            prefix=self.prefix_var.get(),
            copies=max(1, int(self.copies_var.get())),
            columns=columns,
            rows=max(1, int(self.rows_var.get())),
            width_mm=float(self.width_var.get()),
            height_mm=float(self.height_var.get()),
            text_rotation=int(self.rotation_var.get()),
            side_text=self.side_var.get(),
            side_gap_mm=float(self.gap_var.get()),
            offset_x_mm=float(self.offx_var.get()),
            offset_y_mm=float(self.offy_var.get()),
            column_offsets_mm=offsets,
            queue=self.queue_var.get().strip(),
        )
        sl.validate_config(cfg)
        return cfg

    def _numbers(self, cfg: sl.LabelConfig) -> list[str]:
        start = max(1, int(self.start_var.get()))
        count = max(1, int(self.count_var.get()))
        return [sl.format_number(n, cfg) for n in range(start, start + count)]

    # ------------------------------------------------------------ preview
    def _on_resize(self, event: tk.Event) -> None:
        if self._resize_job is not None:
            self.root.after_cancel(self._resize_job)
        self._resize_job = self.root.after(150, self.refresh_preview)

    def refresh_preview(self) -> None:
        try:
            cfg = self.collect_config()
            numbers = self._numbers(cfg)
            sl.render_preview(
                numbers,
                cfg,
                PREVIEW_FILE,
                scale=3,
                repeat=max(1, cfg.copies),
            )
        except Exception as exc:  # noqa: BLE001 - shown in the UI
            self.status_var.set(f"Preview error: {exc}")
            return

        image = Image.open(PREVIEW_FILE)
        cw = max(200, self.canvas.winfo_width() - 16)
        ch = max(160, self.canvas.winfo_height() - 16)
        ratio = min(cw / image.width, ch / image.height, 1.0)
        display = image.resize(
            (max(1, int(image.width * ratio)), max(1, int(image.height * ratio))),
            Image.Resampling.LANCZOS,
        )
        display.save(DISPLAY_FILE)
        self.preview_photo = tk.PhotoImage(file=str(DISPLAY_FILE))
        self.canvas.delete("all")
        ox = (self.canvas.winfo_width() - display.width) // 2
        oy = (self.canvas.winfo_height() - display.height) // 2
        self.image_origin = (ox, oy)
        self.display_scale = display.width / cfg.width_dots
        self.canvas.create_image(ox, oy, anchor="nw", image=self.preview_photo)

        # Sticker outlines, then the copy separator.
        cell_w = display.width / cfg.columns
        copy_h = display.height / cfg.copies
        for copy_index in range(cfg.copies):
            for col in range(cfg.columns):
                self.canvas.create_rectangle(
                    ox + col * cell_w + 2,
                    oy + copy_index * copy_h + 2,
                    ox + (col + 1) * cell_w - 2,
                    oy + (copy_index + 1) * copy_h - 2,
                    outline="#c9c9c9",
                    dash=(2, 3),
                )
        if cfg.copies > 1:
            y = oy + copy_h
            self.canvas.create_line(ox, y, ox + display.width, y, fill="#d0b84a", dash=(4, 3))

        self.status_var.set(
            f"{cfg.columns}x{cfg.rows} stickers, {cfg.copies} copies, "
            f"{cfg.width_mm:g}x{cfg.height_mm:g} mm, rotation {cfg.text_rotation}°"
        )

    # --------------------------------------------------------------- drag
    def canvas_width_for(self, cfg: sl.LabelConfig) -> int:
        return int(cfg.width_dots * self.display_scale)

    def canvas_height_for(self, cfg: sl.LabelConfig) -> int:
        return int(cfg.height_dots * self.display_scale * max(1, cfg.copies))

    def on_press(self, event: tk.Event) -> None:
        try:
            cfg = self.collect_config()
        except Exception:
            return
        ox, oy = self.image_origin
        width = self.canvas_width_for(cfg)
        height = self.canvas_height_for(cfg)
        if not (ox <= event.x <= ox + width and oy <= event.y <= oy + height):
            return
        self.drag_start = (event.x, event.y)
        self.drag_x0 = float(self.offx_var.get())
        self.drag_y0 = float(self.offy_var.get())
        self.drag_col = min(
            cfg.columns - 1,
            max(0, int((event.x - ox) / max(1.0, width / cfg.columns))),
        )
        self.hint_var.set(
            f"Dragging column {self.drag_col + 1}; vertical moves all rows."
        )

    def on_drag(self, event: tk.Event) -> None:
        if self.drag_start is None:
            return
        dx_px = event.x - self.drag_start[0]
        dy_px = event.y - self.drag_start[1]
        mm_per_px = 25.4 / (self.cfg.dpi * max(0.001, self.display_scale))
        dx_mm = dx_px * mm_per_px
        dy_mm = dy_px * mm_per_px

        base_col = self.cfg.column_offsets_mm
        current = float(self.col_offset_vars[self.drag_col].get())
        original = base_col[self.drag_col] if self.drag_col < len(base_col) else 0.0
        # The drag starts from the value shown in the spinbox.
        self.col_offset_vars[self.drag_col].set(round(current + dx_mm, 1))
        self.offy_var.set(round(float(self.offy_var.get()) + dy_mm, 1))
        self.drag_start = (event.x, event.y)
        self.status_var.set(
            f"Column {self.drag_col + 1} X {self.col_offset_vars[self.drag_col].get():+.1f} mm, "
            f"all Y {self.offy_var.get():+.1f} mm"
        )
        if self._preview_job is not None:
            self.root.after_cancel(self._preview_job)
        self._preview_job = self.root.after(120, self.refresh_preview)

    def on_release(self, event: tk.Event) -> None:
        if self.drag_start is not None:
            self.drag_start = None
            self.hint_var.set(
                "Drag a number left/right to move its column; drag up/down to move all rows."
            )
            self.refresh_preview()

    def reset_offsets(self) -> None:
        self.offx_var.set(0.0)
        self.offy_var.set(0.0)
        for var in self.col_offset_vars:
            var.set(0.0)
        self.refresh_preview()

    # ------------------------------------------------------------ actions
    def update_printer_status(self) -> None:
        try:
            ready, detail = sl.printer_ready(self.queue_var.get())
        except Exception as exc:  # noqa: BLE001
            ready, detail = False, str(exc)
        self.printer_status.configure(
            text=("Printer ready" if ready else "Printer not ready") + (f" — {detail.splitlines()[0]}" if detail else "")
        )

    def _print(self, texts: list[str], cfg: sl.LabelConfig, advance: bool) -> None:
        if not texts:
            return
        zpl = sl.build_zpl(texts, cfg)
        title = f"serial labels {texts[0]}"
        job = sl.submit_zpl(zpl, cfg, title)
        if advance:
            start = max(1, int(self.start_var.get()))
            sl.write_state(cfg, start + len(texts), texts[-1])
            self.start_var.set(start + len(texts))
        self.status_var.set(f"Printed {len(texts)} value(s) x {cfg.copies} copies — {job}")
        messagebox.showinfo(
            "Label printer",
            f"Sent {len(texts)} value(s) x {cfg.copies} copies to {cfg.queue}.\\n\\nCUPS job: {job}",
        )

    def print_labels(self) -> None:
        try:
            cfg = self.collect_config()
            texts = self._numbers(cfg)
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("Label printer", str(exc))
            return
        answer = messagebox.askyesno(
            "Print labels",
            f"Print {len(texts)} value(s) x {cfg.copies} copies?\\n\\n"
            f"{texts[0]} .. {texts[-1]}",
        )
        if not answer:
            return
        try:
            self._print(texts, cfg, advance=True)
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("Print failed", str(exc))

    def print_test(self) -> None:
        try:
            cfg = self.collect_config()
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("Label printer", str(exc))
            return
        try:
            self._print(["TEST"] * (cfg.columns * cfg.rows), cfg, advance=False)
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("Print failed", str(exc))

    def save_settings(self) -> None:
        try:
            cfg = self.collect_config()
            path = sl.save_config(cfg)
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("Save failed", str(exc))
            return
        self.cfg = cfg
        self.status_var.set(f"Saved settings to {path}")
        messagebox.showinfo("Saved", f"Settings saved to:\\n{path}")


def main() -> int:
    root = tk.Tk()
    LabelApp(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
