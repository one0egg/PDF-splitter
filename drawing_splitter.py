import csv
import os
import re
import threading
from pathlib import Path
from dataclasses import dataclass
from typing import List, Optional, Tuple

import fitz  # PyMuPDF

try:
    from PIL import Image, ImageTk
except ImportError:
    raise RuntimeError("Pillow is required for preview rendering.")

try:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
except ImportError:
    raise RuntimeError("Tkinter is required for the GUI.")


@dataclass
class AppConfig:
    scan_left_ratio: float = 0.62
    scan_right_ratio: float = 1.00
    scan_top_ratio: float = 0.72
    scan_bottom_ratio: float = 1.00
    fallback_prefix: str = "UNKNOWN_DRAWING"

    # Strict formats based on your title block.
    drawing_number_pattern: str = r"HLY\d{2}-\d{3}-\d{4}"
    revision_pattern: str = r"[A-Z]\.\d+"


class DrawingSplitter:
    def __init__(self, config: AppConfig):
        self.config = config

    def process_pdf(self, input_pdf: str, output_dir: str, progress_callback=None) -> List[str]:
        out_path = Path(output_dir)
        out_path.mkdir(parents=True, exist_ok=True)

        doc = fitz.open(input_pdf)
        saved_files: List[str] = []
        used_names = {}
        csv_rows = []

        total_pages = len(doc)
        for i, page in enumerate(doc):
            if progress_callback:
                progress_callback(i + 1, total_pages, f"Reading page {i + 1}/{total_pages}...")

            drawing_number, revision = self.extract_title_block_info(page)

            if not drawing_number:
                drawing_number = f"{self.config.fallback_prefix}_PAGE_{i + 1:03d}"
            if not revision:
                revision = ""

            safe_name = self.make_safe_filename(drawing_number)
            safe_name = self.ensure_unique_name(safe_name, used_names)
            output_file = out_path / f"{safe_name}.pdf"

            new_doc = fitz.open()
            new_doc.insert_pdf(doc, from_page=i, to_page=i)
            new_doc.save(output_file)
            new_doc.close()

            saved_files.append(str(output_file))
            csv_rows.append({
                "document_number": drawing_number,
                "revision": revision,
                "output_filename": f"{safe_name}.pdf",
            })

        doc.close()
        self.write_csv(out_path / "split_register.csv", csv_rows)
        return saved_files

    def extract_title_block_info(self, page: fitz.Page) -> Tuple[Optional[str], Optional[str]]:
        clip = self.scan_rect(page)
        text = page.get_text("text", clip=clip)
        return self.find_title_block_info(text)

    def extract_title_block_text(self, page: fitz.Page) -> str:
        clip = self.scan_rect(page)
        return page.get_text("text", clip=clip) or ""

    def preview_page(self, input_pdf: str, page_number: int) -> dict:
        doc = fitz.open(input_pdf)
        try:
            if page_number < 1 or page_number > len(doc):
                raise ValueError(f"Page number must be between 1 and {len(doc)}")
            page = doc[page_number - 1]
            raw_text = self.extract_title_block_text(page)
            drawing_number, revision = self.find_title_block_info(raw_text)
            return {
                "page_number": page_number,
                "page_count": len(doc),
                "drawing_number": drawing_number or "",
                "revision": revision or "",
                "raw_text": raw_text.strip(),
            }
        finally:
            doc.close()

    def render_preview_image(self, input_pdf: str, page_number: int, max_width: int = 700, max_height: int = 380):
        doc = fitz.open(input_pdf)
        try:
            if page_number < 1 or page_number > len(doc):
                raise ValueError(f"Page number must be between 1 and {len(doc)}")
            page = doc[page_number - 1]
            pix = page.get_pixmap(matrix=fitz.Matrix(1.5, 1.5), alpha=False)
            image = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)

            rect = page.rect
            clip = self.scan_rect(page)

            scale_x = image.width / rect.width
            scale_y = image.height / rect.height

            x0 = int(clip.x0 * scale_x)
            y0 = int(clip.y0 * scale_y)
            x1 = int(clip.x1 * scale_x)
            y1 = int(clip.y1 * scale_y)

            preview = image.copy()
            overlay = Image.new("RGBA", preview.size, (0, 0, 0, 0))
            from PIL import ImageDraw
            draw = ImageDraw.Draw(overlay)
            draw.rectangle([x0, y0, x1, y1], fill=(255, 0, 0, 60), outline=(255, 0, 0, 220), width=4)
            preview = Image.alpha_composite(preview.convert("RGBA"), overlay).convert("RGB")

            preview.thumbnail((max_width, max_height))
            return preview
        finally:
            doc.close()

    def scan_rect(self, page: fitz.Page) -> fitz.Rect:
        rect = page.rect
        x0 = rect.x0 + rect.width * min(self.config.scan_left_ratio, self.config.scan_right_ratio)
        x1 = rect.x0 + rect.width * max(self.config.scan_left_ratio, self.config.scan_right_ratio)
        y0 = rect.y0 + rect.height * min(self.config.scan_top_ratio, self.config.scan_bottom_ratio)
        y1 = rect.y0 + rect.height * max(self.config.scan_top_ratio, self.config.scan_bottom_ratio)
        return fitz.Rect(x0, y0, x1, y1)

    def find_title_block_info(self, text: str) -> Tuple[Optional[str], Optional[str]]:
        if not text:
            return None, None

        cleaned = text.upper()
        cleaned = cleaned.replace("—", "-")
        cleaned = cleaned.replace("_", "-")
        cleaned = re.sub(r"\s+", "", cleaned)

        drawing_match = re.search(self.config.drawing_number_pattern, cleaned)
        revision_match = re.search(self.config.revision_pattern, cleaned)

        drawing_number = drawing_match.group(0) if drawing_match else None
        revision = revision_match.group(0) if revision_match else None
        return drawing_number, revision

    @staticmethod
    def make_safe_filename(name: str) -> str:
        name = name.strip().replace("/", "-").replace("\\", "-")
        name = re.sub(r"[^A-Z0-9._\-]+", "_", name.upper())
        return name[:180].strip("._-") or "DRAWING"

    @staticmethod
    def ensure_unique_name(name: str, used_names: dict) -> str:
        if name not in used_names:
            used_names[name] = 1
            return name
        used_names[name] += 1
        return f"{name}_DUP_{used_names[name]:02d}"

    @staticmethod
    def write_csv(csv_path: Path, rows: List[dict]) -> None:
        with open(csv_path, "w", newline="", encoding="utf-8-sig") as f:
            writer = csv.DictWriter(
                f,
                fieldnames=["document_number", "revision", "output_filename"],
            )
            writer.writeheader()
            writer.writerows(rows)


