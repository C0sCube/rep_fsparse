from __future__ import annotations

import argparse
from collections import Counter
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.worksheet.datavalidation import DataValidation
from openpyxl.workbook.defined_name import DefinedName
from openpyxl.utils import get_column_letter


TABLE_MAP = {
    1: ("Portfolio Manager", "General information"),
    2: ("Not mapped", "Overall client breakdown"),
    3: ("Portfolio Manager AUM", "Overall AUM by PMS service and asset class"),
    4: ("Portfolio Manager", "Services offered"),
    5: ("PMS Clients", "Discretionary client breakdown"),
    6: ("PMS Portfolio", "Discretionary investment approach-level AUM"),
    7: ("Funds Inflow Outflow", "Discretionary funds inflow / outflow"),
    8: ("PMS Transaction Data", "Discretionary transactions and turnover"),
    9: ("Scheme Returns - Discretionary", "Discretionary performance / TWRR"),
    10: ("Ratio Returns - Discretionary", "Discretionary portfolio turnover ratio"),
    11: ("PMS Clients", "Non-discretionary client breakdown"),
    12: ("PMS Portfolio", "Non-discretionary AUM"),
    13: ("Funds Inflow Outflow", "Non-discretionary funds inflow / outflow"),
    14: ("PMS Transaction Data", "Non-discretionary transactions and turnover"),
    15: ("Ratio Returns - Non Discretiona", "Non-discretionary performance summary"),
    16: ("PMS Clients", "Advisory client breakdown"),
    17: ("PMS Clients", "Co-investment client breakdown"),
    18: ("PMS Portfolio / Funds Inflow Outflow", "Co-investment AUM and funds inflow / outflow"),
    19: ("Not mapped", "Complaints"),
}

NAVY = "17365D"
BLUE = "D9EAF7"
PALE = "EEF4FA"
WHITE = "FFFFFF"
GREY = "666666"
THIN_BLUE = Side(style="thin", color="B7C9D6")


