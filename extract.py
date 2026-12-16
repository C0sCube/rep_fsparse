import argparse
import base64
import json
import os
import re
import time
from datetime import datetime
from pathlib import Path

from PIL import Image
from io import BytesIO
from openai import OpenAI

SYSTEM_PROMPT = """You extract specified mutual fund factsheet fields from ONE PDF page image.
Return exactly one valid JSON object, no Markdown or explanations.
Only use information visible on this page. Do not copy values from examples or other pages.
Use the following schema and key names; omit field_location entirely:
{
  "amc_name": null,
  "benchmark_index": [],
  "fund_manager": [{"managing_fund_since": null, "name": null, "qualification": null, "total_exp": null}],
  "load": [{"type": "exit", "comment": null}],
  "main_scheme_name": null,
  "metrics": [{"name": "beta", "value": null}],
  "min_addl_amt": null,
  "min_addl_amt_multiple": null,
  "min_amt": null,
  "min_amt_multiple": null,
  "monthly_aaum_date": null,
  "monthly_aaum_value": null,
  "mutual_fund_name": null,
  "riskometer": null,
  "riskometer_benchmark": null,
  "scheme_launch_date": null
}
Extract all visible fund managers into fund_manager; 
use [] if none. For load, include each visible entry with type 'entry' or 'exit'; 
preserve full terms in comment; use [] if none.
For metrics, extract only visible values using these names: std_dev, beta, sharpe, information_ratio, port_turnover_ratio, avg_maturity, macaulay, mod_duration, ytm. Use [] if none. Keep numeric values as strings, without percent signs or labels; 
keep negative signs. Do not convert NA into a number; use null for NA.
Extract the benchmark index name, not its performance returns. Extract monthly AAUM (not closing AUM) which is given in crores; 
retain its visible unit such as Cr. Fund manager managing_fund_since means the date the person began managing the scheme, not the fund's inception date.
For minimum investment, use the lump sum amount and its multiple; 
use additional investment only if explicitly shown. Do not confuse SIP installments with additional investment.
Riskometer values are the textual risk level indicated by the pointer (e.g. Very High), for scheme and benchmark separately, not a number.
Normalize clearly readable dates to YYYYMMDD. For values not present or not readable use null, and for absent lists use []. 
Do not infer the AMC legal name from the fund brand unless printed on the page. Do not guess missing fields.
Ignore performance returns, holdings, portfolio allocations, and all field locations. Keep keys even when values are null.
""".strip()

REQUIRED_KEYS = (
    "amc_name", "benchmark_index", "fund_manager", "load", "main_scheme_name",
    "metrics", "min_addl_amt", "min_addl_amt_multiple", "min_amt",
    "min_amt_multiple", "monthly_aaum_date", "monthly_aaum_value",
    "mutual_fund_name", "riskometer", "riskometer_benchmark", "scheme_launch_date"
)
API_URL = "http://172.22.225.147:8010/v1"
API_KEY = "dummy"
MODEL = "patram-ocr"
API_TIMEOUT = 120
TOKENS = 3000

def parse_json_response(text):
    text = text.strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.I).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        start, end = text.find("{"), text.rfind("}")
        if start < 0 or end <= start:
            raise
        return json.loads(text[start:end + 1])


def extract_page(client, model, image_path, max_tokens):
    with Image.open(image_path) as im:
        im = im.convert("RGB")
        buffer = BytesIO()
        im.save(buffer, format="PNG")
    image_b64 = base64.b64encode(buffer.getvalue()).decode("ascii")
    response = client.chat.completions.create(
        model=model,
        messages=[
            {
                "role": "user",
                "content": [
                    {
                        "type": "text",
                        "text": SYSTEM_PROMPT + "\n\nExtract the specified fields from this factsheet page."
                    },
                    {
                        "type": "image_url",
                        "image_url": {
                            "url": "data:image/png;base64," + image_b64
                        }
                    }
                ]
            }
        ],
        temperature=0,
        max_tokens=max_tokens,
    )
    content = response.choices[0].message.content
    if not isinstance(content, str) or not content.strip():
        raise ValueError("Model returned no text")
    result = parse_json_response(content)
    if not isinstance(result, dict):
        raise ValueError("Expected a JSON object")
    # Accept either the flat value or a wrapped records response.
    if "records" in result:
        records = result["records"]
        if len(records) != 1:
            raise ValueError("Expected exactly one factsheet record per page")
        result = records[0].get("value", records[0])
    elif "value" in result and isinstance(result["value"], dict):
        result = result["value"]
    result = {key: result.get(key) for key in REQUIRED_KEYS}
    for key in ("benchmark_index", "fund_manager", "load", "metrics"):
        if result[key] is None:
            result[key] = []
        if not isinstance(result[key], list):
            raise ValueError(f"Expected list for {key}")
    return result


def main():
    parser = argparse.ArgumentParser(description="Extract factsheet JSON from pre-rendered page images")
    parser.add_argument("folder", type=Path, help="Parent directory containing PDF-name subfolders of page images")
    parser.add_argument("--base-url", default=os.getenv("VLM_BASE_URL", API_URL))
    parser.add_argument("--model", default=os.getenv("VLM_MODEL", MODEL))
    parser.add_argument("--max-tokens", type=int, default=TOKENS)
    parser.add_argument("--timeout", type=float, default=120)
    args = parser.parse_args()
    folder = args.folder.expanduser().resolve()
    if not folder.is_dir():
        parser.error(f"Folder not found: {folder}")
    image_extensions = {".png", ".jpg", ".jpeg", ".webp"}
    subfolders = sorted(p for p in folder.iterdir() if p.is_dir())
    if not subfolders:
        parser.error(f"No PDF-name subfolders found: {folder}")
    client = OpenAI(base_url=args.base_url, api_key=os.getenv("OPENAI_API_KEY", "EMPTY"), timeout=args.timeout, max_retries=0)
    for pdf_folder in subfolders:
        images = sorted((p for p in pdf_folder.iterdir() if p.is_file() and p.suffix.lower() in image_extensions), key=lambda p: [int(x) if x.isdigit() else x.lower() for x in re.split(r"(\d+)", p.name)])
        if not images:
            continue
        for page_no, image_path in enumerate(images, 1):
            out = pdf_folder / f"{image_path.stem}.json"
            start = time.perf_counter()
            try:
                value = extract_page(client, args.model, image_path, args.max_tokens)
                data = {
                    "metadata": {
                        "document_name": pdf_folder.name,
                        "file_type": "fs",
                        "process_date": datetime.now().strftime("%Y%m%d"),
                        "source_image": image_path.name,
                        "page_number": page_no,
                    },
                    "records": [{"value": value}],
                }
                out.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
                print(f"OK   {pdf_folder.name}/{image_path.name} -> {out.name} ({time.perf_counter()-start:.1f}s)", flush=True)
            except Exception as exc:
                print(f"FAIL {pdf_folder.name}/{image_path.name}: {exc}", flush=True)


if __name__ == "__main__":
    main()