class App:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title("Drawing PDF Splitter")
        self.root.geometry("860x560")

        self.config = AppConfig()
        self.splitter = DrawingSplitter(self.config)

        self.input_pdf = tk.StringVar()
        self.output_dir = tk.StringVar()
        self.status = tk.StringVar(value="Select a combined PDF and an output folder.")
        self.progress = tk.DoubleVar(value=0)
        self.preview_page_number = tk.StringVar(value="1")
        self.preview_doc_number = tk.StringVar(value="")
        self.preview_revision = tk.StringVar(value="")
        self.preview_image = None

        self.build_ui()

    def build_ui(self):
        frame = ttk.Frame(self.root, padding=16)
        frame.pack(fill="both", expand=True)

        ttk.Label(frame, text="Combined PDF").grid(row=0, column=0, sticky="w", pady=(0, 6))
        ttk.Entry(frame, textvariable=self.input_pdf, width=80).grid(row=1, column=0, sticky="ew", padx=(0, 8))
        ttk.Button(frame, text="Browse", command=self.pick_input_pdf).grid(row=1, column=1, sticky="ew")

        ttk.Label(frame, text="Output Folder").grid(row=2, column=0, sticky="w", pady=(16, 6))
        ttk.Entry(frame, textvariable=self.output_dir, width=80).grid(row=3, column=0, sticky="ew", padx=(0, 8))
        ttk.Button(frame, text="Browse", command=self.pick_output_dir).grid(row=3, column=1, sticky="ew")

        options = ttk.LabelFrame(frame, text="Title Block Scan Area", padding=12)
        options.grid(row=4, column=0, columnspan=2, sticky="ew", pady=16)

        self.scan_left = tk.DoubleVar(value=self.config.scan_left_ratio)
        self.scan_right = tk.DoubleVar(value=self.config.scan_right_ratio)
        self.scan_top = tk.DoubleVar(value=self.config.scan_top_ratio)
        self.scan_bottom = tk.DoubleVar(value=self.config.scan_bottom_ratio)

        ttk.Label(options, text="Left ratio").grid(row=0, column=0, sticky="w")
        ttk.Scale(options, from_=0.0, to=1.0, variable=self.scan_left, orient="horizontal").grid(row=0, column=1, sticky="ew", padx=8)
        ttk.Label(options, text="Start of scan area from left edge").grid(row=0, column=2, sticky="w")

        ttk.Label(options, text="Right ratio").grid(row=1, column=0, sticky="w", pady=(10, 0))
        ttk.Scale(options, from_=0.0, to=1.0, variable=self.scan_right, orient="horizontal").grid(row=1, column=1, sticky="ew", padx=8, pady=(10, 0))
        ttk.Label(options, text="End of scan area from left edge").grid(row=1, column=2, sticky="w", pady=(10, 0))

        ttk.Label(options, text="Top ratio").grid(row=2, column=0, sticky="w", pady=(10, 0))
        ttk.Scale(options, from_=0.0, to=1.0, variable=self.scan_top, orient="horizontal").grid(row=2, column=1, sticky="ew", padx=8, pady=(10, 0))
        ttk.Label(options, text="Start of scan area from top edge").grid(row=2, column=2, sticky="w", pady=(10, 0))

        ttk.Label(options, text="Bottom ratio").grid(row=3, column=0, sticky="w", pady=(10, 0))
        ttk.Scale(options, from_=0.0, to=1.0, variable=self.scan_bottom, orient="horizontal").grid(row=3, column=1, sticky="ew", padx=8, pady=(10, 0))
        ttk.Label(options, text="End of scan area from top edge").grid(row=3, column=2, sticky="w", pady=(10, 0))

        ttk.Label(options, text="These four sliders define the exact scan rectangle.", wraplength=760).grid(row=4, column=0, columnspan=3, sticky="w", pady=(12, 0))

        options.columnconfigure(1, weight=1)

        preview = ttk.LabelFrame(frame, text="Preview Detection", padding=12)
        preview.grid(row=5, column=0, columnspan=2, sticky="nsew", pady=(0, 16))

        controls = ttk.Frame(preview)
        controls.grid(row=0, column=0, sticky="ew")
        ttk.Label(controls, text="Page").grid(row=0, column=0, sticky="w")
        ttk.Entry(controls, textvariable=self.preview_page_number, width=8).grid(row=0, column=1, sticky="w", padx=(6, 8))
        ttk.Button(controls, text="Preview", command=self.run_preview).grid(row=0, column=2, sticky="w")

        info = ttk.Frame(preview)
        info.grid(row=1, column=0, sticky="ew", pady=(10, 10))
        ttk.Label(info, text="Detected document number").grid(row=0, column=0, sticky="w")
        ttk.Entry(info, textvariable=self.preview_doc_number, state="readonly", width=40).grid(row=0, column=1, sticky="ew", padx=(6, 0))
        ttk.Label(info, text="Detected revision").grid(row=1, column=0, sticky="w", pady=(8, 0))
        ttk.Entry(info, textvariable=self.preview_revision, state="readonly", width=20).grid(row=1, column=1, sticky="w", padx=(6, 0), pady=(8, 0))
        info.columnconfigure(1, weight=1)

        self.preview_image_label = ttk.Label(preview, text="Click Preview to show the page with the scanned area highlighted.")
        self.preview_image_label.grid(row=2, column=0, sticky="nsew")

        ttk.Label(preview, text="Red box = the exact scan rectangle defined by the four sliders.", wraplength=700).grid(row=3, column=0, sticky="w", pady=(10, 0))

        preview.columnconfigure(0, weight=1)
        preview.rowconfigure(2, weight=1)

        self.progress_bar = ttk.Progressbar(frame, maximum=100, variable=self.progress)
        self.progress_bar.grid(row=6, column=0, columnspan=2, sticky="ew", pady=(8, 8))

        ttk.Label(frame, textvariable=self.status, wraplength=700).grid(row=7, column=0, columnspan=2, sticky="w", pady=(0, 12))

        self.split_button = ttk.Button(frame, text="Split PDF", command=self.start_processing)
        self.split_button.grid(row=8, column=0, columnspan=2, sticky="ew", ipady=8)

        note = (
            "Expected document number format: HLYxx-xxx-xxxx. "
            "Expected revision format: A.4. "
            "Output PDFs use document number only. CSV includes document number, revision, and output filename."
        )
        ttk.Label(frame, text=note, wraplength=700).grid(row=9, column=0, columnspan=2, sticky="w", pady=(10, 0))

        frame.rowconfigure(5, weight=1)

        frame.columnconfigure(0, weight=1)

    def pick_input_pdf(self):
        path = filedialog.askopenfilename(filetypes=[("PDF files", "*.pdf")])
        if path:
            self.input_pdf.set(path)

    def pick_output_dir(self):
        path = filedialog.askdirectory()
        if path:
            self.output_dir.set(path)

    def run_preview(self):
        input_pdf = self.input_pdf.get().strip()
        if not input_pdf or not os.path.isfile(input_pdf):
            messagebox.showerror("Missing PDF", "Please select a valid combined PDF first.")
            return

        try:
            page_number = int(self.preview_page_number.get().strip() or "1")
        except ValueError:
            messagebox.showerror("Invalid Page", "Please enter a valid page number.")
            return

        self.config.scan_left_ratio = self.scan_left.get()
        self.config.scan_right_ratio = self.scan_right.get()
        self.config.scan_top_ratio = self.scan_top.get()
        self.config.scan_bottom_ratio = self.scan_bottom.get()

        try:
            preview = self.splitter.preview_page(input_pdf, page_number)
            preview_image = self.splitter.render_preview_image(input_pdf, page_number)
        except Exception as exc:
            messagebox.showerror("Preview Error", str(exc))
            return

        self.preview_doc_number.set(preview["drawing_number"] or "<not found>")
        self.preview_revision.set(preview["revision"] or "<not found>")
        self.preview_image = ImageTk.PhotoImage(preview_image)
        self.preview_image_label.configure(image=self.preview_image, text="")
        self.status.set(f"Previewed page {preview['page_number']} of {preview['page_count']}.")

    def start_processing(self):
        input_pdf = self.input_pdf.get().strip()
        output_dir = self.output_dir.get().strip()

        if not input_pdf or not os.path.isfile(input_pdf):
            messagebox.showerror("Missing PDF", "Please select a valid combined PDF.")
            return
        if not output_dir:
            messagebox.showerror("Missing Output Folder", "Please select an output folder.")
            return

        self.config.scan_left_ratio = self.scan_left.get()
        self.config.scan_right_ratio = self.scan_right.get()
        self.config.scan_top_ratio = self.scan_top.get()
        self.config.scan_bottom_ratio = self.scan_bottom.get()
        self.progress.set(0)
        self.status.set("Starting...")

        thread = threading.Thread(target=self.run_processing, args=(input_pdf, output_dir), daemon=True)
        thread.start()

    def run_processing(self, input_pdf: str, output_dir: str):
        try:
            files = self.splitter.process_pdf(input_pdf, output_dir, self.update_progress)
            self.root.after(0, lambda: self.finish_success(files, output_dir))
        except Exception as exc:
            self.root.after(0, lambda: self.finish_error(str(exc)))

    def update_progress(self, page_no: int, total_pages: int, message: str):
        progress = (page_no / total_pages) * 100
        self.root.after(0, lambda: self.progress.set(progress))
        self.root.after(0, lambda: self.status.set(message))

    def finish_success(self, files: List[str], output_dir: str):
        self.progress.set(100)
        self.status.set(f"Done. Saved {len(files)} files.")
        messagebox.showinfo(
            "Complete",
            f"Done. Saved {len(files)} files.\nCSV saved to:\n{os.path.join(output_dir, 'split_register.csv')}",
        )

    def finish_error(self, error_message: str):
        self.status.set(f"Error: {error_message}")
        messagebox.showerror("Error", error_message)


if __name__ == "__main__":
    root = tk.Tk()
    app = App(root)
    root.mainloop()
