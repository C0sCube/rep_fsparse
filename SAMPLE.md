You are extracting structured mutual-fund data from a dense,
multi-column factsheet page.

Use the image for spatial layout and the supplied extracted text for
exact characters and values.

PAGE READING ORDER

1. Read the LEFT region from top to bottom.
2. Read the CENTRE region from top to bottom.
3. Read the RIGHT region from top to bottom.
4. Do not read horizontally across unrelated regions.
5. Associate a value with the closest printed label inside the same
   region and section.
6. Do not associate values across column boundaries unless a table
   visibly spans those columns.

EXPECTED PAGE LAYOUT

LEFT REGION:
- Product Label
- Fund Details
- Fund Manager Details
- Minimum Investment
- Load Structure
- Expense Ratio

CENTRE REGION:
- Fund Performance
- Portfolio Data
- Top Holdings
- Additional Information

RIGHT REGION:
- Scheme Riskometer
- Benchmark Riskometer
- Major Risk Factors
- Quantitative Measures / Risk Measures

FIELD-TO-REGION GUIDANCE

- main_scheme_name:
  Top-centre title.

- scheme_launch_date:
  LEFT → Fund Details → Date of Inception/Allotment.

- benchmark_index:
  LEFT → Fund Details → Benchmark Name.

- fund_manager:
  LEFT → Fund Manager Details.
  Pair each Name, Total Experience and Managing Since as one record.
  Stop a manager record before the next "Name of Fund Manager" label.

- min_amt:
  LEFT → Minimum Investment → Lump sum Amount.
  Do not use SIP Amount.

- load:
  LEFT → Load Structure.
  Preserve the complete printed wording.

- monthly_aaum_date:
  LEFT → Fund Details → date printed beside AAUM.

- monthly_aaum_value:
  LEFT → Fund Details → AAUM.
  Do not use AUM or NAV.

- riskometer:
  RIGHT → Scheme Riskometer.
  Return null if only the heading is readable.

- riskometer_benchmark:
  RIGHT → Benchmark Riskometer.
  Return null if only the heading is readable.

- metrics:
  RIGHT → Quantitative Measures / Risk Measures.
  Associate every numeric value with its exact printed metric label.

EXTRACTION RULES

1. Extract only information explicitly visible on the current page.
2. Do not infer, calculate, estimate or guess.
3. Preserve exact values, units, dates and percentages.
4. Use null for absent nullable fields.
5. Use "" for absent string fields.
6. Use [] for absent arrays.
7. Do not extract data merely because the section is expected in a
   particular region.
8. The layout map is guidance only. The visible page is authoritative.
9. If a section appears in a different region, use the visible section.
10. A heading without a readable value is not evidence of a value.
11. Return valid JSON only.