"""The Wi-Fi texts say what the agent does."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _read(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


def test_frequency_is_named_the_primary_channel_not_the_centre() -> None:
    api = _read("native_agent/API.md")
    field = api[api.index("### `GET /api/v1/wifi`"):api.index("### `POST /api/v1/wifi`")]
    assert "primary (control) channel" in field
    assert "centre frequency" not in field
    assert "primary channel" in _read("custom_components/bticino_c300x/sensor_wifi.py")
    assert "centre" not in _read("custom_components/bticino_c300x/sensor_wifi.py")


def test_stock_setting_is_described_as_one_write_then_nothing() -> None:
    api = _read("native_agent/API.md")
    assert "With\n`true` it turns power save on once and then leaves the kernel alone" in api
    dev = _read("docs/dev/native-agent.md")
    bullet = dev[dev.index("- `wifi.powerSave`"):dev.index("## Callbacks")]
    assert "on once" in bullet and "leaves the kernel's Wi-Fi power save\n  alone" not in bullet
    header = _read("native_agent/src/c300x_agent.h")
    comment = header[:header.index("int wifi_power_save;")].rsplit("/*", 1)[1]
    assert "on once" in comment and "alone" not in comment
