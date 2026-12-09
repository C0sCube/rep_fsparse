import re
import json
import base64
import requests
from datetime import datetime
from pathlib import Path
import logging
from openpyxl import load_workbook, Workbook
from playwright.sync_api import sync_playwright

INPUT_FILE = "EXCEL_DATA.xlsx"
OUTPUT_FILE = "IndiaPost_Output.xlsx"
CAPTCHA_FOLDER = Path("captchas")
JSON_FOLDER = Path("json_output")

API_URL = "http://172.17.0.231:8012/v1/chat/completions"
MODEL = "Qwen/Qwen3.6-35B-A3B-FP8"

API_HEADERS = {
    "Authorization": "dummy",
    "Content-Type": "application/json",
}
FIELDS = [
    "office_id",
    "office_name",
    "office_type_id",
    "office_type_code",
    "email_id",
    "pincode",
    "contact_number",
    "reporting_office_id",
    "office_status_id",
    "csi_facility_id",
    "closed_date",
    "supported_document_path",
    "admin_flag",
    "sol_id",
    "pli_id",
    "gstn_code",
    "pao_code",
    "pao_office_id",
    "pao_office_name",
    "atm_id",
    "qr_terminal_id",
    "weg_code",
    "office_level",
    "dac",
    "working_days",
    "working_hours_from",
    "working_hours_to",
    "valid_from",
    "valid_to",
    "remarks",
    "approval_status",
    "approved_by",
    "created_by",
    "created_date",
    "updated_by",
    "updated_date",
    "delivery_office_flag",
    "office_class",
    "approved_date",
    "modified_flag",
    "deleted_flag",
    "office_status",
    "order_memo_number",
    "admin_office_id",
    "office_location_id",
    "office_address1",
    "office_address2",
    "office_address3",
    "office_street",
    "landmark",
    "city_name",
    "state_name",
    "taluk_name",
    "village_name",
    "latitude",
    "longitude",
    "office_hierarchy_id",
    "circle_name",
    "circle_code",
    "circle_office_id",
    "region_name",
    "region_office_id",
    "division_name",
    "division_office_id",
    "sub_division_name",
    "sub_division_office_id",
    "ho_id",
    "ho_name",
    "hro_id",
    "hro_name",
    "so_id",
    "so_name",
    "sro_id",
    "sro_name",
    "accounting_office_id",
    "accounting_office_name",
    "bo_id",
    "bo_name",
    "ddo_code",
    "ddo_office_id",
    "ddo_office_name",
    "reporting_office_name",
    "office_type_desc",
    "head_of_the_office",
    "urban_rural",
]


LOG_FOLDER = Path("logs")
LOG_FOLDER.mkdir(parents=True, exist_ok=True)

LOG_FILE = LOG_FOLDER / (f"IndiaPost_{datetime.now():%Y%m%d_%H%M%S}.log")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    handlers=[
        logging.FileHandler(LOG_FILE, encoding="utf-8"),
        logging.StreamHandler(),
    ],
)

logger = logging.getLogger("IndiaPostCrawler")


def read_captcha(image_path):
    image64 = base64.b64encode(Path(image_path).read_bytes()).decode("utf-8")

    payload = {
        "model": MODEL,
        "messages": [
            {
                "role": "user",
                "content": [
                    {
                        "type": "text",
                        "text": (
                            "Read the visible CAPTCHA characters from left "
                            "to right. Return only the letters and digits, "
                            "without spaces, punctuation, markdown, labels "
                            "or explanation."
                        ),
                    },
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:image/png;base64,{image64}"},
                    },
                ],
            }
        ],
        "temperature": 0,
        "max_tokens": 20,
        "chat_template_kwargs": {"enable_thinking": False},
    }

    response = requests.post(
        API_URL,
        headers=API_HEADERS,
        json=payload,
        timeout=60,
    )

    response.raise_for_status()

    result = response.json()["choices"][0]["message"]["content"]

    result = re.sub(r"[^A-Za-z0-9]", "", result)

    if not result:
        raise ValueError("OCR returned an empty CAPTCHA")

    return result


