#!/usr/bin/env python3
"""
Visualize numeric X-axis concentrations from numeric_geometry.py output.

For each text-table region, draws vertical lines at the detected numeric
column X positions over the original PDF page and saves a PNG.
"""

from __future__ import annotations

import argparse
import json, re
from pathlib import Path

import pymupdf


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Draw vertical guides for numeric columns from geometry JSON."
    )
    parser.add_argument(
        "geometry_json", type=Path, help="One *_numeric_geometry.json file"
    )
    parser.add_argument("pdf_dir", type=Path, help="Folder containing the original PDF")
    parser.add_argument("output_dir", type=Path, help="Folder for visualized PNG pages")
    parser.add_argument("--dpi", type=int, default=150)
    parser.add_argument("--line-width", type=float, default=1.2)
    return parser.parse_args()


def parse_rect(value: str) -> pymupdf.Rect:
    return pymupdf.Rect(*(float(x) for x in value.split("||")))


def main() -> None:
    args = parse_args()
    data = json.loads(args.geometry_json.read_text(encoding="utf-8"))
    pdf_path = args.pdf_dir / data["metadata"]["source_pdf"]
    if not pdf_path.is_file():
        raise SystemExit(f"Source PDF not found: {pdf_path}")

    
    safe_name = re.sub(r'[^\w\s-]', '', Path(pdf_path).stem).strip()
    args.output_dir = args.output_dir / safe_name
    args.output_dir.mkdir(parents=True, exist_ok=True)
    doc = pymupdf.open(pdf_path)
    scale = args.dpi / 72.0

    try:
        for page_key, tables in data.get("table_pages", {}).items():
            page_number = int(page_key)
            page = doc[page_number - 1]
            original_rotation = page.rotation
            if original_rotation:
                page.set_rotation(0)

            shape = page.new_shape()
            for table in tables:
                table_rect = parse_rect(table["coordinates"]) & page.rect
                if table_rect.is_empty:
                    continue
                shape.draw_rect(table_rect)
                shape.finish(color=(0.35, 0.35, 0.35), width=0.7)
                for column in table.get("numeric_geometry", {}).get(
                    "numeric_columns", []
                ):
                    if "guide_points" in column:
                        p0, p1 = (pymupdf.Point(*p) for p in column["guide_points"])
                    else:
                        x = float(column["x"])
                        p0 = pymupdf.Point(x, table_rect.y0)
                        p1 = pymupdf.Point(x, table_rect.y1)
                    shape.draw_line(p0, p1)
                    shape.finish(color=(1.0, 0.0, 0.0), width=args.line_width)
            shape.commit(overlay=True)
            pix = page.get_pixmap(
                matrix=pymupdf.Matrix(scale, scale),
                alpha=False,
                annots=True,
            )
            output_path = args.output_dir / f"page_{page_number:04d}.png"
            pix.save(output_path)
            print(f"Wrote {output_path}")

            if original_rotation:
                page.set_rotation(original_rotation)
    finally:
        doc.close()


if __name__ == "__main__":
    main()
