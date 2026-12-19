import importlib.util
from pathlib import Path

MODULE_PATH = Path(__file__).resolve().parents[1] / "flash_flags.py"
spec = importlib.util.spec_from_file_location("flash_flags", MODULE_PATH)
flash_flags = importlib.util.module_from_spec(spec)
spec.loader.exec_module(flash_flags)


def test_global_off_forces_off():
    for device_mode in ("Off", "Shadow", "On", None, "bad"):
        assert flash_flags.effective_flash_mode(False, device_mode) == "Off"


def test_device_modes_normalised():
    assert flash_flags.effective_flash_mode(True, "Off") == "Off"
    assert flash_flags.effective_flash_mode(True, "Shadow") == "Shadow"
    assert flash_flags.effective_flash_mode(True, "on") == "On"
    assert flash_flags.effective_flash_mode(True, "unknown") == "Off"


def test_sync_payload_only_when_enabled():
    assert flash_flags.sync_flash_payload(0, "On") == {}
    assert flash_flags.sync_flash_payload(1, "Off") == {}
    payload = flash_flags.sync_flash_payload(1, "Shadow", '{"matchThreshold": 0.8}')
    assert payload == {"flash_mode": "Shadow", "flash_config": {"matchThreshold": 0.8}}
    assert flash_flags.sync_flash_payload(1, "On", "not-json") == {
        "flash_mode": "On",
        "flash_config": {},
    }
    assert flash_flags.sync_flash_payload(1, "On", "[1,2]")["flash_config"] == {}