class SEBIIntermediateBuilder:
    def __init__(self, source: Path, output: Path):
        self.source = source
        self.output = output

    @staticmethod
    def clean(value):
        if value is None:
            return None
        if isinstance(value, str):
            value = value.strip()
            return value or None
        return value

    def read_source(self):
        src = load_workbook(self.source, data_only=True, read_only=False)
        table_sheets = []
        max_raw_cols = 0
        managers = set()
        manager_table_counts = Counter()
        records = []

        for table_no in range(1, 20):
            name = f"Table{table_no}"
            if name not in src.sheetnames:
                continue
            ws = src[name]
            raw_cols = max(0, ws.max_column - 4)
            max_raw_cols = max(max_raw_cols, raw_cols)
            final_key, heading = TABLE_MAP[table_no]

            for row_idx in range(1, ws.max_row + 1):
                manager = self.clean(ws.cell(row_idx, 1).value)
                if not manager:
                    continue
                year = self.clean(ws.cell(row_idx, 2).value)
                month = self.clean(ws.cell(row_idx, 3).value)
                raw = [ws.cell(row_idx, col).value for col in range(5, ws.max_column + 1)]
                while raw and raw[-1] is None:
                    raw.pop()
                records.append((manager, f"Table {table_no}", final_key, heading,
                                year, month, row_idx, raw))
                managers.add(manager)
                manager_table_counts[(manager, table_no)] += 1

        if not records:
            raise ValueError("No manager rows found in Table1..Table19.")
        return records, sorted(managers, key=str.casefold), max_raw_cols, manager_table_counts

    def build(self):
        records, managers, max_raw_cols, manager_table_counts = self.read_source()
        wb = Workbook()
        dash = wb.active
        dash.title = "Dashboard"
        validate = wb.create_sheet("Validate")
        data = wb.create_sheet("SEBI_DATA")
        lists = wb.create_sheet("_Lists")
        lists.sheet_state = "hidden"

        # Consolidated waterfall data.
        headers = ["Manager Name", "Source Table No.", "Final Sheet Key",
                   "Section / Table Heading", "Report Year", "Report Month", "Source Row"]
        headers += [f"Cell {i}" for i in range(1, max_raw_cols + 1)]
        data.append(headers)
        for manager, table_no, final_key, heading, year, month, source_row, raw in records:
            data.append([manager, table_no, final_key, heading, year, month, source_row]
                        + raw + [None] * (max_raw_cols - len(raw)))

        data.freeze_panes = "A2"
        data.auto_filter.ref = data.dimensions
        data.sheet_view.showGridLines = False
        data.row_dimensions[1].height = 32
        for cell in data[1]:
            cell.font = Font(name="Arial", bold=True, color=WHITE)
            cell.fill = PatternFill("solid", fgColor=NAVY)
            cell.alignment = Alignment(vertical="center", wrap_text=True)
        widths = {1: 43, 2: 17, 3: 34, 4: 48, 5: 12, 6: 14, 7: 12}
        for col, width in widths.items():
            data.column_dimensions[get_column_letter(col)].width = width
        for col in range(8, 8 + max_raw_cols):
            data.column_dimensions[get_column_letter(col)].width = 24
        for row in data.iter_rows(min_row=2):
            for cell in row:
                cell.font = Font(name="Arial", size=10)
                cell.alignment = Alignment(vertical="top", wrap_text=True)
                cell.border = Border(bottom=Side(style="hair", color="D9E2F3"))

        # Hidden unique manager list + workbook-level name for dropdown.
        lists["A1"] = "Manager Name"
        for idx, manager in enumerate(managers, 2):
            lists.cell(idx, 1, manager)
        try:
            wb.defined_names.add(DefinedName("ManagerList", attr_text=f"'_Lists'!$A$2:$A${len(managers)+1}"))
        except AttributeError:
            wb.defined_names["ManagerList"] = DefinedName("ManagerList", attr_text=f"'_Lists'!$A$2:$A${len(managers)+1}")

        # Validate view: FILTER spills the selected manager's rows in waterfall order.
        validate.sheet_view.showGridLines = False
        validate.merge_cells(start_row=1, start_column=1, end_row=1, end_column=len(headers))
        validate["A1"] = "SEBI DATA — MANAGER VALIDATION VIEW"
        validate["A1"].font = Font(name="Arial", size=16, bold=True, color=WHITE)
        validate["A1"].fill = PatternFill("solid", fgColor=NAVY)
        validate["A1"].alignment = Alignment(vertical="center")
        validate.row_dimensions[1].height = 30
        validate["A2"] = "Select manager"
        validate["A2"].font = Font(bold=True, color=NAVY)
        validate["B2"] = managers[0]
        validate["B2"].fill = PatternFill("solid", fgColor="FFF2CC")
        validate["B2"].font = Font(bold=True, color=NAVY)
        validate["B2"].alignment = Alignment(wrap_text=True)
        validate.column_dimensions["A"].width = 43
        validate.column_dimensions["B"].width = 24
        dv = DataValidation(type="list", formula1="=ManagerList", allow_blank=False)
        dv.error = "Select a manager from the dropdown list."
        dv.errorTitle = "Invalid manager"
        dv.prompt = "Choose a manager to display their extracted tables below."
        dv.promptTitle = "Manager selection"
        validate.add_data_validation(dv)
        dv.add(validate["B2"])
        validate["A3"] = "The view below updates when you change the manager. Requires Excel 365 / Excel 2021 or later (FILTER)."
        validate["A3"].font = Font(italic=True, color=GREY, size=9)
        validate.merge_cells(start_row=3, start_column=1, end_row=3, end_column=min(len(headers), 8))
        for col, value in enumerate(headers, 1):
            c = validate.cell(5, col, value)
            c.font = Font(bold=True, color=WHITE)
            c.fill = PatternFill("solid", fgColor=NAVY)
            c.alignment = Alignment(wrap_text=True, vertical="center")
        validate.row_dimensions[5].height = 32
        last_data_row = len(records) + 1
        last_col = get_column_letter(len(headers))
        validate["A6"] = f'=FILTER(SEBI_DATA!$A$2:${last_col}${last_data_row},SEBI_DATA!$A$2:$A${last_data_row}=$B$2,"No data")'
        validate["A6"].font = Font(name="Arial", size=10)
        validate.freeze_panes = "A6"
        for col, width in widths.items():
            validate.column_dimensions[get_column_letter(col)].width = width
        for col in range(8, 8 + max_raw_cols):
            validate.column_dimensions[get_column_letter(col)].width = 24
        validate.sheet_properties.pageSetUpPr.fitToPage = True
        validate.page_setup.fitToWidth = 1
        validate.page_setup.fitToHeight = 0
        validate.sheet_view.zoomScale = 80

        # Generic dashboard with counts and table inventory.
        dash.sheet_view.showGridLines = False
        dash.merge_cells("A1:F1")
        dash["A1"] = "SEBI PORTFOLIO MANAGER — INTERMEDIATE DATA"
        dash["A1"].font = Font(name="Arial", size=17, bold=True, color=WHITE)
        dash["A1"].fill = PatternFill("solid", fgColor=NAVY)
        dash["A1"].alignment = Alignment(vertical="center")
        dash.row_dimensions[1].height = 34
        dash["A3"], dash["B3"] = "Metric", "Value"
        for c in dash[3][:2]:
            c.font = Font(bold=True, color=WHITE)
            c.fill = PatternFill("solid", fgColor=NAVY)
        metrics = [
            ("Unique managers", len(managers)),
            ("Extracted table rows", len(records)),
            ("Source tables found", len({r[1] for r in records})),
            ("Expected source tables", 19),
            ("Validation view", "Validate sheet — choose a manager in B2"),
        ]
        for r, (label, value) in enumerate(metrics, 4):
            dash.cell(r, 1, label)
            dash.cell(r, 2, value)
            dash.cell(r, 1).font = Font(bold=True, color=NAVY)
            dash.cell(r, 2).fill = PatternFill("solid", fgColor=PALE)
        dash["A11"] = "Table inventory"
        dash["A11"].font = Font(size=12, bold=True, color=NAVY)
        for col, title in enumerate(["Source Table", "Section / Table Heading", "Final Sheet Key"], 1):
            c = dash.cell(12, col, title)
            c.font = Font(bold=True, color=WHITE)
            c.fill = PatternFill("solid", fgColor=NAVY)
        for r, (no, (key, heading)) in enumerate(TABLE_MAP.items(), 13):
            dash.cell(r, 1, f"Table {no}")
            dash.cell(r, 2, heading)
            dash.cell(r, 3, key)
            for c in dash[r][:3]:
                c.alignment = Alignment(vertical="top", wrap_text=True)
                c.border = Border(bottom=THIN_BLUE)
        dash.column_dimensions["A"].width = 28
        dash.column_dimensions["B"].width = 58
        dash.column_dimensions["C"].width = 40
        dash.column_dimensions["D"].width = 16
        dash.column_dimensions["E"].width = 16
        dash.column_dimensions["F"].width = 16
        dash.freeze_panes = "A3"

        wb.calculation.fullCalcOnLoad = True
        wb.calculation.forceFullCalc = True
        wb.calculation.calcMode = "auto"
        self.output.parent.mkdir(parents=True, exist_ok=True)
        wb.save(self.output)
        return len(managers), len(records), len(headers)


def main():
    parser = argparse.ArgumentParser(description="Build the SEBI intermediary validation workbook.")
    parser.add_argument("source", nargs="?", default="SEBI_DATA_031220261517.xlsx")
    parser.add_argument("output", nargs="?", default="SEBI_INTERMEDIATE_VALIDATION.xlsx")
    args = parser.parse_args()
    builder = SEBIIntermediateBuilder(Path(args.source), Path(args.output))
    managers, rows, cols = builder.build()
    print(f"Created: {args.output}")
    print(f"Managers: {managers:,} | Data rows: {rows:,} | Columns: {cols}")


if __name__ == "__main__":
    main()
