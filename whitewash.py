
import sys
import json
import csv
from pathlib import Path

import pymupdf
from PIL import Image, ImageDraw


DPI = 200
PAGES_PER_BATCH = 20
MIN_NUMERIC_COUNT = 15
SPREAD_FACTOR = 25


def parse_coordinates(value):
    x1, y1, x2, y2 = map(float, value.split("||"))
    return pymupdf.Rect(x1, y1, x2, y2)


def get_selected_pages(json_data):
    selected = []

    for page_no, tables in json_data.get("table_pages", {}).items():
        keep = any(
            table.get("page_type") == "scanned"
            or (
                table.get("page_type") == "text"
                and table.get("numeric_count", 0) >= MIN_NUMERIC_COUNT
            )
            for table in tables
        )

        if keep:
            selected.append((int(page_no), tables))

    return sorted(selected, key=lambda x: x[0])


def render_page(page):
    pix = page.get_pixmap(
        matrix=pymupdf.Matrix(DPI / 72, DPI / 72),
        colorspace=pymupdf.csRGB,
        alpha=False,
    )

    return Image.frombytes(
        "RGB",
        [pix.width, pix.height],
        pix.samples,
    )


def pdf_rect_to_pixels(rect, scale, image_size):
    x1 = max(0, int(rect.x0 * scale)) - SPREAD_FACTOR
    y1 = max(0, int(rect.y0 * scale)) - SPREAD_FACTOR
    x2 = min(image_size[0], int(rect.x1 * scale)) + SPREAD_FACTOR
    y2 = min(image_size[1], int(rect.y1 * scale)) + SPREAD_FACTOR

    return x1, y1, x2, y2


def whitewash_outside_tables(image, table_rects, scale):
    draw = ImageDraw.Draw(image)
    width, height = image.size

    pixel_boxes = [
        pdf_rect_to_pixels(rect, scale, image.size)
        for rect in table_rects
    ]

    # Whitewash the four areas outside each table.
    # The table interiors remain untouched.
    mask = Image.new("L", image.size, 255)
    mask_draw = ImageDraw.Draw(mask)

    for x1, y1, x2, y2 in pixel_boxes:
        mask_draw.rectangle(
            (x1, y1, x2, y2),
            fill=0,
        )

    # Build a combined mask so multiple tables are preserved.
    preserved = Image.new("L", image.size, 0)
    preserved_draw = ImageDraw.Draw(preserved)

    for x1, y1, x2, y2 in pixel_boxes:
        preserved_draw.rectangle(
            (x1, y1, x2, y2),
            fill=255,
        )

    white = Image.new("RGB", image.size, "white")
    image.paste(white, (0, 0), Image.eval(preserved, lambda p: 255 - p))

    return image


def main():
    if len(sys.argv) != 3:
        print("Usage: python whitewash.py <json_folder> <output_folder>")
        raise SystemExit(1)

    json_dir = Path(sys.argv[1]).expanduser().resolve()
    output_dir = Path(sys.argv[2]).expanduser().resolve()

    if not json_dir.is_dir():
        raise SystemExit(f"JSON folder not found: {json_dir}")

    pdf_dir = json_dir.parent

    output_dir.mkdir(parents=True, exist_ok=True)

    batch_no = 1
    batch_count = 0
    batch_dir = output_dir / f"batch_{batch_no:03d}"
    batch_dir.mkdir(parents=True, exist_ok=True)

    log_rows = []

    for json_path in sorted(json_dir.glob("*.json")):
        pdf_path = pdf_dir / f"{json_path.stem}.pdf"

        if not pdf_path.exists():
            print(f"Missing PDF: {pdf_path.name}")
            continue

        with open(json_path, "r", encoding="utf-8") as f:
            data = json.load(f)

        selected_pages = get_selected_pages(data)

        if not selected_pages:
            continue

        doc = pymupdf.open(pdf_path)

        for page_no, tables in selected_pages:
            page = doc[page_no - 1]

            # Coordinates in the JSON were recorded with page rotation set to 0.
            original_rotation = page.rotation
            if original_rotation:
                page.set_rotation(0)

            table_rects = [
                parse_coordinates(t["coordinates"])
                for t in tables
                if t.get("coordinates")
            ]

            if not table_rects:
                continue

            image = render_page(page)
            scale = DPI / 72

            image = whitewash_outside_tables(
                image,
                table_rects,
                scale,
            )

            filename = (
                f"{pdf_path.stem}_page_{page_no:04d}.png"
            )

            image.save(batch_dir / filename, dpi=(DPI, DPI))

            log_rows.append({
                "batch": batch_dir.name,
                "source_pdf": pdf_path.name,
                "original_page": page_no,
                "output_file": filename,
                "table_count": len(table_rects),
                "dpi": DPI,
                "rotation": original_rotation,
            })

            batch_count += 1

            if batch_count >= PAGES_PER_BATCH:
                batch_no += 1
                batch_count = 0
                batch_dir = output_dir / f"batch_{batch_no:03d}"
                batch_dir.mkdir(parents=True, exist_ok=True)

            if original_rotation:
                page.set_rotation(original_rotation)

        doc.close()

    log_path = output_dir / "preprocessing_log.csv"

    with open(log_path, "w", newline="", encoding="utf-8") as f:
        fields = [
            "batch", "source_pdf", "original_page",
            "output_file", "table_count", "dpi", "rotation"
        ]
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(log_rows)

    print(f"Done. Images created: {len(log_rows)}")
    print(f"Output: {output_dir}")


if __name__ == "__main__":
    main()
