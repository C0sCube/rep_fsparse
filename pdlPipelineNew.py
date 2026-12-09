from pathlib import Path
import argparse
import json
import re
import pymupdf
import time
import csv
from collections import Counter
from paddleocr import LayoutDetection  # type: ignore
from logger import setup_logger
import os
os.environ["PADDLE_PDX_ENABLE_MKLDNN_BYDEFAULT"] = "False"


def parse_args():
    parser = argparse.ArgumentParser(
        description="Detect table regions in PDFs and write per-PDF JSON metadata."
    )
    parser.add_argument(
        "folder_path",
        type=Path,
        help="Folder containing the PDF files to process.",
    )
    return parser.parse_args()


ARGS = parse_args()
INPUT_DIR = ARGS.folder_path.expanduser().resolve()
OUTPUT_DIR = INPUT_DIR / "output"
TEMP_DIR = OUTPUT_DIR / "temp_layout"

if not INPUT_DIR.is_dir():
    raise SystemExit(
        f"Input folder does not exist or is not a directory: {INPUT_DIR}")

OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
TEMP_DIR.mkdir(parents=True, exist_ok=True)

FINANCIAL_TERMS = [
    "non current",
    "current assets",
    "decrease in",
    "current liabilities",
    "increase decrease",
    "cash equivalents",
    "cash and",
    "and cash",
    "profit loss",
    "financial assets",
    "cash flow",
    "other current",
    "net cash",
    "flow from",
    "financial liabilities",
    "profit before",
    "the period",
    "comprehensive income",
    "other financial",
    "for the",
    "before tax",
    "equity share",
    "deferred tax",
    "of the",
    "share capital",
    "property plant",
    "operating activities",
    "in trade",
    "from operations",
    "used in",
    "investing activities",
    "financing activities",
    "in other",
    "trade receivables",
    "current tax",
    "trade payables",
    "plant and",
    "intangible assets",
    "and liabilities",
    "and equipment",
    "short term",
    "from operating",
    "income tax",
    "equity and",
    "other comprehensive",
    "proceeds from",
    "other non",
    "increase in",
    "to profit",
    "depreciation and",
    "exceptional items",
    "long term",
    "sale of",
    "working capital",
    "profit or",
    "or loss",
    "be reclassified",
    "that will",
    "loss before",
    "items that",
    "total equity",
    "tax assets",
    "tax expense",
    "generated from",
    "small enterprises",
    "from financing",
    "and small",
    "from investing",
    "at the",
    "reclassified to",
    "other than",
    "equivalents at",
    "other equity",
    "cash generated",
    "purchase of",
    "the year",
    "total current",
    "finance costs",
    "total non",
    "per share",
    "other income",
    "lease liabilities",
    "assets net",
    "total outstanding",
    "outstanding dues",
    "dues of",
    "term borrowings",
    "adjustments for",
    "changes in",
    "cash flows",
    "revenue from",
    "in cash",
    "face value",
    "earnings per",
    "net of",
    "of property",
    "net profit",
    "interest income",
    "other expenses",
    "tax liabilities",
    "enterprises and",
    "total expenses",
    "micro enterprises",
    "loss for",
    "total comprehensive",
    "work in",
    "capital changes",
    "and amortisation",
    "in progress",
    "net increase",
    "total assets",
    "paid up",
    "and tax",
    "liabilities net",
    "not be",
    "will not",
    "value of",
    "before working",
    "total income",
    "decrease increase",
    "cash used",
    "end of",
    "from used",
    "term loans",
    "extraordinary items",
    "income for",
    "up equity",
    "items and",
    "flows from",
    "finance cost",
    "before exceptional",
    "beginning of",
    "operating profit",
    "term provisions",
    "employee benefits",
    "current financial",
    "stock in",
    "loans and",
    "non controlling",
    "attributable to",
    "and advances",
    "relating to",
    "in inventories",
    "and other",
    "per equity",
    "amortisation expense",
    "loss from",
    "than micro",
    "after tax",
    "discontinued operations",
    "on sale",
    "period year",
    "tax expenses",
    "the end",
    "in investing",
    "fixed assets",
    "bank balances",
    "the beginning",
    "loss on",
    "continuing operations",
    "capital face",
    "tax relating",
    "will be",
    "rs each",
    "capital work",
    "current investments",
    "benefits expense",
    "cash cash",
    "creditors other",
    "in short",
    "in financing",
    "interest received",
    "under development",
    "in operating",
    "and amortization",
    "of micro",
    "of rs",
    "of fixed",
    "repayment of",
    "taxes paid",
    "gain on",
    "interest paid",
    "cash from",
    "of tax",
    "from continuing",
    "of creditors",
    "from sale",
    "income from",
    "assets under",
    "investment in",
    "cost of",
    "other intangible",
    "share of",
    "provision for",
    "controlling interest",
    "of stock",
    "of investments",
    "profit for",
    "to items",
    "total tax",
    "issue of",
    "owners of",
    "gain loss",
    "change in",
    "inventories of",
    "in current",
    "the company",
    "right of",
    "of use",
    "amortization expense",
    "not annualised",
    "adjustment for",
    "of equity",
    "with banks",
    "micro and",
    "income loss",
    "employee benefit",
    "of lease",
    "in working",
    "loans advances",
    "other assets",
    "use assets",
    "defined benefit",
    "sub total",
    "paid net",
    "fair value",
    "of cash",
    "total liabilities",
    "finished goods",
]

