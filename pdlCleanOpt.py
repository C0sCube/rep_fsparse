from pathlib import Path
import argparse
import json
import re
import os
import csv
import time
from collections import Counter
from statistics import median
import pymupdf
os.environ.setdefault("PADDLE_PDX_ENABLE_MKLDNN_BYDEFAULT", "False")
from paddleocr import LayoutDetection #type: ignore
from logger import setup_logger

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
LINE_NUMBER_PREFIX_RE = re.compile(r"^\s*(?:\(?\d{1,3}\)?[.)])(?=\s|$)\s*")
NUM_TOKEN_RE = re.compile(r"(?<![A-Za-z])[-+]?\d[\d,]*(?:\.\d+)?%?(?![A-Za-z])")

# Numeric-geometry experiment: one complete number is one observation.
# The character boxes from PyMuPDF rawdict are combined into a token bbox.
GEOMETRY_NUMBER_RE = re.compile(
    r"(?<![\w.])"
    r"\(?[+-]?\s*"
    r"\d(?:[\d,]*\d)?"
    r"(?:\.\d+)?"
    r"%?"
    r"\)?"
    r"(?![\w.])"
)
GEOMETRY_X_TOLERANCE_FRACTION = 0.015
GEOMETRY_MIN_COLUMN_TOKENS = 3
GEOMETRY_MIN_SERIAL_RUN = 4
GEOMETRY_ROW_MATCH_FRACTION = 0.55

FINANCIAL_RE = re.compile(
    r"\b(?:"
    + "|".join(
        re.escape(term) for term in sorted(FINANCIAL_TERMS, key=len, reverse=True)
    )
    + r")\b",
    re.IGNORECASE,
)


