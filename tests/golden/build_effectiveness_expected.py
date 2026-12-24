"""Пересоздание golden-файла из raw JSON независимым эталоном."""
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

sys.path.insert(0, str(ROOT))

from tests.support.effectiveness_reference import calculate, score

SOURCE = ROOT / "data/raw/dataset_case_effectiveness_2.json"
OUTPUT = ROOT / "tests/golden/effectiveness_expected_v1.json"
OUTPUT = ROOT / "tests/golden/effectiveness_expected_v1.json"

data = json.loads(SOURCE.read_text(encoding="utf-8"))
actual = calculate(data)
source_bytes = SOURCE.read_bytes().replace(b"\r\n", b"\n")
source_sha256 = hashlib.sha256(source_bytes).hexdigest()

payload = {
    "reference_version": "uc3-reference-1.0",
    "source_file": "data/raw/dataset_case_effectiveness_2.json",
    "source_sha256": source_sha256,
    "totals": actual["totals"],
    "groups": {
        key: {**value, "score": score(value)}
        for key, value in actual["groups"].items()
    },
    "actors": actual["actors"],
    "roles": actual["roles"],
    "projects": actual["projects"],
}
OUTPUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print(f"Updated {OUTPUT}")
