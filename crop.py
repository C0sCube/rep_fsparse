
import sys
import json
import csv
from pathlib import Path

import pymupdf
from PIL import Image, ImageDraw


DPI = 200
PADDING = 25
PAGES_PER_BATCH = 5
MIN_NUMERIC_COUNT = 10
FULL_PAGE_THRESHOLD = 0.80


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


def to_pixels(rect, scale, image_size):
    return (
        max(0, int(rect.x0 * scale)),
        max(0, int(rect.y0 * scale)),
        min(image_size[0], int(rect.x1 * scale)),
        min(image_size[1], int(rect.y1 * scale)),
    )


def union_rect(rects):
    result = pymupdf.Rect(rects[0])

    for rect in rects[1:]:
        result |= rect

    return result


def whitewash_outside_table(image, table_rect, scale, crop_rect):
    # Crop coordinates are relative to the original page.
    table_pixels = to_pixels(
        pymupdf.Rect(
            table_rect.x0 - crop_rect.x0,
            table_rect.y0 - crop_rect.y0,
            table_rect.x1 - crop_rect.x0,
            table_rect.y1 - crop_rect.y0,
        ),
        scale,
        image.size,
    )

    preserved = Image.new("L", image.size, 0)
    draw = ImageDraw.Draw(preserved)
    draw.rectangle(table_pixels, fill=255)

    white = Image.new("RGB", image.size, "white")
    image.paste(white, (0, 0), Image.eval(preserved, lambda p: 255 - p))

    return image


def main():
    if len(sys.argv) != 3:
        print("Usage: python crop.py <json_folder> <output_folder>")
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

            page_rect = page.rect
            page_area = page_rect.width * page_rect.height

            combined_rect = union_rect(table_rects)
            coverage = (
                combined_rect.get_area() / page_area
                if page_area else 0
            )

            full_page = coverage >= FULL_PAGE_THRESHOLD

            if full_page:
                image = render_page(page)

                # Preserve all detected tables, whitewash the rest.
                preserved = Image.new("L", image.size, 0)
                draw = ImageDraw.Draw(preserved)

                for rect in table_rects:
                    draw.rectangle(
                        to_pixels(rect, DPI / 72, image.size),
                        fill=255,
                    )

                white = Image.new("RGB", image.size, "white")
                image.paste(
                    white,
                    (0, 0),
                    Image.eval(preserved, lambda p: 255 - p),
                )

                filename = (
                    f"{pdf_path.stem}_page_{page_no:04d}_full.png"
                )

                image.save(batch_dir / filename, dpi=(DPI, DPI))

                log_rows.append({
                    "batch": batch_dir.name,
                    "source_pdf": pdf_path.name,
                    "original_page": page_no,
                    "table_number": "ALL",
                    "coverage": round(coverage, 4),
                    "output_file": filename,
                    "dpi": DPI,
                    "mode": "full_page",
                })

                batch_count += 1

            else:
                for table_index, table_rect in enumerate(table_rects, 1):
                    crop_rect = pymupdf.Rect(table_rect)

                    crop_rect.x0 -= PADDING
                    crop_rect.y0 -= PADDING
                    crop_rect.x1 += PADDING
                    crop_rect.y1 += PADDING

                    crop_rect &= page_rect

                    # Render the padded crop at the requested DPI.
                    pix = page.get_pixmap(
                        matrix=pymupdf.Matrix(DPI / 72, DPI / 72),
                        clip=crop_rect,
                        colorspace=pymupdf.csRGB,
                        alpha=False,
                    )

                    image = Image.frombytes(
                        "RGB",
                        [pix.width, pix.height],
                        pix.samples,
                    )

                    image = whitewash_outside_table(
                        image,
                        table_rect,
                        DPI / 72,
                        crop_rect,
                    )

                    filename = (
                        f"{pdf_path.stem}_page_{page_no:04d}"
                        f"_table_{table_index:02d}.png"
                    )

                    image.save(batch_dir / filename, dpi=(DPI, DPI))

                    log_rows.append({
                        "batch": batch_dir.name,
                        "source_pdf": pdf_path.name,
                        "original_page": page_no,
                        "table_number": table_index,
                        "coverage": round(
                            table_rect.get_area() / page_area, 4
                        ) if page_area else 0,
                        "output_file": filename,
                        "dpi": DPI,
                        "mode": "crop",
                    })

                    batch_count += 1

                    if batch_count >= PAGES_PER_BATCH:
                        batch_no += 1
                        batch_count = 0
                        batch_dir = output_dir / f"batch_{batch_no:03d}"
                        batch_dir.mkdir(parents=True, exist_ok=True)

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
            "table_number", "coverage", "output_file",
            "dpi", "mode"
        ]
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(log_rows)

    print(f"Done. Images created: {len(log_rows)}")
    print(f"Output: {output_dir}")


if __name__ == "__main__":
    main()
