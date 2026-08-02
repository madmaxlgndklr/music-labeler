#!/usr/bin/env python3
"""cdtag GUI — a double-click front end for the cdtag tagger.

Pick a music folder, choose options, Preview to see what would change, then
Tag Files to write metadata, cover art, and rename. All the real work lives in
cdtag.run_job(); this module is only the window and a worker thread.
"""
from __future__ import annotations

import queue
import sys
import threading
import tkinter as tk
from tkinter import ttk, filedialog, scrolledtext

import cdtag

DONE = "__done__"


class _QueueWriter:
    """A file-like object that forwards written text to a thread-safe queue."""

    def __init__(self, q: queue.Queue):
        self.q = q

    def write(self, s: str):
        if s:
            self.q.put(s)

    def flush(self):
        pass


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("cdtag — CD Metadata Tagger")
        self.geometry("780x580")
        self.minsize(660, 480)
        self.q: queue.Queue = queue.Queue()
        self.worker: threading.Thread | None = None
        self._build()
        self.after(100, self._drain)

    # --- layout -------------------------------------------------------------

    def _build(self):
        pad = {"padx": 8, "pady": 4}

        top = ttk.Frame(self)
        top.pack(fill="x", **pad)
        ttk.Label(top, text="Music folder:").pack(side="left")
        self.folder_var = tk.StringVar()
        ttk.Entry(top, textvariable=self.folder_var).pack(
            side="left", fill="x", expand=True, padx=6)
        ttk.Button(top, text="Browse…", command=self._browse).pack(side="left")

        mode = ttk.LabelFrame(self, text="What is this folder?")
        mode.pack(fill="x", **pad)
        self.mode_var = tk.StringVar(value="single")
        ttk.Radiobutton(mode, variable=self.mode_var, value="single",
                        text="A single album").grid(
            row=0, column=0, sticky="w", padx=6, pady=1)
        ttk.Radiobutton(mode, variable=self.mode_var, value="batch",
                        text="A folder of album subfolders (batch)").grid(
            row=1, column=0, sticky="w", padx=6, pady=1)
        ttk.Radiobutton(mode, variable=self.mode_var, value="boxset",
                        text="A box set (subfolders are its discs)").grid(
            row=2, column=0, sticky="w", padx=6, pady=1)

        opts = ttk.LabelFrame(self, text="Options")
        opts.pack(fill="x", **pad)
        self.cover_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(opts, text="Embed cover art", variable=self.cover_var,
                        ).grid(row=0, column=0, sticky="w", padx=6)
        ttk.Label(opts, text="Size:").grid(row=0, column=1, sticky="e")
        self.size_var = tk.StringVar(value="500")
        ttk.Combobox(opts, textvariable=self.size_var, width=6, state="readonly",
                     values=["250", "500", "1200", "max"],
                     ).grid(row=0, column=2, sticky="w", padx=(0, 6))
        self.rename_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(opts, text="Rename files to '## - Title'",
                        variable=self.rename_var,
                        ).grid(row=1, column=0, sticky="w", padx=6, pady=2)
        self.disc_album_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            opts, variable=self.disc_album_var,
            text="Box set: tag each disc as its own album",
        ).grid(row=2, column=0, columnspan=3, sticky="w", padx=6, pady=2)

        btns = ttk.Frame(self)
        btns.pack(fill="x", **pad)
        self.preview_btn = ttk.Button(btns, text="Preview (no changes)",
                                      command=lambda: self._start(apply=False))
        self.preview_btn.pack(side="left")
        self.tag_btn = ttk.Button(btns, text="Tag Files",
                                  command=lambda: self._start(apply=True))
        self.tag_btn.pack(side="left", padx=6)
        self.status = ttk.Label(btns, text="Ready")
        self.status.pack(side="right")

        ttk.Label(
            self, foreground="#666",
            text="Tip: name folders 'Artist - Album'. In-progress rips "
                 "(e.g. 'Unknown Album') are skipped automatically.",
        ).pack(fill="x", padx=8)

        self.log = scrolledtext.ScrolledText(self, wrap="word", height=20)
        self.log.pack(fill="both", expand=True, **pad)
        self.log.configure(state="disabled")

    # --- actions ------------------------------------------------------------

    def _browse(self):
        d = filedialog.askdirectory(title="Choose a music folder")
        if d:
            self.folder_var.set(d)

    def _start(self, apply: bool):
        folder = self.folder_var.get().strip()
        if not folder:
            self._append("Please choose a music folder first.\n")
            return
        if self.worker and self.worker.is_alive():
            return
        self._clear()
        self._set_running(True, apply)

        mode = self.mode_var.get()
        args = cdtag.build_args(
            folder, batch=(mode == "batch"), boxset=(mode == "boxset"),
            disc_as_album=self.disc_album_var.get(),
            apply=apply, cover=self.cover_var.get(),
            cover_size=self.size_var.get(), rename=self.rename_var.get())
        writer = _QueueWriter(self.q)

        def work():
            code = 1
            try:
                code = cdtag.run_job(args, out=writer)
            except Exception as e:  # noqa: BLE001 — surface in the log, don't crash
                self.q.put(f"\n[error] {e}\n")
            self.q.put((DONE, apply, code))

        self.worker = threading.Thread(target=work, daemon=True)
        self.worker.start()

    # --- queue pump ---------------------------------------------------------

    def _drain(self):
        try:
            while True:
                item = self.q.get_nowait()
                if isinstance(item, tuple) and item and item[0] == DONE:
                    _, applied, code = item
                    self._set_running(False, applied)
                    if code == 0:
                        self.status.config(
                            text="Tagged." if applied else "Preview complete.")
                    else:
                        self.status.config(text=f"Finished with issues (code {code}).")
                else:
                    self._append(item)
        except queue.Empty:
            pass
        self.after(100, self._drain)

    def _set_running(self, running: bool, apply: bool):
        state = "disabled" if running else "normal"
        self.preview_btn.config(state=state)
        self.tag_btn.config(state=state)
        if running:
            self.status.config(
                text=("Writing…" if apply else "Previewing…") +
                     " contacting MusicBrainz")

    def _append(self, s: str):
        self.log.configure(state="normal")
        self.log.insert("end", s)
        self.log.see("end")
        self.log.configure(state="disabled")

    def _clear(self):
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.configure(state="disabled")


def _selftest(marker: str | None) -> int:
    """Build the real window and immediately close it — verifies the frozen
    Tk/Tcl stack loads. Writes OK/FAIL to `marker` (windowed exes have no
    stdout to read)."""
    try:
        app = App()
        app.after(300, app.destroy)
        app.mainloop()
        result = "OK"
    except Exception as e:  # noqa: BLE001
        result = f"FAIL {e}"
    if marker:
        with open(marker, "w", encoding="utf-8") as fh:
            fh.write(result)
    return 0 if result == "OK" else 1


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "--selftest":
        marker = sys.argv[2] if len(sys.argv) > 2 else None
        sys.exit(_selftest(marker))
    App().mainloop()


if __name__ == "__main__":
    main()
