import json
import os
import tkinter as tk
from tkinter import filedialog, messagebox
from PIL import Image, ImageTk, ImageDraw

CONFIG_FILE = "image_bbox_config.json"


class ImageBBoxTool(tk.Frame):
    def __init__(self, master):
        super().__init__(master)
        self.pack(fill=tk.BOTH, expand=True)

        self.image_path = None
        self.original_image = None
        self.display_image = None
        self.photo = None
        self.scale = 1.0
        self.annotations = []
        self.mode = "bbox"
        self.start_x = None
        self.start_y = None
        self.preview_item = None

        self._build_ui()

    def _build_ui(self):
        toolbar = tk.Frame(self)
        toolbar.pack(side=tk.TOP, fill=tk.X)

        tk.Button(toolbar, text="Open Image", command=self.open_image).pack(side=tk.LEFT)
        tk.Button(toolbar, text="Fit to Screen", command=self.fit_to_screen).pack(side=tk.LEFT)
        tk.Button(toolbar, text="BBox", command=lambda: self.set_mode("bbox")).pack(side=tk.LEFT)
        tk.Button(toolbar, text="Vertical Line", command=lambda: self.set_mode("vline")).pack(side=tk.LEFT)
        tk.Button(toolbar, text="Horizontal Line", command=lambda: self.set_mode("hline")).pack(side=tk.LEFT)
        tk.Button(toolbar, text="Save Config", command=self.save_config).pack(side=tk.LEFT)
        tk.Button(toolbar, text="Load Config", command=self.load_config).pack(side=tk.LEFT)
        tk.Button(toolbar, text="Save Marked Image", command=self.save_marked_image).pack(side=tk.LEFT)
        tk.Button(toolbar, text="Clear", command=self.clear_annotations).pack(side=tk.LEFT)

        self.status = tk.Label(toolbar, text="Open an image")
        self.status.pack(side=tk.LEFT, padx=10)

        self.coords = tk.Text(self, width=48)
        self.coords.pack(side=tk.RIGHT, fill=tk.Y)

        canvas_frame = tk.Frame(self)
        canvas_frame.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        self.xbar = tk.Scrollbar(canvas_frame, orient=tk.HORIZONTAL)
        self.xbar.pack(side=tk.BOTTOM, fill=tk.X)
        self.ybar = tk.Scrollbar(canvas_frame, orient=tk.VERTICAL)
        self.ybar.pack(side=tk.RIGHT, fill=tk.Y)

        self.canvas = tk.Canvas(
            canvas_frame,
            bg="#202020",
            xscrollcommand=self.xbar.set,
            yscrollcommand=self.ybar.set
        )
        self.canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.xbar.config(command=self.canvas.xview)
        self.ybar.config(command=self.canvas.yview)

        self.canvas.bind("<ButtonPress-1>", self.start_draw)
        self.canvas.bind("<B1-Motion>", self.drag_draw)
        self.canvas.bind("<ButtonRelease-1>", self.end_draw)

    def set_mode(self, mode):
        self.mode = mode
        self.status.config(text="Mode: " + mode)

    def open_image(self):
        path = filedialog.askopenfilename(
            filetypes=[("Images", "*.png *.jpg *.jpeg *.bmp *.tif *.tiff *.webp")]
        )
        if not path:
            return
        self.image_path = path
        self.original_image = Image.open(path).convert("RGB")
        self.annotations = []
        self.fit_to_screen()

    def fit_to_screen(self):
        if self.original_image is None:
            return
        self.update_idletasks()
        available_w = max(100, self.canvas.winfo_width() - 20)
        available_h = max(100, self.canvas.winfo_height() - 20)
        self.scale = min(
            available_w / self.original_image.width,
            available_h / self.original_image.height,
            1.0
        )
        self.render()

    def render(self):
        if self.original_image is None:
            return
        width = max(1, round(self.original_image.width * self.scale))
        height = max(1, round(self.original_image.height * self.scale))
        self.display_image = self.original_image.resize((width, height), Image.Resampling.LANCZOS)
        self.photo = ImageTk.PhotoImage(self.display_image)

        self.canvas.delete("all")
        self.canvas.create_image(0, 0, anchor=tk.NW, image=self.photo)
        self.canvas.config(scrollregion=(0, 0, width, height))

        for annotation in self.annotations:
            self.draw_annotation(annotation)

        name = os.path.basename(self.image_path)
        self.status.config(
            text=f"{name} | original {self.original_image.width}x{self.original_image.height} | scale {self.scale:.4f}"
        )
        self.show_coordinates()

    def event_position(self, event):
        x = self.canvas.canvasx(event.x)
        y = self.canvas.canvasy(event.y)
        max_x = self.original_image.width * self.scale
        max_y = self.original_image.height * self.scale
        return max(0, min(x, max_x)), max(0, min(y, max_y))

    def start_draw(self, event):
        if self.original_image is None:
            return
        self.start_x, self.start_y = self.event_position(event)
        if self.preview_item:
            self.canvas.delete(self.preview_item)
        if self.mode == "bbox":
            self.preview_item = self.canvas.create_rectangle(
                self.start_x, self.start_y, self.start_x, self.start_y,
                outline="orange", width=3
            )
        elif self.mode == "vline":
            self.preview_item = self.canvas.create_line(
                self.start_x, 0, self.start_x,
                self.original_image.height * self.scale,
                fill="red", width=3
            )
        else:
            self.preview_item = self.canvas.create_line(
                0, self.start_y,
                self.original_image.width * self.scale, self.start_y,
                fill="cyan", width=3
            )

    def drag_draw(self, event):
        if not self.preview_item:
            return
        x, y = self.event_position(event)
        if self.mode == "bbox":
            self.canvas.coords(self.preview_item, self.start_x, self.start_y, x, y)
        elif self.mode == "vline":
            self.canvas.coords(
                self.preview_item, x, 0, x,
                self.original_image.height * self.scale
            )
        else:
            self.canvas.coords(
                self.preview_item, 0, y,
                self.original_image.width * self.scale, y
            )

    def end_draw(self, event):
        if not self.preview_item:
            return
        x, y = self.event_position(event)
        width = self.original_image.width
        height = self.original_image.height

        if self.mode == "bbox":
            x1 = min(self.start_x, x) / self.scale
            y1 = min(self.start_y, y) / self.scale
            x2 = max(self.start_x, x) / self.scale
            y2 = max(self.start_y, y) / self.scale
            if x2 - x1 >= 2 and y2 - y1 >= 2:
                self.annotations.append({
                    "type": "bbox",
                    "normalized": [
                        round(x1 / width, 8), round(y1 / height, 8),
                        round(x2 / width, 8), round(y2 / height, 8)
                    ]
                })
        elif self.mode == "vline":
            self.annotations.append({
                "type": "vline",
                "normalized_x": round((x / self.scale) / width, 8)
            })
        else:
            self.annotations.append({
                "type": "hline",
                "normalized_y": round((y / self.scale) / height, 8)
            })

        self.preview_item = None
        self.render()

    def draw_annotation(self, annotation):
        display_w = self.original_image.width * self.scale
        display_h = self.original_image.height * self.scale
        kind = annotation["type"]

        if kind == "bbox":
            x1, y1, x2, y2 = annotation["normalized"]
            self.canvas.create_rectangle(
                x1 * display_w, y1 * display_h,
                x2 * display_w, y2 * display_h,
                outline="orange", width=3
            )
        elif kind == "vline":
            x = annotation["normalized_x"] * display_w
            self.canvas.create_line(x, 0, x, display_h, fill="red", width=3)
        elif kind == "hline":
            y = annotation["normalized_y"] * display_h
            self.canvas.create_line(0, y, display_w, y, fill="cyan", width=3)

    def show_coordinates(self):
        self.coords.delete("1.0", tk.END)
        if self.original_image is None:
            return
        width = self.original_image.width
        height = self.original_image.height

        for number, annotation in enumerate(self.annotations, start=1):
            kind = annotation["type"]
            if kind == "bbox":
                nx1, ny1, nx2, ny2 = annotation["normalized"]
                pixels = (
                    round(nx1 * width), round(ny1 * height),
                    round(nx2 * width), round(ny2 * height)
                )
                self.coords.insert(
                    tk.END,
                    f"[{number}] BBOX\n"
                    f"pixels: {pixels}\n"
                    f"normalized: {(nx1, ny1, nx2, ny2)}\n\n"
                )
            elif kind == "vline":
                nx = annotation["normalized_x"]
                self.coords.insert(
                    tk.END,
                    f"[{number}] VERTICAL LINE\n"
                    f"pixel_x: {round(nx * width)}\n"
                    f"normalized_x: {nx}\n\n"
                )
            else:
                ny = annotation["normalized_y"]
                self.coords.insert(
                    tk.END,
                    f"[{number}] HORIZONTAL LINE\n"
                    f"pixel_y: {round(ny * height)}\n"
                    f"normalized_y: {ny}\n\n"
                )

    def save_config(self):
        if not self.annotations:
            messagebox.showwarning("Nothing to save", "Draw at least one box or line.")
            return
        path = filedialog.asksaveasfilename(
            defaultextension=".json",
            initialfile=CONFIG_FILE,
            filetypes=[("JSON", "*.json")]
        )
        if not path:
            return
        config = {
            "coordinate_system": "normalized",
            "annotations": self.annotations
        }
        with open(path, "w", encoding="utf-8") as file:
            json.dump(config, file, indent=2)

    def load_config(self):
        if self.original_image is None:
            messagebox.showwarning("Open image", "Open the target image first.")
            return
        path = filedialog.askopenfilename(filetypes=[("JSON", "*.json")])
        if not path:
            return
        with open(path, "r", encoding="utf-8") as file:
            config = json.load(file)
        self.annotations = config.get("annotations", [])
        self.render()

    def clear_annotations(self):
        self.annotations = []
        self.preview_item = None
        self.render()

    def save_marked_image(self):
        if self.original_image is None:
            return
        output = self.original_image.copy()
        draw = ImageDraw.Draw(output)
        width, height = output.size
        line_width = max(2, round(min(width, height) / 300))

        for annotation in self.annotations:
            kind = annotation["type"]
            if kind == "bbox":
                x1, y1, x2, y2 = annotation["normalized"]
                draw.rectangle(
                    (round(x1 * width), round(y1 * height),
                     round(x2 * width), round(y2 * height)),
                    outline="orange", width=line_width
                )
            elif kind == "vline":
                x = round(annotation["normalized_x"] * width)
                draw.line((x, 0, x, height), fill="red", width=line_width)
            elif kind == "hline":
                y = round(annotation["normalized_y"] * height)
                draw.line((0, y, width, y), fill="cyan", width=line_width)

        path = filedialog.asksaveasfilename(
            defaultextension=".png",
            filetypes=[("PNG", "*.png"), ("JPEG", "*.jpg")]
        )
        if path:
            output.save(path)


if __name__ == "__main__":
    root = tk.Tk()
    root.title("Image Bounding Box Tool")
    root.geometry("1200x760")
    ImageBBoxTool(root)
    root.mainloop()
