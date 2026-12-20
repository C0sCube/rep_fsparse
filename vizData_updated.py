#!/usr/bin/env python3
"""
Create a flat, alphabetically ordered image dataset from pipeline JSON files.

Usage:
    python vizData.py json_dir pdf_dir output_dir

Rules:
- A table page marked "scanned" is retained.
- A table page marked "text" is retained only if at least one table on that
  page has a non-empty numeric_geometry.numeric_columns list.
- Table rectangles and numeric-column red guides are drawn as in the original
  vizData.py.
- Each rendered image has its output filename printed at the top-left.
- Images are rendered in the same order as rows in page_index.csv:
  PDF filename A-Z, then original page number ascending.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
from pathlib import Path
from typing import Any

import pymupdf


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Render selected table pages and create an alphabetically sorted CSV."
    )
    parser.add_argument("json_dir", type=Path, help="Folder containing pipeline JSON files")
    parser.add_argument("pdf_dir", type=Path, help="Folder containing source PDFs")
    parser.add_argument("output_dir", type=Path, help="Output folder for images and CSV")
    parser.add_argument("--dpi", type=int, default=150, help="Rendering resolution (default: 150)")
    parser.add_argument("--line-width", type=float, default=1.2, help="Red guide line width")
    return parser.parse_args()


def parse_rect(value: Any) -> pymupdf.Rect:
    if not isinstance(value, str):
        raise ValueError(f"Coordinates must be a string, got {type(value).__name__}")
    parts = [float(part.strip()) for part in value.split("||")]
    if len(parts) != 4:
        raise ValueError(f"Invalid table coordinates: {value!r}")
    return pymupdf.Rect(*parts)


def safe_filename_stem(pdf_name: str) -> str:
    stem = Path(pdf_name).stem
    return re.sub(r'[<>:"/\\|?*]+', "_", stem).strip(" .") or "pdf"


def has_numeric_columns(table: dict[str, Any]) -> bool:
    geometry = table.get("numeric_geometry") or {}
    columns = geometry.get("numeric_columns") or []
    return isinstance(columns, list) and len(columns) > 0


def page_should_be_kept(tables: Any) -> bool:
    if not isinstance(tables, list) or not tables:
        return False
    for table in tables:
        if not isinstance(table, dict):
            continue
        page_type = str(table.get("page_type", "")).strip().lower()
        if page_type == "scanned":
            return True
        if page_type == "text" and has_numeric_columns(table):
            return True
    return False


def draw_page(
    page: pymupdf.Page,
    tables: list[dict[str, Any]],
    label: str,
    line_width: float,
    dpi: int,
    output_path: Path,
) -> None:
    original_rotation = page.rotation
    if original_rotation:
        page.set_rotation(0)

    try:
        shape = page.new_shape()
        for table in tables:
            try:
                table_rect = parse_rect(table["coordinates"]) & page.rect
            except (KeyError, TypeError, ValueError) as exc:
                print(f"[WARN] Skipping invalid table region: {exc}")
                continue

            if table_rect.is_empty:
                continue

            shape.draw_rect(table_rect)
            shape.finish(color=(0.35, 0.35, 0.35), width=0.7)

            # Scanned pages are retained, but normally have no numeric geometry.
            geometry = table.get("numeric_geometry") or {}
            for column in geometry.get("numeric_columns") or []:
                try:
                    x = float(column["x"])
                except (KeyError, TypeError, ValueError):
                    continue
                if table_rect.x0 <= x <= table_rect.x1:
                    shape.draw_line(
                        pymupdf.Point(x, table_rect.y0),
                        pymupdf.Point(x, table_rect.y1),
                    )
                    shape.finish(color=(1.0, 0.0, 0.0), width=line_width)

        shape.commit(overlay=True)

        # Put a readable white-backed filename label at the top-left of the page.
        label_rect = pymupdf.Rect(
            page.rect.x0 + 8, page.rect.y0 + 8,
            min(page.rect.x1 - 8, page.rect.x0 + max(260, len(label) * 6.5)),
            page.rect.y0 + 32,
        )
        page.draw_rect(label_rect, color=None, fill=(1, 1, 1), overlay=True)
        page.insert_text(
            pymupdf.Point(label_rect.x0 + 5, label_rect.y0 + 16),
            label,
            fontsize=9,
            fontname="helv",
            color=(0, 0, 0),
            overlay=True,
        )

        scale = dpi / 72.0
        pixmap = page.get_pixmap(
            matrix=pymupdf.Matrix(scale, scale),
            alpha=False,
            annots=True,
        )
        pixmap.save(output_path)
    finally:
        if original_rotation:
            page.set_rotation(original_rotation)


def main() -> None:
    args = parse_args()
    if not args.json_dir.is_dir():
        raise SystemExit(f"JSON directory not found: {args.json_dir}")
    if not args.pdf_dir.is_dir():
        raise SystemExit(f"PDF directory not found: {args.pdf_dir}")
    if args.dpi <= 0:
        raise SystemExit("--dpi must be greater than zero")

    args.output_dir.mkdir(parents=True, exist_ok=True)
    images_dir = args.output_dir / "images"
    images_dir.mkdir(parents=True, exist_ok=True)
    csv_path = args.output_dir / "page_index.csv"

    # Collect all selected pages first, so both rendering and CSV use one order.
    jobs: list[dict[str, Any]] = []
    for json_path in sorted(args.json_dir.glob("*.json"), key=lambda p: p.name.casefold()):
        try:
            data = json.loads(json_path.read_text(encoding="utf-8-sig"))
        except Exception as exc:
            print(f"[WARN] Cannot read {json_path.name}: {exc}")
            continue

        source_pdf = (data.get("metadata") or {}).get("source_pdf")
        if not source_pdf:
            print(f"[WARN] metadata.source_pdf missing in {json_path.name}; skipping")
            continue

        pdf_path = args.pdf_dir / Path(source_pdf).name
        if not pdf_path.is_file():
            # Case-insensitive filename fallback.
            matches = [
                p for p in args.pdf_dir.glob("*.pdf")
                if p.name.casefold() == Path(source_pdf).name.casefold()
            ]
            if not matches:
                print(f"[WARN] Source PDF not found: {pdf_path}")
                continue
            pdf_path = matches[0]

        table_pages = data.get("table_pages") or {}
        for page_key, tables in table_pages.items():
            try:
                page_number = int(page_key)
            except (TypeError, ValueError):
                continue
            if page_should_be_kept(tables):
                jobs.append({
                    "pdf_name": pdf_path.name,
                    "pdf_path": pdf_path,
                    "page_number": page_number,
                    "tables": tables,
                })

    # Sort by PDF name A-Z, then original page number.
    jobs.sort(key=lambda item: (item["pdf_name"].casefold(), item["page_number"]))

    csv_rows: list[dict[str, Any]] = []
    opened_docs: dict[Path, pymupdf.Document] = {}
    try:
        for job in jobs:
            pdf_path = job["pdf_path"]
            if pdf_path not in opened_docs:
                opened_docs[pdf_path] = pymupdf.open(pdf_path)
            doc = opened_docs[pdf_path]
            page_number = job["page_number"]

            if not 1 <= page_number <= len(doc):
                print(f"[WARN] Invalid page {page_number} in {job['pdf_name']}; skipping")
                continue

            image_filename = f"{safe_filename_stem(job['pdf_name'])}_{page_number:04d}.png"
            output_path = images_dir / image_filename
            page = doc[page_number - 1]
            draw_page(
                page=page,
                tables=job["tables"],
                label=image_filename,
                line_width=args.line_width,
                dpi=args.dpi,
                output_path=output_path,
            )
            csv_rows.append({
                "pdf_name": job["pdf_name"],
                "original_page_no": page_number,
                "image_filename": image_filename,
            })
            print(f"[{len(csv_rows)}/{len(jobs)}] {image_filename}")
    finally:
        for doc in opened_docs.values():
            doc.close()

    # CSV is written in precisely the same sequence in which images were rendered.
    with csv_path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=["pdf_name", "original_page_no", "image_filename"],
        )
        writer.writeheader()
        writer.writerows(csv_rows)

    print(f"\nCreated {len(csv_rows)} images in: {images_dir}")
    print(f"Created sorted CSV: {csv_path}")


if __name__ == "__main__":
    main()
