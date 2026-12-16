"""Patram factsheet stage: AMC JSON5 + generic JSON -> short prompt -> per-image JSON.

pip install openai json5 pillow
python patram_stage.py "output_folder/25_30-Nov-26_FS" "configs/25_0_AMC.json5" "generic.json" --base-url http://localhost:8000/v1 --model Patram1.5-7B

The image directory must already contain preprocessed page_N.jpg files.
"""

import argparse
import base64
import json
import logging
import sys
import os
import re
import time
from datetime import datetime
from pathlib import Path

import json5  # type: ignore
from openai import OpenAI  # type: ignore

LOG = logging.getLogger("patram")
API_URL = "http://172.22.225.147:8010/v1"
API_KEY = "dummy"
MODEL = "patram-ocr"
API_TIMEOUT = 120
MAX_TOKENS = 3000


def setup_logging(folder, log_dir=None):
    destination = Path(log_dir) if log_dir else Path(folder)
    destination.mkdir(parents=True, exist_ok=True)
    logfile = destination / f"patram_{datetime.now():%Y%m%d_%H%M%S}.log"
    LOG.setLevel(logging.INFO)
    LOG.propagate = False
    for handler in LOG.handlers[:]:
        LOG.removeHandler(handler)
        handler.close()
    formatter = logging.Formatter(
        "%(asctime)s | %(levelname)-7s | %(message)s", "%Y-%m-%d %H:%M:%S"
    )
    for handler in (
        logging.StreamHandler(sys.stdout),
        logging.FileHandler(logfile, encoding="utf-8"),
    ):
        handler.setFormatter(formatter)
        LOG.addHandler(handler)
    LOG.info("Log file: %s", logfile)
    return logfile


IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp"}


def read_config(source):
    if isinstance(source, dict):
        return source
    with open(source, encoding="utf-8") as f:
        return json5.load(f)


def amc_config(source):
    data = read_config(source)
    if "clip_data" in data:
        return data
    found = [v for v in data.values() if isinstance(v, dict) and "clip_data" in v]
    if len(found) != 1:
        raise ValueError(
            "AMC config must contain clip_data, directly or in one named entry"
        )
    return found[0]


def build_prompt(amc, generic):
    """Only relevant region labels and schema keys are sent, never regex or bboxes."""
    schema = generic.get("extraction_schema")
    if not isinstance(schema, dict) or not schema:
        raise ValueError("generic.json requires extraction_schema")
    regions = amc.get("clip_data", [])
    if isinstance(regions, dict):
        regions = regions.get("regions", [])
    region_lines = []
    for region in regions:
        headers = region.get("headers", [])
        # Headers are positional cues; keep their configured order.
        label = region.get("name") or region.get("region") or "region"
        region_lines.append(
            f"{label} ({region.get('order', 'top to bottom')}): "
            + " > ".join(map(str, headers))
        )
    fields = [k for k in schema if k != "metrics"]
    metric_names = schema.get("metrics", {}).get("fields", [])
    if isinstance(metric_names, dict):
        metric_names = list(metric_names)
    managers = schema.get("fund_manager", {}).get("fields", {})
    manager_keys = list(managers) if isinstance(managers, dict) else list(managers)
    if not manager_keys:
        manager_keys = ["name", "managing_fund_since", "total_exp"]
    return (
        "Extract mutual-fund factsheet values from this preprocessed page image. "
        "Red outlines identify regions; read the labels inside each region in order.\n"
        "REGIONS:\n" + "\n".join(region_lines) + "\n"
        "JSON KEYS: " + ", ".join(fields) + ", metrics.\n"
        "fund_manager: array of objects with "
        + ", ".join(manager_keys)
        + "; one per manager.\n"
        "benchmark_index: array of index names. load: ONE string containing all exit-load conditions, percentages and periods.\n"
        "metrics: object containing ONLY visible metrics from: "
        + ", ".join(metric_names)
        + ".\n"
        "min_amt is initial lump sum, not SIP. monthly_aaum_value is average AUM, not closing AUM. "
        "Riskometers are indicated risk levels, not every label on the graphic.\n"
        "Use YYYYMMDD for clear dates; otherwise null. Preserve values, signs and units. "
        "Missing scalar=null; missing array=[]; missing metrics={}. "
        "Do not guess, invent, summarize load conditions or include field locations. "
        "Return exactly one compact JSON object, no Markdown or explanations."
    )


def parse_response(text):
    text = text.strip()
    text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.I)
    text = re.sub(r"\s*```$", "", text).strip()
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        start, end = text.find("{"), text.rfind("}")
        if start < 0 or end < start:
            raise ValueError("No JSON object in model response")
        data = json.loads(text[start : end + 1])
    if not isinstance(data, dict):
        raise ValueError("Expected JSON object")
    return data


def normalize_result(data, amc, generic):
    schema = generic["extraction_schema"]
    if isinstance(data.get("value"), dict):
        data = data["value"]
    result = {}
    for key, spec in schema.items():
        value = data.get(key)
        if key == "metrics":
            allowed = spec.get("fields", [])
            if isinstance(allowed, dict):
                allowed = list(allowed)
            if isinstance(value, list):
                value = {
                    x["name"]: x.get("value")
                    for x in value
                    if isinstance(x, dict) and "name" in x
                }
            if not isinstance(value, dict):
                value = {}
            result[key] = {name: value.get(name) for name in allowed}
        elif key == "fund_manager":
            keys = spec.get("fields", {})
            if not isinstance(value, list):
                value = []
            result[key] = [
                {k: item.get(k) for k in keys}
                for item in value
                if isinstance(item, dict)
            ]
        elif spec.get("type") == "array":
            result[key] = value if isinstance(value, list) else []
        elif key == "load" and isinstance(value, list):
            # No silent truncation if the model mistakenly returns multiple terms.
            result[key] = "; ".join(
                str(x.get("comment", x) if isinstance(x, dict) else x) for x in value
            )
        else:
            result[key] = value if isinstance(value, (str, int, float)) else None
    for key, value in amc.get("known_data", {}).items():
        if value is not None:
            result[key] = value
    return result


