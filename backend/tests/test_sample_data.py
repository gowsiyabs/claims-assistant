"""Loading people and policies from sample_data.json."""

import json
from datetime import date
from pathlib import Path

import pytest

from claims_assistant.store import load_sample_data

BACKEND = Path(__file__).parent.parent


def write(tmp_path, data) -> Path:
    path = tmp_path / "sample_data.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def example() -> dict:
    return json.loads((BACKEND / "sample_data.example.json").read_text(encoding="utf-8"))


def test_the_committed_example_loads():
    data = load_sample_data(BACKEND / "sample_data.example.json")
    assert data["policyholders"][0]["date_of_birth"] == date(1990, 1, 1)
    assert data["policies"][0]["policy_number"] == "HOME-0001"


def test_a_missing_file_means_no_policies(tmp_path):
    assert load_sample_data(tmp_path / "nope.json") == {"policyholders": [], "policies": []}


@pytest.mark.parametrize("change,message", [
    (lambda d: d["policies"][0].update(form_code="HO-9"), "form_code"),
    (lambda d: d["policies"][0].update(status="paused"), "status"),
    (lambda d: d["policies"][0].update(endorsements=["XX 00"]), "endorsements"),
    (lambda d: d["policies"][0].update(policyholder_id="PH-999"), "PH-999"),
    (lambda d: d["policies"][0].update(property_address="1 Example St, Anytown"), "ZIP"),
    (lambda d: d["policyholders"][0].update(date_of_birth="01/01/1990"), "ValueError"),
    (lambda d: d["policyholders"][0].pop("last_name"), "last_name"),
])
def test_mistakes_in_the_file_are_reported(tmp_path, change, message):
    data = example()
    change(data)
    with pytest.raises(ValueError, match=message):
        load_sample_data(write(tmp_path, data))


def test_the_private_file_is_ignored_by_git():
    gitignore = (BACKEND.parent / ".gitignore").read_text(encoding="utf-8")
    assert "backend/sample_data.json" in gitignore.splitlines()
