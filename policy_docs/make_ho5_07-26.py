"""Build CA-HO5 edition 07-26 from your own edition 01-26 file.

Usage: python make_ho5_07-26.py policy_docs/CA-HO5_comprehensive_form.md policy_docs/CA-HO5_comprehensive_form_07-26.md
Each change must match exactly once, or the script stops, so the new edition differs only where the CHANGELOG says.
"""
import sys

CHANGES = [
    ("edition: 01-26\ninsurer", "edition: 07-26\neffective_date: 2026-07-01\ninsurer"),
    ("up to 20% of the Coverage A limit", "up to 30% of the Coverage A limit"),
    ("over a period of 30 days or more, whether", "over a period of 14 days or more, whether"),
    ("up to a total of $5,000 per policy period", "up to a total of $10,000 per policy period"),
    ("8. War, nuclear hazard, or radioactive contamination.\n",
     "8. War, nuclear hazard, or radioactive contamination.\n"
     "9. Water that leaks, overflows or is discharged from a swimming pool, hot tub or spa, "
     "or from its pipes, pumps, filters or liner, including the cost to drain, repair or refill it.\n"),
]

src, out = sys.argv[1], sys.argv[2]
text = open(src, encoding="utf-8").read()
for old, new in CHANGES:
    n = text.count(old)
    if n != 1:
        sys.exit(f"Expected one match, found {n}: {old!r}")
    text = text.replace(old, new)
open(out, "w", encoding="utf-8").write(text)
print(f"Wrote {out}")