def extract_image(client, image_path, model, prompt, max_tokens=MAX_TOKENS):
    mime = {
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
        ".webp": "image/webp",
    }[image_path.suffix.lower()]
    encoded = base64.b64encode(image_path.read_bytes()).decode("ascii")
    # This endpoint previously rejected system+user; one user turn is intentional.
    response = client.chat.completions.create(
        model=model,
        messages=[
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:{mime};base64,{encoded}"},
                    },
                ],
            }
        ],
        temperature=0,
        max_tokens=max_tokens,
    )
    text = response.choices[0].message.content
    if not isinstance(text, str) or not text.strip():
        raise ValueError("Empty model response")
    return parse_response(text)


def run_folder(
    image_folder,
    amc_source,
    generic_source,
    *,
    base_url=API_URL,
    model=MODEL,
    output_dir=None,
    max_tokens=MAX_TOKENS,
    timeout=API_TIMEOUT,
    overwrite=False,
):
    folder = Path(image_folder)
    if not folder.is_dir():
        raise FileNotFoundError(folder)
    amc, generic = amc_config(amc_source), read_config(generic_source)
    prompt = build_prompt(amc, generic)
    LOG.info("Prompt prepared | characters=%s | model=%s", len(prompt), model)
    images = sorted(
        (p for p in folder.iterdir() if p.suffix.lower() in IMAGE_EXTS),
        key=lambda p: [
            int(x) if x.isdigit() else x.lower() for x in re.split(r"(\d+)", p.name)
        ],
    )
    if not images:
        raise ValueError(f"No page images in {folder}")
    LOG.info("Image folder: %s | pages found: %s", folder, len(images))
    destination = Path(output_dir) if output_dir else folder
    destination.mkdir(parents=True, exist_ok=True)
    client = OpenAI(
        base_url=base_url,
        api_key=os.getenv("OPENAI_API_KEY", "EMPTY"),
        timeout=timeout,
        max_retries=0,
    )
    outcomes = []
    for index, image in enumerate(images, 1):
        LOG.info("START [%s/%s] %s", index, len(images), image.name)
        output = destination / f"{image.stem}.json"
        if output.exists() and not overwrite:
            LOG.info("SKIP existing %s", output.name)
            outcomes.append((image.name, "skipped"))
            continue
        started = time.perf_counter()
        try:
            raw = extract_image(client, image, model, prompt, max_tokens)
            value = normalize_result(raw, amc, generic)
            record = {
                "metadata": {
                    "document_name": folder.name + ".pdf",
                    "source_image": image.name,
                    "process_date": datetime.now().strftime("%Y%m%d"),
                },
                "records": [{"value": value}],
            }
            tmp = output.with_suffix(".json.tmp")
            tmp.write_text(
                json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            tmp.replace(output)
            LOG.info(
                "OK %s -> %s (%.1fs)",
                image.name,
                output.name,
                time.perf_counter() - started,
            )
            outcomes.append((image.name, "ok"))
        except Exception as exc:
            LOG.exception(
                "FAIL %s after %.1fs: %s",
                image.name,
                time.perf_counter() - started,
                exc,
            )
            outcomes.append((image.name, "failed"))
    LOG.info(
        "COMPLETE | ok=%d | skipped=%d | failed=%d",
        *(
            sum(status == x for _, status in outcomes)
            for x in ("ok", "skipped", "failed")
        ),
    )
    return outcomes


def main():
    ap = argparse.ArgumentParser(
        description="Patram extraction from preprocessed factsheet images"
    )
    ap.add_argument("image_folder")
    ap.add_argument("amc_config", help="AMC JSON5 file")
    ap.add_argument("generic_config", help="generic.json")
    ap.add_argument("--base-url", default=os.getenv("VLM_BASE_URL", API_URL))
    ap.add_argument("--model", default=os.getenv("VLM_MODEL", MODEL))
    ap.add_argument("--output")
    ap.add_argument("--max-tokens", type=int, default=MAX_TOKENS)
    ap.add_argument("--timeout", type=float, default=API_TIMEOUT)
    ap.add_argument("--overwrite", action="store_true")
    ap.add_argument("--show-prompt", action="store_true")
    ap.add_argument("--log-dir", help="Log directory; defaults to image folder")
    args = ap.parse_args()
    setup_logging(args.image_folder, args.log_dir)
    if args.show_prompt:
        print(
            build_prompt(amc_config(args.amc_config), read_config(args.generic_config))
        )
        return
    LOG.info("Starting extraction | endpoint=%s", args.base_url)
    results = run_folder(
        args.image_folder,
        args.amc_config,
        args.generic_config,
        base_url=args.base_url,
        model=args.model,
        output_dir=args.output,
        max_tokens=args.max_tokens,
        timeout=args.timeout,
        overwrite=args.overwrite,
    )
    print(
        "Results:",
        dict(
            (state, sum(s == state for _, s in results))
            for state in ("ok", "skipped", "failed")
        ),
    )


if __name__ == "__main__":
    main()
