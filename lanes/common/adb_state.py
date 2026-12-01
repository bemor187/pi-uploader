"""ADB ready-state check with no web framework import.

`adb get-state` prints `device` when the phone is ready. The failure
`no devices/emulators found` contains the word device, so a substring
test treats a missing phone as ready.
"""


def adb_state_is_device(text: str) -> bool:
    """True only for adb's exact ready state."""
    return (text or "").strip() == "device"