class FinancialTableHandler:
    def __init__(self, folder_path, output_dir=None, dpi=250, min_native_tokens=3, ocr_psm=6):
        self.input_dir = Path(folder_path).expanduser().resolve()
        if not self.input_dir.is_dir():
            raise ValueError(f"Input folder not found: {self.input_dir}")
        self.output_dir = Path(output_dir).expanduser().resolve() if output_dir else self.input_dir / "output"
        self.temp_dir = self.output_dir / "temp_layout"
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.temp_dir.mkdir(parents=True, exist_ok=True)
        self.dpi = int(dpi)
        self.min_native_tokens = int(min_native_tokens)
        self.ocr_psm = int(ocr_psm)
        self.logger = setup_logger(name="layout_log", base_dir=self.output_dir / "logs")
        self.layout_model = LayoutDetection(model_name="PP-DocLayout_plus-L")

    def ocr_numeric_tokens(self, page, rect):
        """OCR one table crop, mapping word boxes back into unrotated PDF points."""
        try:
            import pytesseract
            from PIL import Image
            from pytesseract import Output
        except ImportError as exc:
            raise RuntimeError("Install pytesseract and Pillow, plus the Tesseract executable") from exc
        scale = self.dpi / 72
        pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), clip=rect, alpha=False)
        image = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        # Rotated raster scans have no PDF text orientation; try cardinal rotations.
        best = []
        for angle in (0, 90, 270, 180):
            candidate = image.rotate(angle, expand=True) if angle else image
            data = pytesseract.image_to_data(candidate, config=f"--psm {self.ocr_psm}", output_type=Output.DICT)
            tokens = []
            for i, word in enumerate(data["text"]):
                word = word.strip()
                if not word or not GEOMETRY_NUMBER_RE.fullmatch(word):
                    continue
                try:
                    confidence = float(data["conf"][i])
                except (ValueError, TypeError):
                    confidence = -1
                if confidence < 25:
                    continue
                x, y = data["left"][i], data["top"][i]
                w, h = data["width"][i], data["height"][i]
                # inverse mapping from counterclockwise PIL rotation to original crop
                def inv(px, py):
                    if angle == 90:
                        return image.width - py, px
                    if angle == 270:
                        return py, image.height - px
                    if angle == 180:
                        return image.width - px, image.height - py
                    return px, py
                corners = [inv(a,b) for a,b in ((x,y),(x+w,y),(x,y+h),(x+w,y+h))]
                x0 = rect.x0 + min(p[0] for p in corners)/scale
                x1 = rect.x0 + max(p[0] for p in corners)/scale
                y0 = rect.y0 + min(p[1] for p in corners)/scale
                y1 = rect.y0 + max(p[1] for p in corners)/scale
                direction = str((360-angle)%360)
                uvs = [self._to_local(a,b,direction) for a,b in ((x0,y0),(x0,y1),(x1,y0),(x1,y1))]
                tokens.append({"value":word,"x0":round(x0,2),"y0":round(y0,2),
                               "x1":round(x1,2),"y1":round(y1,2),
                               "x_right":round(x1,2),"x_center":round((x0+x1)/2,2),
                               "y_center":round((y0+y1)/2,2),"line":int(data["line_num"][i]),
                               "orientation":direction,"u_right":round(max(p[0] for p in uvs),2),
                               "u_left":round(min(p[0] for p in uvs),2),
                               "u_y":round((min(p[1] for p in uvs)+max(p[1] for p in uvs))/2,2),
                               "ocr_confidence":round(confidence,1)})
            if len(tokens) > len(best):
                best = tokens
            # Avoid three extra Tesseract passes when the first orientation works.
            if len(tokens) >= self.min_native_tokens:
                break
        return best

    def process_pdf(self, pdf_path):
        """Process a single PDF using the same folder pipeline, without moving files."""
        pdf_path = Path(pdf_path).expanduser().resolve()
        if not pdf_path.is_file():
            raise FileNotFoundError(pdf_path)
        # run() accepts a selected list through this internal override.
        self._selected_pdfs = [pdf_path]
        try:
            return self.run()
        finally:
            del self._selected_pdfs

    def page_text_or_scanned(self, page):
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


    def _rawdict_numeric_tokens(self, page, rect):
        """Reconstruct complete numeric tokens from rawdict character boxes."""
        raw = page.get_text("rawdict", clip=rect)
        tokens = []
        line_index = 0

        for block in raw.get("blocks", []):
            if block.get("type") != 0:
                continue
            for line in block.get("lines", []):
                direction = self._cardinal_direction(line.get("dir", (1, 0)))
                chars = []
                for span in line.get("spans", []):
                    for char in span.get("chars", []):
                        value = char.get("c", "")
                        bbox = char.get("bbox")
                        if value and bbox and len(bbox) == 4:
                            chars.append(
                                {
                                    "c": value,
                                    "bbox": tuple(float(v) for v in bbox),
                                }
                            )

                if not chars:
                    line_index += 1
                    continue

                line_text = "".join(item["c"] for item in chars)
                for match in GEOMETRY_NUMBER_RE.finditer(line_text):
                    value = re.sub(r"\s+", "", match.group())
                    matched = chars[match.start() : match.end()]
                    boxes = [item["bbox"] for item in matched if not item["c"].isspace()]
                    if not boxes or not any(ch.isdigit() for ch in value):
                        continue

                    x0 = min(box[0] for box in boxes)
                    y0 = min(box[1] for box in boxes)
                    x1 = max(box[2] for box in boxes)
                    y1 = max(box[3] for box in boxes)
                    if x1 <= rect.x0 or x0 >= rect.x1 or y1 <= rect.y0 or y0 >= rect.y1:
                        continue

                    uvs = [self._to_local(xx, yy, direction) for xx, yy in ((x0,y0),(x0,y1),(x1,y0),(x1,y1))]
                    ux0, ux1 = min(v[0] for v in uvs), max(v[0] for v in uvs)
                    uy0, uy1 = min(v[1] for v in uvs), max(v[1] for v in uvs)
                    tokens.append(
                        {
                            "value": value,
                            "x0": round(x0, 2),
                            "y0": round(y0, 2),
                            "x1": round(x1, 2),
                            "y1": round(y1, 2),
                            "x_right": round(x1, 2),
                            "x_center": round((x0 + x1) / 2, 2),
                            "y_center": round((y0 + y1) / 2, 2),
                            "line": line_index,
                            "orientation": direction,
                            "u_right": round(ux1, 2),
                            "u_y": round((uy0 + uy1) / 2, 2),
                            "u_left": round(ux0, 2),
                        }
                    )
                line_index += 1

        return tokens


    def _cardinal_direction(self, vector):
        x, y = vector
        if abs(x) >= abs(y):
            return "0" if x >= 0 else "180"
        return "90" if y > 0 else "270"


    def _to_local(self, x, y, direction):
        # Local U follows the text baseline; local V follows successive rows.
        if direction == "90":
            return y, -x
        if direction == "270":
            return -y, x
        if direction == "180":
            return -x, -y
        return x, y


    def _from_local(self, u, v, direction):
        if direction == "90":
            return -v, u
        if direction == "270":
            return v, -u
        if direction == "180":
            return -u, -v
        return u, v


    def _serial_run(self, cluster):
        ordered = sorted(cluster, key=lambda t: t["u_y"])
        numbers = []
        for token in ordered:
            value = token["value"].strip()
            # Only plain small integers, optionally followed by a period.
            if re.fullmatch(r"\d{1,3}\.?", value):
                numbers.append(int(value.rstrip(".")))
            else:
                numbers.append(None)
        best = run = 1
        for a, b in zip(numbers, numbers[1:]):
            if a is not None and b is not None and b == a + 1:
                run += 1
            else:
                run = 1
            best = max(best, run)
        return best


    def _row_match_fraction(self, a, b, tolerance):
        ya = sorted({round(t["u_y"], 1) for t in a})
        yb = sorted({round(t["u_y"], 1) for t in b})
        if not ya or not yb:
            return 0.0
        matched = sum(any(abs(y - z) <= tolerance for z in yb) for y in ya)
        return matched / len(ya)


    def _cluster_numeric_right_edges(self, tokens, rect):
        """Right-edge clusters with serial, row-density and peer-row validation."""
        if not tokens:
            return []
        output = []
        for direction in ("0", "90", "180", "270"):
            subset = [t for t in tokens if t["orientation"] == direction]
            if not subset:
                continue
            us = [v[0] for t in subset for v in
                  [self._to_local(t["x0"], t["y0"], direction),
                   self._to_local(t["x1"], t["y1"], direction)]]
            width = max(us) - min(us)
            tolerance = max(1.5, width * GEOMETRY_X_TOLERANCE_FRACTION)
            groups = []
            for token in sorted(subset, key=lambda t: t["u_right"]):
                if groups and abs(token["u_right"] - median(t["u_right"] for t in groups[-1])) <= tolerance:
                    groups[-1].append(token)
                else:
                    groups.append([token])
            groups = [g for g in groups if len(g) >= GEOMETRY_MIN_COLUMN_TOKENS]
            if not groups:
                continue
            # Merge nearby duplicate edges only when they occupy different rows.
            merged = []
            for group in groups:
                if merged and abs(median(t["u_right"] for t in group) - median(t["u_right"] for t in merged[-1])) <= tolerance * 2.5 and self._row_match_fraction(group, merged[-1], 3.0) < 0.25:
                    merged[-1].extend(group)
                else:
                    merged.append(group[:])
            groups = merged
            heights = [t["y1"] - t["y0"] if direction in ("0", "180") else t["x1"] - t["x0"] for t in subset]
            row_tol = max(3.0, median(heights) * 0.65) if heights else 4.0
            for group in groups:
                if self._serial_run(group) >= GEOMETRY_MIN_SERIAL_RUN:
                    continue
                ys = sorted(t["u_y"] for t in group)
                gaps = [b - a for a, b in zip(ys, ys[1:]) if b > a + row_tol]
                typical_gap = median(gaps) if gaps else row_tol
                large_gaps = sum(g > typical_gap * 2.5 for g in gaps)
                gap_fraction = large_gaps / max(1, len(gaps))
                peer = max((self._row_match_fraction(group, other, row_tol) for other in groups if other is not group), default=0.0)
                # Reject only when BOTH scattered and poorly supported by peers.
                if len(group) >= 5 and gap_fraction > 0.45 and peer < 0.20:
                    continue
                u = median(t["u_right"] for t in group)
                v0, v1 = min(t["u_y"] for t in subset), max(t["u_y"] for t in subset)
                p0, p1 = self._from_local(u, v0, direction), self._from_local(u, v1, direction)
                output.append({
                    "x": round(u, 2),  # normalized right edge; use guide_points for drawing
                    "orientation": int(direction),
                    "guide_points": [[round(q, 2) for q in p0], [round(q, 2) for q in p1]],
                    "token_count": len(group),
                    "tokens": [t["value"] for t in group],
                    "row_alignment_score": round(peer, 3),
                    "large_gap_fraction": round(gap_fraction, 3),
                })
        return output


    def table_metadata(self, page, rect, page_type=None):
        """Extract existing text counts plus per-table numeric geometry, rotation-safe."""
        original_rotation = page.rotation
        if original_rotation:
            page.set_rotation(0)

        try:
            # Table coordinates are produced from the rotation-zero layout render.
            page_rect = page.rect
            clipped_rect = pymupdf.Rect(rect) & page_rect
            if clipped_rect.is_empty:
                return {
                    "financial_term_count": 0,
                    "numeric_count": 0,
                    "numeric_geometry": {
                        "alignment": "right_edge",
                        "x_tolerance_fraction_of_table_width": GEOMETRY_X_TOLERANCE_FRACTION,
                        "minimum_tokens_per_column": GEOMETRY_MIN_COLUMN_TOKENS,
                        "numeric_tokens": [],
                        "numeric_columns": [],
                    },
                }

            text = page.get_text("text", clip=clipped_rect)
            cleaned_lines = []
            for raw_line in text.splitlines():
                line = raw_line.strip()
                if not line:
                    continue
                line = LINE_NUMBER_PREFIX_RE.sub("", line, count=1)
                if line:
                    cleaned_lines.append(line)

            numeric_count = 0
            for match in NUM_TOKEN_RE.finditer(" ".join(cleaned_lines)):
                token = match.group().strip()
                digits = re.sub(r"\D", "", token)
                if (
                    len(digits) == 4
                    and digits.isdigit()
                    and 1900 <= int(digits) <= 2099
                    and "." not in token
                    and "%" not in token
                ):
                    continue
                numeric_count += 1

            clean_text = re.sub(r"\s+", " ", " ".join(cleaned_lines)).strip().lower()
            matches = FINANCIAL_RE.findall(clean_text)

            source = "native"
            try:
                tokens = self._rawdict_numeric_tokens(page, clipped_rect)
                source = "native"
                # OCR only if this table has insufficient native numbers AND
                # is scanned or lacks usable native text within its own bbox.
                # A text page can still contain an image-only table.
                has_native_table_text = len(clean_text) >= 20
                needs_ocr = (len(tokens) < self.min_native_tokens and
                             (page_type == "scanned" or not has_native_table_text))
                if needs_ocr:
                    try:
                        ocr_tokens = self.ocr_numeric_tokens(page, clipped_rect)
                    except Exception as exc:
                        self.logger.warning(f"TABLE_OCR_FAILED | ERROR={exc}")
                        ocr_tokens = []
                    if len(ocr_tokens) > len(tokens):
                        tokens = ocr_tokens
                        source = "ocr"
                columns = self._cluster_numeric_right_edges(tokens, clipped_rect)
                if source == "ocr":
                    numeric_count = len(tokens)
            except Exception as exc:
                # Geometry is additive: a geometry failure must not discard the
                # existing table record or abort processing of the entire PDF.
                self.logger.warning(f"NUMERIC_GEOMETRY_FAILED | ERROR={exc}")
                tokens = []
                columns = []
                source = "error"

            return {
                "financial_term_count": len(matches),
                "numeric_count": numeric_count,
                "numeric_geometry": {
                    "alignment": "right_edge",
                    "x_tolerance_fraction_of_table_width": GEOMETRY_X_TOLERANCE_FRACTION,
                    "minimum_tokens_per_column": GEOMETRY_MIN_COLUMN_TOKENS,
                    "numeric_tokens": tokens,
                    "extraction_source": source,
                    "numeric_columns": columns,
                },
            }
        finally:
            if original_rotation:
                page.set_rotation(original_rotation)


    def get_txt_rotation(self, page):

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


    def fmt_coord(self, x1, y1, x2, y2):
        return f"{x1}||{y1}||{x2}||{y2}"


    def run(self):
        execution_summary = []
        page_summary = []
        pdf_files = getattr(self, "_selected_pdfs", None) or sorted(self.input_dir.glob("*.pdf"))

        print(f"Input folder: {self.input_dir}")
        print(f"Output folder: {self.output_dir}")
        print(f"PDFs found: {len(pdf_files)}")

        for pdf_index, pdf_path in enumerate(pdf_files, 1):

            pdf_start = time.perf_counter()
            pdf_size_mb = round(pdf_path.stat().st_size / (1024 * 1024), 2)

            self.logger.info(f"START | PDF={pdf_path.name} | SIZE_MB={pdf_size_mb}")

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
                        "self.layout_model": "PP-DocLayout_plus-L",
                        "filtering_method": "PyMuPDF native text or selective Tesseract OCR for detected table regions",
                        "numeric_count_unit": "numeric tokens",
                        "numeric_geometry": "orientation-normalized numeric tokens; serial and row-consistency validation",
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

                    page_type = self.page_text_or_scanned(page)

                    if page_type == "text":
                        text_pages.append(i)
                        rotation = self.get_txt_rotation(page)
                    else:
                        scan_pages.append(i)

                    # FIX ROTATION
                    original_rotation = page.rotation
                    if original_rotation != 0:
                        page.set_rotation(0)

                    img_path = self.temp_dir / f"{pdf_path.stem}_{i}.png"
                    page.get_pixmap(matrix=pymupdf.Matrix(SCALE, SCALE)).save(img_path)

                    # PREDICTION MODEL
                    try:
                        results = list(self.layout_model.predict(str(img_path)))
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

                        rect = pymupdf.Rect(x1 / SCALE, y1 / SCALE, x2 / SCALE, y2 / SCALE)

                        table_data = {
                            "page_type": page_type,
                            "coordinates": self.fmt_coord(
                                x1 / SCALE, y1 / SCALE, x2 / SCALE, y2 / SCALE
                            ),
                        }

                        table_data.update(self.table_metadata(page, rect, page_type))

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

                    if page_tables:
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
                table_page_numbers = sorted(int(page_no) for page_no in data["table_pages"])

                metadata = data["metadata"]
                metadata["text_pages"] = "||".join(map(str, text_pages))
                metadata["text_page_count"] = len(text_pages)
                metadata["scanned_pages"] = "||".join(map(str, scan_pages))
                metadata["scan_page_count"] = len(scan_pages)
                metadata["pdf_scan_ratio"] = (
                    round(len(scan_pages) / len(doc), 2) if len(doc) else 0
                )
                metadata["table_pages"] = "||".join(map(str, table_page_numbers))
                metadata["table_page_count"] = len(table_page_numbers)
                metadata["scan_and_table"] = "||".join(map(str, scan_and_table))
                metadata["to_parser"] = "||".join(map(str, to_parser))

                doc.close()

                output_path = self.output_dir / f"{pdf_path.stem}.json"

                with open(output_path, "w", encoding="utf-8") as f:
                    json.dump(data, f, indent=2, ensure_ascii=False)

                pdf_time = round(time.perf_counter() - pdf_start, 2)

                self.logger.info(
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

                self.logger.error(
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

        csv_path = self.output_dir / "execution_summary.csv"

        if execution_summary:
            with open(csv_path, "w", newline="", encoding="utf-8") as f:
                writer = csv.DictWriter(f, fieldnames=execution_summary[0].keys())
                writer.writeheader()
                writer.writerows(execution_summary)

        page_csv_path = self.output_dir / "page_summary.csv"

        if page_summary:
            with open(page_csv_path, "w", newline="", encoding="utf-8") as f:
                writer = csv.DictWriter(f, fieldnames=page_summary[0].keys())
                writer.writeheader()
                writer.writerows(page_summary)

        self.logger.info(
            f"ALL DONE | TOTAL_PDFS={len(pdf_files)} | "
            f"PDF_SUMMARY={csv_path} | "
            f"PAGE_SUMMARY={page_csv_path}"
        )

        print(f"\nPDF Summary → {csv_path}")
        print(f"Page Summary → {page_csv_path}")
        print("\nALL DONE.")



if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Layout -> selective table OCR -> numeric geometry")
    parser.add_argument("folder_path", type=Path)
    parser.add_argument("--pdf", type=Path, default=None)
    parser.add_argument("--output-dir", type=Path, default=None)
    parser.add_argument("--dpi", type=int, default=250)
    parser.add_argument("--min-native-tokens", type=int, default=3)
    parser.add_argument("--ocr-psm", type=int, default=6)
    args = parser.parse_args()
    handler = FinancialTableHandler(args.folder_path, args.output_dir, args.dpi,
                                    args.min_native_tokens, args.ocr_psm)
    if args.pdf:
        handler.process_pdf(args.pdf)
    else:
        handler.run()
