# BootTool 0.8.2 — automatic configuration validation

Settings are checked as the user edits them. The form displays either
`Settings valid.` or the first current error below the automatic fuse summary.
Incomplete text while typing does not open a dialog or move keyboard focus.
The `Validate / plan` button has been removed.

`Program + Verify` and `Verify` are enabled only when the settings are valid,
a programmer has identified the selected MCU, and no operation is running.
A discovery result cannot enable programming while an input is invalid.
The same validation runs again before starting an operation.

JSON is parsed and validated before it replaces the current configuration.
Invalid files are rejected with an explanation; accepted files immediately
refresh the form validation and automatic fuse display.

`Cancel` requests cancellation of an active search or operation. An active
AVRDUDE command is allowed to finish; subsequent steps do not start. It does
not restore prior Flash, EEPROM or fuse contents and does not discard form
edits. The button is disabled while idle.

This update changes the BootTool Windows interface only. Bootloader code,
UART mode, MCU support and programming sequence retain the behavior described
in [0.8.1](release-0.8.1.md). App Flasher and Console remain version 0.8.1.

Validation: the Windows suite passed 345 CLI cases, all 27 shipped JSON
examples, native core tests and the actual production form handlers with
in-memory controls. Added form cases cover an empty/out-of-range address,
an incomplete LED pin, a DE/LED conflict, correction of those errors, and
programmer discovery completing while settings are invalid. No board was
programmed for this UI update; no new physical qualification is claimed.
