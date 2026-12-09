import sys
import json
import base64
import fitz
from pathlib import Path
from openai import OpenAI  # type: ignore

API_URL = "http://172.22.225.147:8010/v1"
API_KEY = "dummy"
MODEL = "patram-ocr"
PROMPT = """
You are extracting tables from financial reports.

Process ALL pages in order.

Instructions:

- Extract every table visible on every page.
- Preserve row and column structure.
- Preserve values exactly.
- Preserve page order.
- Preserve table titles.
- Ignore page numbers.
- Ignore decorative elements.
- Do not summarize.
- Do not calculate totals.
- Do not explain.

Return JSON only.

Schema:

{
  "tables":[
    {
      "page":1,
      "title":"",
      "rows":[
        ["col1","col2","col3"]
      ]
    }
  ]
}
"""


pdf_path = Path(sys.argv[1])

doc = fitz.open(pdf_path)

content = [
    {
        "type": "text",
        "text": PROMPT,
    }
]

for page_no in range(len(doc)):

    page = doc[page_no]

    pix = page.get_pixmap(
        matrix=fitz.Matrix(2, 2),
        alpha=False,
    )

    img_bytes = pix.tobytes("png")

    b64 = base64.b64encode(img_bytes).decode()

    content.append(
        {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}}
    )

client = OpenAI(
    base_url=API_URL,
    api_key=API_KEY,
)

response = client.chat.completions.create(
    model=MODEL,
    messages=[
        {
            "role": "user",
            "content": content,
        }
    ],
    temperature=0,
    max_tokens=12000,
)

result = response.choices[0].message.content

out_file = pdf_path.with_suffix(".json")

out_file.write_text(
    result,
    encoding="utf-8",
)

print(f"Saved: {out_file}")