class IndiaPostCrawler:

    def __init__(self):
        self.data = []
        self.full_payload = None
        self.current_state = ""
        self.current_district = ""

        self.wb = Workbook()
        self.ws = self.wb.active
        self.ws.title = "Post Offices"
        self.ws.append(
            [
                "Input State",
                "Input District",
                *FIELDS,
                "Saved At",
            ]
        )

        CAPTCHA_FOLDER.mkdir(parents=True, exist_ok=True)
        JSON_FOLDER.mkdir(parents=True, exist_ok=True)

    def capture_response(self, response):
        try:
            text = response.text()

            if '"office_name"' not in text or '"pincode"' not in text:
                return

            match = re.search(r'1:(\{"data":.*?\})\s*(?:\n|$)', text)

            if match:
                payload = json.loads(match.group(1))
                self.data = payload.get("data", [])
                logger.info(
                    "DATA_CAPTURED | %s | %s | Records: %s",
                    self.current_state,
                    self.current_district,
                    len(self.data),
                )

        except UnicodeDecodeError:
            return

        except Exception as error:
            logger.error(
                "RESPONSE_ERROR | %s | %s",
                type(error).__name__,
                error,
            )

    def save_captcha(self, page, state, district):
        name = re.sub(r"[^\w-]", "_", f"{state}_{district}")

        path = CAPTCHA_FOLDER / f"{name}.png"

        captcha = page.locator('img[alt*="captcha" i]').first
        captcha.wait_for(state="visible", timeout=15000)
        captcha.screenshot(path=str(path))

        logger.info("CAPTCHA_SAVED | %s | %s | %s", state, district, path)
        return path

    def save_records(self, state, district):
        saved_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        for record in self.data:
            self.ws.append(
                [
                    state,
                    district,
                    *[record.get(field) for field in FIELDS],
                    saved_at,
                ]
            )

        self.wb.save(OUTPUT_FILE)

        logger.info(
            "SUCCESS | %s | %s | Records: %s | Excel saved: %s",
            state,
            district,
            len(self.data),
            OUTPUT_FILE,
        )

    def process(self, page, state, district):
        self.data = []

        page.goto(
            "https://www.indiapost.gov.in/locate-postoffice", wait_until="networkidle"
        )

        # Select search mode
        page.locator("#locate-search-mode").click()
        page.get_by_role("option", name="By State & District", exact=True).click()

        # Select state
        page.locator("#locate-state").click()
        page.get_by_role("option", name=state, exact=True).click()

        # Wait for districts to load
        page.locator("#locate-district").wait_for(state="visible", timeout=15000)

        page.wait_for_timeout(100)

        # Select district
        page.locator("#locate-district").click()
        page.get_by_role("option", name=district, exact=True).first.click()

        logger.info("START | %s | %s", state, district)

        for attempt in range(1, 6):
            self.data = []

            page.wait_for_timeout(1000)

            # self.save_captcha(page, state, f"{district}_attempt_{attempt}")

            # captcha = input(
            #     f"[{state} | {district}] " f"Enter CAPTCHA ({attempt}/3): "
            # ).strip()

            captcha_path = self.save_captcha(page, state, district)

            captcha = read_captcha(captcha_path)

            if not captcha:
                print("CAPTCHA cannot be empty.")
                continue

            page.locator("#captcha-input").fill(captcha)

            page.get_by_role("button", name=re.compile("search", re.I)).click()

            # Wait for failure alert or successful data
            captcha_failed = False
            location_not_found = False

            for _ in range(30):
                page.wait_for_timeout(500)

                if self.data:
                    break

                alert = page.locator('p[role="alert"]')

                if alert.count() and alert.is_visible():
                    if "CAPTCHA validation failed" in alert.inner_text():
                        captcha_failed = True
                        break

                    if "Location not found." in alert.inner_text():
                        location_not_found = True
                        break

            # Success: save only when data was captured
            if self.data:
                print(f"Captured {len(self.data)} records.")
                self.save_records(state, district)
                return True

            if location_not_found:
                logger.warning(
                    "LOCATION_NOT_FOUND | %s | %s",
                    state,
                    district,
                )
                return False

            # Failed CAPTCHA: retry
            if captcha_failed:
                remaining = 6 - attempt
                logger.warning(
                    "CAPTCHA_FAILED | %s | %s | Remaining attempts: %s",
                    state,
                    district,
                    remaining,
                )

                if remaining:
                    page.locator('[aria-label="Refresh CAPTCHA"]').click()

                    page.wait_for_timeout(1000)
                    page.locator("#captcha-input").fill("")
                    continue

            break

        logger.error(
            "FAILED | %s | %s | No data captured",
            state,
            district,
        )
        return False

    def run(self):
        sheet = load_workbook(INPUT_FILE)["Sheet2"]

        with sync_playwright() as p:
            browser = p.chromium.launch(channel="chrome", headless=False)

            page = browser.new_page()
            page.on("response", self.capture_response)

            for state, district, *_ in sheet.iter_rows(min_row=2, values_only=True):
                if state and district:
                    self.process(page, str(state).strip(), str(district).strip())

            browser.close()


if __name__ == "__main__":
    IndiaPostCrawler().run()
