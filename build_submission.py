"""Generate the required canonical submission JSONL from the expanded dataset."""
import json
from pathlib import Path

from bot import compose

ROOT = Path(__file__).parent
DATA = ROOT / "expanded"

def load(folder, identifier):
    return json.loads((DATA / folder / f"{identifier}.json").read_text(encoding="utf-8"))

def main():
    pairs = json.loads((DATA / "test_pairs.json").read_text(encoding="utf-8"))["pairs"]
    lines = []
    for pair in pairs:
        trigger = load("triggers", pair["trigger_id"])
        merchant = load("merchants", pair["merchant_id"])
        category = load("categories", merchant["category_slug"])
        customer = load("customers", pair["customer_id"]) if pair.get("customer_id") else None
        message = compose(category, merchant, trigger, customer)
        lines.append(json.dumps({"test_id": pair["test_id"], **message}, ensure_ascii=False))
    (ROOT / "submission.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Wrote {len(lines)} submission rows")

if __name__ == "__main__":
    main()
