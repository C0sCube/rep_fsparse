import os, re, time, inspect
import ocrmypdf  # type: ignore
from app.logger import get_global_logger, log_exceptions
import fitz # type: ignore
from PIL import Image, ImageDraw, ImageFont #type: ignore
import pandas as pd #type: ignore
from pathlib import Path
from app.utils import Helper
from app.konstant import (
    OUTPUT_DIR, REPORT_DIR,
    JSON_DIR
)


class AMCPARSER:
    def __init__(self, config:dict, path:str):
        self.CONFIG = config
        self.UTILS = Helper()
        self.FILE_NAME = Path(path).name
        self.PDF_PATH = str(path)
        
        self.OUTPUTPATH = OUTPUT_DIR
        folder_dir = Path(self.OUTPUTPATH) / Path(path).stem
        folder_dir.mkdir(parents=True, exist_ok=True)
        self.FOLDER_DIR = folder_dir
        self.REPORTPATH = Path(REPORT_DIR)
        self.REPORTPATH.mkdir(parents=True, exist_ok=True)
        self.JSONPATH = Path(JSON_DIR)
        self.JSONPATH.mkdir(parents=True, exist_ok=True)
        self.logger = get_global_logger()
        
    #HIGHLIGHT
    
    @staticmethod
    def __pdf_report(data, path: str, sheet_name:str):

        excel_path = Path(path) / f"{Path(sheet_name).stem}_REPORT.xlsx"
        df = pd.DataFrame(data)
        if df.empty:
            return df

        if 'indices' in df.columns:
            try:
                df_exp = df["indices"].apply(lambda x: pd.Series(x) if isinstance(x, list) else pd.Series())
                df_exp.columns = [f"idx_{i+1}" for i in range(df_exp.shape[1])]
                df_exp = df_exp.dropna(axis=1, how='all')
                df_final = pd.concat([df.drop(columns=["indices"]), df_exp], axis=1)
            except Exception as e:
                print(f"[ERROR] Expanding indices failed: {e}")
                df_final = df
        else:
            df_final = df

        with pd.ExcelWriter(excel_path, engine="openpyxl") as writer:
            df_final.to_excel(writer, sheet_name=Path(sheet_name).stem[:31], index=False)

        return df_final
        
    @log_exceptions()
    def _get_normal_title(self, path: str, title_regex: str, bbox):
        func = inspect.currentframe().f_code.co_name
        self.logger.info(f"▶ Start {func} | file={path}")
        title_detected,escape_regex = {},self.CONFIG.get("escape_regex","[^A-Za-z0-9\\s\\-_&\\+\\(\\)\\:]+")

        with fitz.open(path) as doc:
            for pgn, page in enumerate(doc):
                try:
                    if str(path).endswith("_ocr.pdf"):
                        title_text = " ".join(page.get_text("text").split("\n"))
                    else:
                        title_text = " ".join(page.get_text("text", clip=bbox).split("\n"))
                    title_text = re.sub(escape_regex, "", title_text).strip()
                    # print(title_text)
                    title_match = re.search(title_regex, title_text, re.DOTALL | re.IGNORECASE)
                    title = (
                        " ".join(title_match.group(0).split()) if title_match else ""
                    )
                    # print(title)
                    if title:self.logger.info(f"Page {pgn} → Title Found: {title}")
                    else:self.logger.debug(f"Page {pgn} → No title detected in '{title_text[:50]}...'")
                    title_detected[pgn] = title

                except Exception as e:
                    self.logger.warning(f"Partial read failed on page {pgn}: {e}")
                    continue
                
        self.logger.debug(f"{func} complete | {len(title_detected)} pages scanned")
        
        return title_detected

    @log_exceptions()
    def _get_ocr_title(self, path: str, title_regex: str, bbox):
        func = inspect.currentframe().f_code.co_name
        self.logger.info(f"▶ {func} | OCR processing for {self.FILE_NAME}")

        clipped_pdf = str(Path(path).with_name(Path(path).stem + "_clipped.pdf"))
        ocr_pdf = str(Path(path).with_name(Path(path).stem + "_ocr.pdf"))

        with fitz.open(path) as doc, fitz.open() as new_doc:
            for page_num in range(len(doc)):
                new_page = new_doc.new_page(width=bbox[2] - bbox[0], height=bbox[3] - bbox[1])
                new_page.show_pdf_page(new_page.rect, doc, page_num, clip=bbox)
            new_doc.save(clipped_pdf)

        try:
            # run OCR externally
            time.sleep(1)
            ocrmypdf.ocr(clipped_pdf, ocr_pdf, deskew=True, force_ocr=True)
        except PermissionError as e:
            self.logger.warning(f"[Permission Denied] while writing: {ocr_pdf} | {e}")
            return {}
        except Exception:
            raise  # let decorator log unexpected issues
        
        self.logger.debug(f"OCR complete — passing to _get_normal_title()")
        # print(ocr_pdf)
        return self._get_normal_title(ocr_pdf, title_regex, bbox)
    
    @log_exceptions()  
    def _ocr_pdf(self,path:str):
        func = inspect.currentframe().f_code.co_name
        self.logger.info(f"▶ {func} | Performing full-page OCR on {self.FILE_NAME}")
        ocr_path = str(Path(path).with_name(Path(path).stem + "_all_ocr.pdf"))
        time.sleep(2)
        ocrmypdf.ocr(path, ocr_path, deskew=True, force_ocr=True)
        return ocr_path

    @log_exceptions()
    def check_and_highlight(self, path, save_htld_pdf=False, save_report=True):
        func = inspect.currentframe().f_code.co_name
        self.logger.info(f"▶ Start {func} | file={self.FILE_NAME}")

        data,output_path = [],str(Path(path).with_name(Path(path).stem + "_hltd.pdf"))
        title_regex, bbox, ocr = self.CONFIG["title_info"]['pattern'], self.CONFIG["title_info"]['bbox'], self.CONFIG["title_info"].get("ocr", False)
        financial_terms = self.CONFIG.get("financial_indices", [])
        if isinstance(financial_terms, str):
            financial_terms = [x.strip() for x in financial_terms.split(",") if x.strip()]

        detected_titles = (
            self._get_ocr_title(path, title_regex, bbox)
            if ocr
            else self._get_normal_title(path, title_regex, bbox)
        )

        print(detected_titles)
        
        path_pdf = self._ocr_pdf(path) if self.CONFIG.get("pdf_ocr", False) else path
        with fitz.open(path_pdf) as doc:
            for pgn, page in enumerate(doc):
                highlight_count, found_indices = 0, []
                for block in page.get_text("dict")["blocks"]:
                    if "lines" not in block:
                        continue
                    for line in block["lines"]:
                        # print(line["spans"])
                        for span in line["spans"]:
                            text = self.UTILS._remove_non_word_space_chars(span["text"])
                            # print(span["text"])
                            for indice in financial_terms:
                                if re.search(rf"\b{re.escape(indice)}\b", text, re.IGNORECASE):
                                    if indice not in found_indices:
                                        found_indices.append(indice)
                                        highlight_count += 1
                                    if save_htld_pdf:
                                        page.add_highlight_annot(fitz.Rect(span["bbox"]))
                                    break
                
                # self.logger.info("|".join(found_indices))
                
                data.append({
                    "page": pgn,
                    "title": detected_titles.get(pgn, ""),
                    "highlight_count": highlight_count,
                    "indices": found_indices
                })

            if save_htld_pdf:
                doc.save(output_path)

        df_report = pd.DataFrame(data)
        self.logger.debug(
            "\n Highlight Report — %s\n%s\n%s",
            self.FILE_NAME,
            df_report.to_string(index=False, justify="center"),
            "-" * 80,
        )

        if save_report and data:
            AMCPARSER.__pdf_report(data, self.REPORTPATH, self.FILE_NAME)

        self.logger.info(f"{func} done | total_pages={len(data)}, highlights={sum(d['highlight_count'] for d in data)}")
        return {
            d["page"]: d["title"]
            for d in data
            if d["title"] and d["highlight_count"] >= self.CONFIG.get("max_highlight", self.CONFIG.get("max_financial_index_highlight", 1))
        }, path_pdf
    
    def get_regions(self):
        regions = []
        title = self.CONFIG.get("title_info", {})
        if title.get("bbox"):
            regions.append({"name": "title", "bbox": title["bbox"]})
        clips = self.CONFIG.get("clip_data", [])
        if isinstance(clips, dict):
            clips = clips.get("regions", [])
        for idx, item in enumerate(clips):
            if not isinstance(item, dict) or not item.get("bbox"):
                continue
            regions.append({"name": str(item.get("name") or item.get("region") or f"region_{idx}"), "bbox": item["bbox"]})
        if not regions:
            raise ValueError("No title_info.bbox or clip_data[*].bbox configured")
        return regions
    
    def make_image(self,page, regions, dpi=200, padding=5, draw_labels=True, gray_only=False):
        """BBox units are PDF page points. Red annotations are added after grayscale."""
        if dpi <= 0 or padding < 0:
            raise ValueError("dpi must be positive and padding nonnegative")
        pix = page.get_pixmap(matrix=fitz.Matrix(dpi / 72, dpi / 72), alpha=False, colorspace=fitz.csGRAY)
        original = Image.frombytes("L", (pix.width, pix.height), pix.samples)
        result = Image.new("L", original.size, 255)
        scale = dpi / 72
        boxes = []
        for region in regions:
            coords = region["bbox"]
            if len(coords) != 4:
                raise ValueError(f"Invalid bbox: {coords}")
            rect = fitz.Rect(coords).normalize()
            # Bboxes refer to the unrotated PDF page coordinate system. Page rotation is
            # accounted for when mapping to rendered pixels.
            rect = fitz.Rect(rect.x0 - padding, rect.y0 - padding,
                            rect.x1 + padding, rect.y1 + padding)
            rect = rect * page.rotation_matrix
            rect = rect.normalize()
            x0 = max(0, min(original.width, round((rect.x0 - page.rect.x0) * scale)))
            y0 = max(0, min(original.height, round((rect.y0 - page.rect.y0) * scale)))
            x1 = max(0, min(original.width, round((rect.x1 - page.rect.x0) * scale)))
            y1 = max(0, min(original.height, round((rect.y1 - page.rect.y0) * scale)))
            if x1 <= x0 or y1 <= y0:
                self.logger.warning("Region %s outside page; skipped", region["name"])
                continue
            result.paste(original.crop((x0, y0, x1, y1)), (x0, y0))
            boxes.append((region["name"], (x0, y0, x1, y1)))
        if not boxes:
            raise ValueError("All configured regions are outside the PDF page")
        if not gray_only:
            result = result.convert("RGB")
            draw = ImageDraw.Draw(result)
            font = ImageFont.load_default()
            for name, (x0, y0, x1, y1) in boxes:
                draw.rectangle((x0, y0, x1 - 1, y1 - 1), outline=(220, 0, 0), width=3)
                if draw_labels:
                    # Draw in the masked area above the region where possible.
                    label = name[:60]
                    bb = draw.textbbox((0, 0), label, font=font)
                    tw, th = bb[2] - bb[0], bb[3] - bb[1]
                    ly = y0 - th - 6 if y0 >= th + 8 else y0 + 4
                    lx = min(x0 + 4, max(0, result.width - tw - 8))
                    draw.rectangle((lx - 2, ly - 2, lx + tw + 3, ly + th + 3), fill="white")
                    draw.text((lx, ly), label, font=font, fill=(220, 0, 0))
        return result

    def preprocess_selected_pages(self, selected_pages, dpi=200, padding=5, gray_only=False, pdf_path=None):
        """selected_pages: dict {zero_based_page: title}, or iterable of zero-based pages.

        Returns a list of saved JPG paths, in page order. Does not alter the source PDF.
        """
        path = str(pdf_path or self.PDF_PATH)
        regions = self.get_regions()

        page_indices = sorted(set(int(p) for p in selected_pages))
        saved = []
        with fitz.open(path) as doc:
            for page_idx in page_indices:
                if not 0 <= page_idx < len(doc):
                    self.logger.warning("Page index %s outside PDF (0..%s)", page_idx, len(doc) - 1)
                    continue
                try:
                    img = self.make_image(doc[page_idx], regions, dpi=dpi, padding=padding,
                                    gray_only=gray_only)
                    out = self.FOLDER_DIR / f"page_{page_idx + 1}.jpg"
                    img.save(out, format="JPEG", quality=95, subsampling=0)
                    saved.append(out)
                    self.logger.info("Saved %s", out)
                except Exception:
                    self.logger.exception("Failed page %s", page_idx + 1)
        return saved

class BaseAMC(AMCPARSER):
    def __init__(self, config: dict,path: str):
        AMCPARSER.__init__(self, config, path)