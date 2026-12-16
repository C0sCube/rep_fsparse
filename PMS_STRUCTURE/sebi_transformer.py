from __future__ import annotations

import re
from datetime import date, datetime
from calendar import monthrange
from pathlib import Path
from collections import defaultdict

from openpyxl import load_workbook


class SEBITransformer:
    """Transform the SEBI_DATA intermediary workbook into the analyst template."""

    SERVICE = {
        "discretionary": "Discretionary",
        "non-discretionary": "Non Discretionary Services",
        "non discretionary": "Non Discretionary Services",
        "advisory": "Advisory Services",
        "co-investment": "Co-investment Services",
        "co investment": "Co-investment Services",
    }

    # Table numbers refer to the current intermediary workbook's layout.
    # Similar-looking client tables are distinguished by their source table sheet.
    TABLE_ROLE = {
        1: "manager", 2: "overall_clients", 3: "overall_aum", 4: "services",
        5: "discretionary_clients", 6: "discretionary_portfolio",
        7: "discretionary_flows", 8: "discretionary_transactions",
        9: "discretionary_returns", 10: "discretionary_ptr",
        11: "non_discretionary_clients", 12: "non_discretionary_aum",
        13: "non_discretionary_flows", 14: "non_discretionary_transactions",
        15: "non_discretionary_performance", 16: "advisory_clients",
        17: "coinvestment_clients", 18: "coinvestment_aum_flows",
        19: "complaints",
    }

    def __init__(self, source_file, template_file, output_file):
        self.source_file = Path(source_file)
        self.template_file = Path(template_file)
        self.output_file = Path(output_file)
        self.source = load_workbook(self.source_file, data_only=True)
        self.output = load_workbook(self.template_file)
        self.data = defaultdict(dict)
        self.report_date = None
        self.header_rows = {
            "Portfolio Manager": 5, "Portfolio Manager AUM": 3, "PMS Clients": 6,
            "PMS Portfolio": 4, "Funds Inflow Outflow": 7, "PMS Transaction Data": 3,
            "Scheme Returns - Discretionary": 3, "Ratio Returns - Discretionary": 4,
            "Ratio Returns - Non Discretiona": 3,
        }
        for sheet, header in self.header_rows.items():
            ws = self.output[sheet]
            if ws.max_row > header:
                ws.delete_rows(header + 1, ws.max_row - header)

    @staticmethod
    def clean(value):
        if value is None:
            return None
        value = str(value).replace("\xa0", " ").strip()
        return re.sub(r"\s+", " ", value) or None

    @staticmethod
    def number(value):
        if value is None:
            return None
        value = str(value).strip().replace(",", "")
        if value in {"", "-", "—", "NA", "N/A"}:
            return None
        value = value.replace("(", "-").replace(")", "")
        try:
            return float(value)
        except ValueError:
            return value

    @staticmethod
    def service(value):
        text = (value or "").lower().strip()
        text = re.sub(r"\s+", " ", text)
        aliases = {
            "discretionary": "Discretionary",
            "discretionary service": "Discretionary",
            "non-discretionary": "Non Discretionary Services",
            "non discretionary": "Non Discretionary Services",
            "non-discretionary service": "Non Discretionary Services",
            "non discretionary service": "Non Discretionary Services",
            "advisory": "Advisory Services",
            "advisory service": "Advisory Services",
            "co-investment": "Co-investment Services",
            "co investment": "Co-investment Services",
            "co-investment service": "Co-investment Services",
            "co investment service": "Co-investment Services",
        }
        return aliases.get(text, value)

    @staticmethod
    def rows_for_manager(ws):
        grouped = defaultdict(list)
        for row in ws.iter_rows(values_only=True):
            manager = SEBITransformer.clean(row[0] if row else None)
            if manager:
                grouped[manager].append(row[4:])
        return grouped

    def read_source(self):
        for sheet_name, ws in ((s, self.source[s]) for s in self.source.sheetnames):
            match = re.fullmatch(r"Table(\d+)", sheet_name, re.I)
            if not match:
                continue
            table_no = int(match.group(1))
            role = self.TABLE_ROLE.get(table_no)
            if not role:
                continue
            for manager, rows in self.rows_for_manager(ws).items():
                self.data[manager][role] = rows
        return self.data

    def append(self, sheet_name, values, header_row):
        ws = self.output[sheet_name]
        row_no = ws.max_row + 1
        # Remove trailing template placeholders, but retain the template's header rows.
        while row_no > header_row + 1 and all(
            ws.cell(row_no - 1, c).value in (None, " ") for c in range(1, ws.max_column + 1)
        ):
            row_no -= 1
        for col, value in enumerate(values, 1):
            ws.cell(row_no, col, value)

    def metadata(self, rows):
        for row in rows:
            if len(row) >= 2 and self.clean(row[0]) and self.clean(row[0]).lower() in {
                "name of the portfolio manager", "portfolio manager name"
            }:
                return self.clean(row[1])
        return None

    def parse_manager(self, manager, tables):
        meta = {}
        for row in tables.get("manager", []):
            if len(row) >= 2 and row[0]:
                meta[self.clean(row[0]).lower()] = self.clean(row[1])
        name = meta.get("name of the portfolio manager") or manager
        year = None
        month = None
        for table_rows in tables.values():
            for row in table_rows:
                if len(row) >= 2 and row[0] is not None:
                    break
            # Metadata is stored in columns B/C of the source sheet; derive report date below.
        # Read year/month from the first source row for this manager.
        for sheet in self.source.sheetnames:
            if sheet.startswith("Table"):
                for row in self.source[sheet].iter_rows(values_only=True):
                    if self.clean(row[0]) == manager:
                        year, month = self.clean(row[1]), self.clean(row[2])
                        break
                if year and month:
                    break
        self.report_date = self.make_date(year, month)
        return name, meta

    @staticmethod
    def make_date(year, month):
        if not year or not month:
            return None
        try:
            dt = datetime.strptime(f"{month} {year}", "%B %Y")
            return date(dt.year, dt.month, monthrange(dt.year, dt.month)[1])
        except ValueError:
            return None

    def write_manager(self, manager, meta, tables):
        services = {}
        for row in tables.get("services", []):
            if len(row) >= 3 and row[1]:
                key = self.service(self.clean(row[1]))
                services[key] = self.clean(row[2]).capitalize()
        self.append("Portfolio Manager", [
            manager, meta.get("registration number"), self.make_date_from_meta(meta),
            meta.get("registered address of the portfolio manager") or meta.get("registered address"),
            self.strip_title(meta.get("name of principal officer")),
            meta.get("email id of the principal officer"),
            meta.get("contact number (direct) of the principal officer"),
            self.strip_title(meta.get("name of compliance officer")),
            meta.get("email id of the compliance officer"),
            services.get("Discretionary", "No"),
            services.get("Non Discretionary Services", "No"),
            services.get("Advisory Services", "No"),
            services.get("Co-investment Services", "No"),
        ], 5)

    @staticmethod
    def strip_title(value):
        if not value:
            return value
        return re.sub(r"^(Mr\.?|Mrs\.?|Ms\.?|Miss\.?)[ ]*", "", value, flags=re.I).strip()

    def make_date_from_meta(self, meta):
        value = meta.get("date of registration")
        if not value:
            return None
        try:
            return datetime.strptime(value, "%Y-%m-%d").date()
        except ValueError:
            return value

    def write_aum(self, manager, tables):
        rows = tables.get("overall_aum", [])
        for row in rows:
            # The service label is in the second source-table cell; data follows it.
            if len(row) < 13 or not self.clean(row[0]):
                continue
            service = self.service(self.clean(row[0]))
            if service not in self.SERVICE.values():
                continue
            values = [self.number(x) for x in row[1:13]]
            self.append("Portfolio Manager AUM", [manager, service, *values,
                self.report_date, "Crores"], 3)

    def client_values(self, rows, manager, service, coinvest=False):
        counts = amounts = None
        for row in rows:
            if len(row) < (7 if coinvest else 8):
                continue
            label = (self.clean(row[0]) or "").lower()
            values = [self.number(x) for x in row[1:8]]
            if "no. of unique" in label or "no. of clients" in label:
                counts = values
            elif "assets under management" in label or "value of the assets" in label:
                amounts = values
        if counts is None and amounts is None:
            return
        counts = counts or [None] * 7
        amounts = amounts or [None] * 7
        if coinvest:
            # Source categories: domestic corporates/non-corporates,
            # foreign corporates/non-residents/others, total.
            def expand(v):
                # The analyst template has no separate Foreign-Corporates column;
                # combine it with Foreign-Others rather than dropping that source value.
                foreign_others = None if v[2] is None and v[4] is None else (v[2] or 0) + (v[4] or 0)
                return [None, v[0], v[1], v[3], None, foreign_others, v[5]]
            counts, amounts = expand(counts), expand(amounts)
        vals = []
        for i in range(6):
            vals.extend([counts[i] if i < len(counts) else None,
                         amounts[i] if i < len(amounts) else None])
        vals.extend([counts[6] if len(counts) > 6 else None,
                     amounts[6] if len(amounts) > 6 else None])
        self.append("PMS Clients", [manager, service, *vals, self.report_date], 6)

    def write_clients(self, manager, tables):
        roles = [
            ("discretionary_clients", "Discretionary", False),
            ("non_discretionary_clients", "Non Discretionary Services", False),
            ("advisory_clients", "Advisory Services", False),
            ("coinvestment_clients", "Co-investment Services", True),
        ]
        for role, service, coinvest in roles:
            if role in tables:
                self.client_values(tables[role], manager, service, coinvest)

    def write_portfolio(self, manager, tables):
        # Discretionary approach-level AUM.
        for row in tables.get("discretionary_portfolio", []):
            approach = self.clean(row[0]) if row else None
            if not approach or approach.lower() in {"investment approach", "total"}:
                continue
            nums = [self.number(x) for x in row[1:14]]
            self.append("PMS Portfolio", [manager, approach, "Discretionary", *nums,
                self.report_date, "Crores"], 4)

        # Non-discretionary AUM is reported as a service-level total, not by approach.
        for row in tables.get("non_discretionary_aum", []):
            if len(row) < 12 or not self.clean(row[0]):
                continue
            if not isinstance(self.number(row[0]), (int, float)):
                continue
            nums = [self.number(x) for x in row[:12]]
            self.append("PMS Portfolio", [manager, "Total", "Non Discretionary Services", *nums,
                self.report_date, "Crores"], 4)

        # Co-investment AUM: source gives only unlisted classes, others and total.
        for row in tables.get("coinvestment_aum_flows", []):
            if len(row) < 7 or not isinstance(self.number(row[0]), (int, float)):
                continue
            source_aum = [self.number(x) for x in row[2:7]]
            nums = [None, source_aum[0], None, source_aum[1], None, source_aum[2],
                    None, None, None, None, source_aum[3], source_aum[4]]
            self.append("PMS Portfolio", [manager, "Co-investment", "Co-investment Services", *nums,
                self.report_date, "Crores"], 4)

    def write_flows(self, manager, tables):
        for row in tables.get("discretionary_flows", []):
            approach = self.clean(row[0]) if row else None
            if not approach or approach.lower() in {"investment approach", "total"}:
                continue
            vals = [self.number(x) for x in row[1:7]]
            if not all(isinstance(v, (int, float)) for v in vals):
                continue
            self.append("Funds Inflow Outflow", [approach, "Discretionary", *vals,
                self.report_date, "Crores"], 7)

        for row in tables.get("non_discretionary_flows", []):
            if len(row) < 6 or not isinstance(self.number(row[0]), (int, float)):
                continue
            vals = [self.number(x) for x in row[:6]]
            self.append("Funds Inflow Outflow", ["Total", "Non Discretionary Services", *vals,
                self.report_date, "Crores"], 7)

        for row in tables.get("coinvestment_aum_flows", []):
            if len(row) < 2 or not isinstance(self.number(row[0]), (int, float)):
                continue
            vals = [self.number(row[0]), self.number(row[1]), None, None, None, None]
            self.append("Funds Inflow Outflow", ["Co-investment", "Co-investment Services", *vals,
                self.report_date, "Crores"], 7)

    def transaction_values(self, rows):
        result = {"sales": None, "purchase": None}
        for row in rows:
            if len(row) < 3:
                continue
            label = (self.clean(row[1]) or "").lower()
            if label.startswith("sales in the month"):
                result["sales"] = self.number(row[2])
            elif label.startswith("purchase in the month"):
                result["purchase"] = self.number(row[2])
        return result

    def write_transactions(self, manager, tables):
        for role, service in [("discretionary_transactions", "Discretionary"),
                              ("non_discretionary_transactions", "Non Discretionary Services")]:
            if role not in tables:
                continue
            v = self.transaction_values(tables[role])
            self.append("PMS Transaction Data", [manager, service, v["sales"], v["purchase"], self.report_date], 3)

    def write_returns(self, manager, tables):
        current_category = None
        for row in tables.get("discretionary_returns", []):
            if len(row) < 12:
                continue
            first, approach = self.clean(row[0]), self.clean(row[1])
            if first and first.lower() not in {"strategy", "benchmark"} and not approach:
                current_category = first
                continue
            if not approach or "benchmark" in approach.lower() or approach.lower() == "investment approach":
                continue
            vals = [self.number(x) for x in row[3:12]]
            self.append("Scheme Returns - Discretionary", [manager, approach, "Discretionary",
                current_category, *vals, self.report_date], 3)

        for row in tables.get("discretionary_ptr", []):
            approach = self.clean(row[0]) if row else None
            if (len(row) >= 3 and approach and approach.lower() != "investment approach"
                    and isinstance(self.number(row[1]), (int, float))
                    and isinstance(self.number(row[2]), (int, float))):
                self.append("Ratio Returns - Discretionary", [manager, "Discretionary", approach,
                    self.number(row[1]), self.number(row[2]), self.report_date], 4)

        for row in tables.get("non_discretionary_performance", []):
            if len(row) >= 5 and isinstance(self.number(row[0]), (int, float)):
                vals = [self.number(x) for x in row[1:5]]
                self.append("Ratio Returns - Non Discretiona", [manager, "Non Discretionary Services", *vals], 3)

    def run(self):
        self.read_source()
        for manager, tables in self.data.items():
            name, meta = self.parse_manager(manager, tables)
            self.write_manager(name, meta, tables)
            self.write_aum(name, tables)
            self.write_clients(name, tables)
            self.write_portfolio(name, tables)
            self.write_flows(name, tables)
            self.write_transactions(name, tables)
            self.write_returns(name, tables)
        self.output.save(self.output_file)
        print(f"Saved: {self.output_file}")
        print(f"Managers processed: {len(self.data)}")
        print("Complaints (Table19) are not written: analyst template has no complaints sheet.")


if __name__ == "__main__":
    transformer = SEBITransformer(
        source_file="SEBI_DATA_031220261517.xlsx",
        template_file="Data Scrapping structure.xlsx",
        output_file="SEBI_ANALYST_FORMAT.xlsx",
    )
    transformer.run()
