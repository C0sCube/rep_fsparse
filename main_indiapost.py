import re
import json
import requests
from pathlib import Path

from openpyxl import load_workbook
from openpyxl import Workbook
from openpyxl.styles import Font, Border, Side, PatternFill
from playwright.sync_api import sync_playwright

EXCEL_FILE = "EXCEL_DATA.xlsx"


class IndiaPostCrawler:

    def __init__(self):

        self.post_office_data = []
        self.captcha_id = None
        self.captured_responses = []

        self.post_office_data = []

        self.output_wb = Workbook()
        self.output_ws = self.output_wb.active
        self.output_ws.title = "Post Offices"

        self.output_row = 2

        headers = [
            "Input State",
            "Input District",
            "Office Name",
            "Office Type",
            "Pincode",
            "Contact Number",
            "Address",
            "City",
            "State",
            "Taluk",
            "Village",
            "Division",
            "Region",
            "Circle",
            "HO Name",
            "SO Name",
            "Working Days",
            "Working Hours From",
            "Working Hours To",
            "Latitude",
            "Longitude",
            "Office Status",
        ]

        for col, value in enumerate(headers, start=1):

            cell = self.output_ws.cell(1, col)

            cell.value = value
            cell.font = Font(bold=True)

            cell.fill = PatternFill("solid", fgColor="D9EAD3")

    def save_records(self, state, district):

        if not self.post_office_data:
            return

        thin = Border(
            left=Side(style="thin"),
            right=Side(style="thin"),
            top=Side(style="thin"),
            bottom=Side(style="thin"),
        )

        for record in self.post_office_data:

            row_values = [
                state,
                district,
                record.get("office_name"),
                record.get("office_type_desc"),
                record.get("pincode"),
                record.get("contact_number"),
                record.get("office_address1"),
                record.get("city_name"),
                record.get("state_name"),
                record.get("taluk_name"),
                record.get("village_name"),
                record.get("division_name"),
                record.get("region_name"),
                record.get("circle_name"),
                record.get("ho_name"),
                record.get("so_name"),
                record.get("working_days"),
                record.get("working_hours_from"),
                record.get("working_hours_to"),
                record.get("latitude"),
                record.get("longitude"),
                record.get("office_status"),
            ]

            for col_num, value in enumerate(row_values, start=1):

                cell = self.output_ws.cell(self.output_row, col_num)

                cell.value = value
                cell.border = thin

            self.output_row += 1

        self.output_wb.save("IndiaPost_Output.xlsx")

        print(f"Saved {len(self.post_office_data)} records")

    def response_handler(self, response):

        try:

            content_type = response.headers.get("content-type", "")

            if (
                "text" not in content_type
                and "json" not in content_type
                and "x-component" not in content_type
            ):
                return

            text = response.text()

            if "captcha_id1" in text:

                match = re.search(r'"captcha_id1":"([^"]+)"', text)

                if match:

                    self.captcha_id = match.group(1)

                    print(f"\nCaptcha ID : {self.captcha_id}")

            if '"office_name"' in text and '"pincode"' in text and '"data"' in text:

                try:

                    match = re.search(r"1:(\{.*\})", text, re.DOTALL)

                    if not match:
                        return

                    payload = json.loads(match.group(1))

                    data = payload.get("data", [])

                    if data:

                        self.post_office_data = data

                        print(f"Captured {len(data)} records")

                except Exception as e:

                    print(f"Parse Error: {e}")

        except Exception:
            pass

    def save_captcha_image(self, page, state, district):
        safe_state = re.sub(r'[^\w-]', '_', state)
        safe_district = re.sub(r'[^\w-]', '_', district)

        file_name = f"captcha_{safe_state}_{safe_district}.png"

        captcha_image = page.locator(
            'img[alt*="captcha" i]'
        ).first

        captcha_image.wait_for(
            state="visible",
            timeout=15000
        )

        captcha_image.screenshot(
            path=file_name
        )

        print(f"Captcha image saved: {file_name}")
        return file_name

    def download_audio(self):

        if not self.captcha_id:
            return None

        url = (
            "https://app.indiapost.gov.in/"
            "becaptcha/generate/audio_bin"
            f"?captcha_id={self.captcha_id}"
        )

        response = requests.get(url, timeout=30)

        response.raise_for_status()

        file_name = f"{self.captcha_id}.wav"

        with open(file_name, "wb") as f:

            f.write(response.content)

        print(f"Audio saved : " f"{file_name}")

        return file_name

    def select_state(self, page, state):

        page.locator("#locate-state").click()

        page.get_by_role("option", name=state, exact=True).click()

    def select_district(self, page, district):

        page.wait_for_timeout(2000)

        page.locator("#locate-district").click()

        page.get_by_role("option", name=district, exact=True).click()

    def enter_captcha(self, page, captcha):

        page.locator("#captcha-input").fill(captcha)

    def click_search(self, page):

        page.get_by_role("button", name=re.compile("search", re.I)).click()

    def process_row(self, page, state, district):

        self.captcha_id = None
        self.captured_responses = []

        page.goto(
            "https://www.indiapost.gov.in/locate-postoffice", wait_until="networkidle"
        )

        page.locator("#locate-search-mode").click()

        page.get_by_role("option", name="By State & District", exact=True).click()

        self.select_state(page, state)

        self.select_district(page, district)

        page.wait_for_timeout(5000)

        try:
            self.save_captcha_image(
                page,
                state,
                district
            )
        except Exception as e:
            print(f"Could not save captcha image: {e}")

        if self.captcha_id:
            self.download_audio()

        captcha_value = input(
            f"\n[{state} | {district}] Enter captcha : "
        ).strip()

        self.enter_captcha(page, captcha_value)

        self.click_search(page)

        print("\nWaiting for search response...")

        page.wait_for_timeout(10000)

        self.save_records(state, district)

    def run(self):

        workbook = load_workbook(EXCEL_FILE)

        sheet = workbook["Sheet2"]

        with sync_playwright() as p:

            browser = p.chromium.launch(
                executable_path=(
                    r"C:\Program Files" r"\Google\Chrome" r"\Application" r"\chrome.exe"
                ),
                headless=False,
            )

            page = browser.new_page()

            page.on("response", self.response_handler)

            for row in sheet.iter_rows(min_row=2, values_only=True):

                state = row[0]
                district = row[1]

                if not state or not district:
                    continue

                state = str(state).strip()

                district = str(district).strip()

                print(f"\n{'=' * 80}")
                print(state, district)

                self.process_row(page, state, district)

            browser.close()


if __name__ == "__main__":

    IndiaPostCrawler().run()