SCALE = 2

# Remove numbering at the beginning of a line:
# 1) Revenue
# 2. Expenses
LINE_NUMBER_PREFIX_RE = re.compile(
    r"^\s*(?:\(?\d{1,3}\)?[.)])(?=\s|$)\s*"
)

NUM_TOKEN_RE = re.compile(
    r"(?<![A-Za-z])[-+]?\d[\d,]*(?:\.\d+)?%?(?![A-Za-z])")

FINANCIAL_RE = re.compile(
    r"\b(?:"
    + "|".join(
        re.escape(term) for term in sorted(FINANCIAL_TERMS, key=len, reverse=True)
    )
    + r")\b",
    re.IGNORECASE,
)

logger = setup_logger(name="layout_log", base_dir=OUTPUT_DIR / "logs")
layout_model = LayoutDetection(model_name="PP-DocLayout_plus-L")


def page_text_or_scanned(page):
    text = page.get_text("text").strip()
    area = page.rect.get_area()

    if area <= 0:
        return "scanned"

    img_area = sum(
        (r & page.rect).get_area()
        for img in page.get_images(full=True)
        for r in page.get_image_rects(img[0])
        if not (r & page.rect).is_empty and (r & page.rect).get_area() > area * 0.05
    )

    coverage = min(img_area / area, 1.0)
    blocks = [b for b in page.get_text("blocks") if str(b[4]).strip()]

    if coverage >= 0.85 and len(text) < 50:
        return "scanned"

    if len(text) >= 20 and blocks and coverage < 0.85:
        return "text"

    return "text" if len(text) >= 100 else "scanned"


def table_metadata(page, rect):
    # Extract text ONLY from the detected table region
    text = page.get_text("text", clip=rect)

    cleaned_lines = []

    for raw_line in text.splitlines():
        line = raw_line.strip()

        if not line:
            continue

        # Remove row/list numbering at the beginning
        line = LINE_NUMBER_PREFIX_RE.sub("", line, count=1)

        if line:
            cleaned_lines.append(line)

    # Count every numeric token, not just numeric-only lines
    numeric_count = 0

    for match in NUM_TOKEN_RE.finditer(" ".join(cleaned_lines)):
        token = match.group().strip()

        # Extract digits for year checking
        digits = re.sub(r"\D", "", token)

        # Ignore years like 1900–2099
        if (
            len(digits) == 4
            and digits.isdigit()
            and 1900 <= int(digits) <= 2099
            and "." not in token
            and "%" not in token
        ):
            continue

        numeric_count += 1

    # Existing financial-term classification
    clean_text = re.sub(
        r"\s+", " ", " ".join(cleaned_lines)
    ).strip().lower()
    matches = FINANCIAL_RE.findall(clean_text)
    return {
        "financial_term_count": len(matches),
        "numeric_count": numeric_count,
    }


def get_txt_rotation(page):

    dirs = Counter()

    for block in page.get_text("dict")["blocks"]:
        if block["type"] != 0:
            continue

        for line in block.get("lines", []):
            direction = tuple(round(v) for v in line["dir"])
            dirs[direction] += 1

    if not dirs:
        return 0

    dominant = dirs.most_common(1)[0][0]

    rotation_map = {
        (1, 0): 0,
        (0, -1): 90,
        (0, 1): -90,
        (-1, 0): 180,
    }

    return rotation_map.get(dominant, 0)


