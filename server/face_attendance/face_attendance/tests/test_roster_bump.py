import importlib.util
from pathlib import Path

MODULE_PATH = (
    Path(__file__).resolve().parents[1]
    / "face_attendance"
    / "doctype"
    / "biometric_template"
    / "biometric_template.py"
)
spec = importlib.util.spec_from_file_location("biometric_template", MODULE_PATH)
biometric_template = importlib.util.module_from_spec(spec)
spec.loader.exec_module(biometric_template)
plan_roster_bump = biometric_template.plan_roster_bump


def state(**overrides):
    base = {
        "enabled": 1,
        "all_branches": 0,
        "person_id": "P1",
        "allowed_branches": [{"branch": "A"}],
    }
    base.update(overrides)
    return base


def test_branch_added_and_removed():
    assert plan_roster_bump(state(), state(allowed_branches=[{"branch": "A"}, {"branch": "B"}])) == [
        "A",
        "B",
    ]
    assert plan_roster_bump(
        state(allowed_branches=[{"branch": "A"}, {"branch": "B"}]),
        state(allowed_branches=[{"branch": "A"}]),
    ) == ["A", "B"]


def test_disabled_and_reenabled():
    assert plan_roster_bump(state(), state(enabled=0)) == ["A"]
    assert plan_roster_bump(state(enabled=0), state()) == ["A"]
    assert plan_roster_bump(state(enabled=0), state(enabled=0)) == []


def test_all_branches_toggled():
    assert plan_roster_bump(state(), state(all_branches=1)) == ["A", "__global__"]
    assert plan_roster_bump(state(all_branches=1), state(all_branches=1)) == ["__global__"]


def test_person_id_changed():
    assert plan_roster_bump(state(), state(person_id="P2")) == ["A"]


def test_backfill_plan_is_idempotent_and_preserves_visibility():
    import importlib.util
    from pathlib import Path

    patch_path = (
        Path(__file__).resolve().parents[1] / "patches" / "v0_2" / "backfill_roster_versions.py"
    )
    spec = importlib.util.spec_from_file_location("backfill_roster_versions", patch_path)
    patch = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(patch)
    rows = [
        {"name": "T1", "all_branches": 0, "has_branches": 0},
        {"name": "T2", "all_branches": 0, "has_branches": 1},
        {"name": "T3", "all_branches": 1, "has_branches": 0},
    ]
    plan = patch.plan_backfill(rows, ["A", "B"], marker_present=False)
    assert plan["flip"] == ["T1"]
    assert plan["versions"] == ["A", "B", "__global__"]
    assert plan["owner_review"] is False
    rerun = patch.plan_backfill(rows, ["A", "B"], marker_present=True)
    assert rerun["flip"] == []
    assert rerun["already_migrated"] is True
