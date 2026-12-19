import ast
import importlib.util
import json
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[2]
FRAPPE_ROOT = Path(__file__).resolve().parents[1]


def test_patch_module_is_importable_without_frappe():
    path = FRAPPE_ROOT / "patches" / "v0_2" / "add_scale_indexes.py"
    spec = importlib.util.spec_from_file_location("add_scale_indexes", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.MEASURED_INDEXES == []
    module.execute()


def test_all_doctype_json_is_valid():
    for path in APP_ROOT.rglob("*.json"):
        json.loads(path.read_text(encoding="utf-8"))


def test_sources_compile():
    for path in FRAPPE_ROOT.rglob("*.py"):
        ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