def fmt_coord(x1, y1, x2, y2):
    return f"{x1}||{y1}||{x2}||{y2}"


def main():
    execution_summary = []
    page_summary = []
    pdf_files = sorted(INPUT_DIR.glob("*.pdf"))

    print(f"Input folder: {INPUT_DIR}")
    print(f"Output folder: {OUTPUT_DIR}")
    print(f"PDFs found: {len(pdf_files)}")

    for pdf_index, pdf_path in enumerate(pdf_files, 1):

        pdf_start = time.perf_counter()
        pdf_size_mb = round(pdf_path.stat().st_size / (1024 * 1024), 2)

        logger.info(f"START | PDF={pdf_path.name} | SIZE_MB={pdf_size_mb}")

        try:

            doc = pymupdf.open(pdf_path)

            data = {
                "metadata": {
                    "source_pdf": pdf_path.name,
                    "total_pages": len(doc),
                    "pdf_scan_ratio": 0,
                    "text_pages": "",
                    "text_page_count": 0,
                    "scanned_pages": "",
                    "scan_page_count": 0,
                    "table_pages": "",
                    "table_page_count": 0,
                    "scan_and_table": "",
                    "to_parser": "",
                },
                "pages": [],
                "table_pages": {},
                "pipeline": {
                    "layout_model": "PP-DocLayout_plus-L",
                    "filtering_method": "PyMuPDF text + regular expressions",
                    "numeric_count_unit": "numeric tokens",
                },
            }

            text_pages = []
            scan_pages = []
            to_parser = []
            scan_and_table = []

            for i, page in enumerate(doc, 1):

                print(f"Page {i}/{len(doc)}", end="\r")

                # scan/text and text_dir
                page_type = "text"
                rotation = 0

                page_type = page_text_or_scanned(page)

                if page_type == "text":
                    text_pages.append(i)
                    rotation = get_txt_rotation(page)
                else:
                    scan_pages.append(i)

                # FIX ROTATION
                original_rotation = page.rotation
                if original_rotation != 0:
                    page.set_rotation(0)

                img_path = TEMP_DIR / f"{pdf_path.stem}_{i}.png"
                page.get_pixmap(matrix=pymupdf.Matrix(
                    SCALE, SCALE)).save(img_path)

                # PREDICTION MODEL
                try:
                    results = list(layout_model.predict(str(img_path)))
                finally:
                    img_path.unlink(missing_ok=True)

                if original_rotation != 0:
                    page.set_rotation(original_rotation)
                boxes = results[0].json["res"]["boxes"] if results else []

                layout_boxes = []
                page_tables = []

                # FILTER YARR

                for b in boxes:

                    label = b["label"].lower()
                    x1, y1, x2, y2 = b["coordinate"]

                    layout_boxes.append(
                        f"{label}--{x1}|{y1}|{x2}|{y2}--{b.get('score', 0)}"
                    )

                    if label != "table":
                        continue

                    rect = pymupdf.Rect(
                        x1 / SCALE, y1 / SCALE, x2 / SCALE, y2 / SCALE)

                    table_data = {
                        "page_type": page_type,
                        "coordinates": fmt_coord(
                            x1 / SCALE, y1 / SCALE, x2 / SCALE, y2 / SCALE
                        ),
                    }

                    if page_type == "text":
                        table_data.update(table_metadata(page, rect))

                    page_tables.append(table_data)

                if page_tables:

                    data["table_pages"][str(i)] = page_tables
                    to_parser.append(i)

                    if page_type == "scanned":
                        scan_and_table.append(i)

                data["pages"].append(
                    {
                        "page_number": i,
                        "page_type": page_type,
                        "layout_boxes": layout_boxes,
                        "width": page.rect.width,
                        "height": page.rect.height,
                        "page_orient": page.rotation,
                        "text_orient": rotation,
                    }
                )

                page_metrics = {
                    "financial_term_count": 0,
                    "numeric_count": 0,
                }

                if page_type == "text" and page_tables:
                    page_metrics = {
                        "financial_term_count": sum(
                            t.get("financial_term_count", 0) for t in page_tables
                        ),
                        "numeric_count": sum(
                            t.get("numeric_count", 0) for t in page_tables
                        ),
                    }

                page_summary.append(
                    {
                        "source_pdf": pdf_path.name,
                        "page_number": i,
                        "page_type": page_type,
                        "text_rotation": rotation,
                        "tabular": bool(page_tables),
                        **page_metrics,
                    }
                )

            to_parser = list(dict.fromkeys(to_parser))
            scan_and_table = list(dict.fromkeys(scan_and_table))
            table_page_numbers = sorted(int(page_no)
                                        for page_no in data["table_pages"])

            metadata = data["metadata"]
            metadata["text_pages"] = "||".join(map(str, text_pages))
            metadata["text_page_count"] = len(text_pages)
            metadata["scanned_pages"] = "||".join(map(str, scan_pages))
            metadata["scan_page_count"] = len(scan_pages)
            metadata["pdf_scan_ratio"] = round(
                len(scan_pages) / len(doc), 2) if len(doc) else 0
            metadata["table_pages"] = "||".join(map(str, table_page_numbers))
            metadata["table_page_count"] = len(table_page_numbers)
            metadata["scan_and_table"] = "||".join(map(str, scan_and_table))
            metadata["to_parser"] = "||".join(map(str, to_parser))

            doc.close()

            output_path = OUTPUT_DIR / f"{pdf_path.stem}.json"

            with open(output_path, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2, ensure_ascii=False)

            pdf_time = round(time.perf_counter() - pdf_start, 2)

            logger.info(
                f"END | PDF={pdf_path.name} | "
                f"SIZE_MB={pdf_size_mb} | "
                f"TOTAL_PAGES={data['metadata']['total_pages']} | "
                # f"PDF_SCAN_RATIO={data['metadata']['pdf_scan_ratio']} | "
                f"TABLE_PAGES={data['metadata']['table_page_count']} | "
                f"SCAN_AND_TABLE={len(scan_and_table)} | "
                f"TO_PARSER={len(to_parser)} | "
                f"TIME_SEC={pdf_time}"
            )

            execution_summary.append(
                {
                    "source_pdf": pdf_path.name,
                    "pdf_size_mb": pdf_size_mb,
                    "total_pages": data["metadata"]["total_pages"],
                    "text_pages": data["metadata"]["text_page_count"],
                    "scanned_pages": data["metadata"]["scan_page_count"],
                    "pdf_scan_ratio": data["metadata"]["pdf_scan_ratio"],
                    "table_pages": data["metadata"]["table_page_count"],
                    "scan_and_table": len(scan_and_table),
                    "to_parser": len(to_parser),
                    "time_seconds": pdf_time,
                    "status": "SUCCESS",
                    "error": "",
                }
            )

        except Exception as e:

            pdf_time = round(time.perf_counter() - pdf_start, 2)

            logger.error(
                f"FAILED | PDF={pdf_path.name} | "
                f"SIZE_MB={pdf_size_mb} | "
                f"TIME_SEC={pdf_time} | ERROR={e}"
            )

            execution_summary.append(
                {
                    "source_pdf": pdf_path.name,
                    "pdf_size_mb": pdf_size_mb,
                    "total_pages": None,
                    "text_pages": None,
                    "scanned_pages": None,
                    "pdf_scan_ratio": None,
                    "table_pages": None,
                    "scan_and_table": None,
                    "to_parser": None,
                    "time_seconds": pdf_time,
                    "status": "FAILED",
                    "error": str(e),
                }
            )

            print(f"\nFAILED → {pdf_path.name}")
            print(e)

    csv_path = OUTPUT_DIR / "execution_summary.csv"

    if execution_summary:
        with open(csv_path, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=execution_summary[0].keys())
            writer.writeheader()
            writer.writerows(execution_summary)

    page_csv_path = OUTPUT_DIR / "page_summary.csv"

    if page_summary:
        with open(page_csv_path, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=page_summary[0].keys())
            writer.writeheader()
            writer.writerows(page_summary)

    logger.info(
        f"ALL DONE | TOTAL_PDFS={len(pdf_files)} | "
        f"PDF_SUMMARY={csv_path} | "
        f"PAGE_SUMMARY={page_csv_path}"
    )

    print(f"\nPDF Summary → {csv_path}")
    print(f"Page Summary → {page_csv_path}")
    print("\nALL DONE.")


if __name__ == "__main__":
    main()
