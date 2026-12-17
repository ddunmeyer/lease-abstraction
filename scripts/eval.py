"""Run every sample lease through the deployed pipeline and compare to samples/expected/*.json.

Usage:   python scripts/eval.py            (all samples, uploaded in parallel)
         python scripts/eval.py lease_03    (samples whose name contains the text)
Prints PASS/FAIL for status, masking and each field. Exit code 1 if anything fails.
"""
import json
import pathlib
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from difflib import SequenceMatcher

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import _aws  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parents[1]
THRESHOLD = 0.85


def norm(s: str) -> str:
    s = s.lower()
    s = re.sub(r"\billinois\b", "il", s)
    s = re.sub(r"\b(street)\b", "st", s)
    s = re.sub(r"\b(drive)\b", "dr", s)
    s = re.sub(r"\b(incorporated)\b", "inc", s)
    return re.sub(r"[^a-z0-9&]+", " ", s).strip()


def money(s: str) -> float | None:
    m = re.search(r"\$?\s*([\d,]+(?:\.\d{1,2})?)", s or "")
    return float(m.group(1).replace(",", "")) if m else None


def check(spec: dict, f: dict) -> tuple[bool, str]:
    value = f.get("value")
    conf = float(f.get("confidence") or 0)
    if "low_confidence" in spec:
        return conf < THRESHOLD, f"confidence {conf:.2f} (expected < {THRESHOLD})"
    if value is None:
        return False, "missing"
    if "date" in spec:
        return value == spec["date"], f"{value!r} vs {spec['date']!r}"
    if "money" in spec:
        got = money(value)
        return got is not None and abs(got - spec["money"]) < 0.01, f"{got} vs {spec['money']}"
    if "text" in spec:
        a, b = norm(value), norm(spec["text"])
        ratio = SequenceMatcher(None, a, b).ratio()
        return (ratio >= 0.85 or a in b or b in a), f"similarity {ratio:.2f}"
    if "keywords" in spec:
        missing = [k for k in spec["keywords"] if not re.search(k, value, re.I)]
        return not missing, ("ok" if not missing else f"missing pattern(s) {missing}")
    return False, "bad spec"


def run_one(path: pathlib.Path, out: dict) -> tuple[str, dict, dict]:
    spec = json.loads(path.read_text())
    data = (ROOT / "samples" / "leases" / spec["file"]).read_bytes()
    lease_id = _aws.upload(out, data)
    print(f"  {spec['file']}: uploaded as {lease_id}")
    item = _aws.wait_for(out, lease_id, quiet=True)
    return lease_id, spec, item


def main():
    flt = sys.argv[1] if len(sys.argv) > 1 else ""
    specs = sorted(p for p in (ROOT / "samples" / "expected").glob("*.json") if flt in p.stem)
    out = _aws.outputs()
    print(f"Uploading {len(specs)} sample(s) to {out['QuarantineBucket']} ...")
    with ThreadPoolExecutor(max_workers=5) as pool:
        results = list(pool.map(lambda p: run_one(p, out), specs))

    total = failed = 0
    for lease_id, spec, item in results:
        print(f"\n=== {spec['file']}  ({lease_id})")
        status = item.get("status")
        rows = [("status", status in spec["expectedStatus"], f"{status} (expected {' or '.join(spec['expectedStatus'])})")]
        masked = set((item.get("piiMaskedCounts") or {}).keys())
        for t in spec.get("expectedMasked", []):
            rows.append((f"masked {t}", t in masked, f"masked types {sorted(masked) or 'none'}"))
        fields = item.get("fields") or {}
        for name, fspec in spec["fields"].items():
            ok, why = check(fspec, fields.get(name) or {})
            conf = (fields.get(name) or {}).get("confidence")
            page = (fields.get(name) or {}).get("page")
            rows.append((name, ok, f"{why}  [conf {conf}, page {page}]"))
        for name, ok, why in rows:
            total += 1
            failed += not ok
            print(f"  {'PASS' if ok else 'FAIL'}  {name:<26} {why}")
        if status == "APPROVED":
            print(f"        alerts: 90-day {item.get('alert90At')}, 30-day {item.get('alert30At')}, "
                  f"skipped {item.get('alertsSkipped')}")
        if item.get("statusReason"):
            print(f"        reason: {item['statusReason']}")

    print(f"\n{total - failed}/{total} checks passed")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
