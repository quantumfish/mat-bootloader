# Verification reports

For 0.8.1, `normal-baud-gnu-verification.json` adds 70 GNU/native comparisons
for rounded normal-UART divisors. Firmware preprocessing/source fingerprints
changed; the previously supported clock/baud images retain their machine code.
The reports listed below retain the original 0.8.0 qualification and source hashes.

The current 0.8.0 power-entry firmware is covered by:

- `wdt-off-model-verification.json`: GNU byte comparison and strict execution models.
- `wdt-off-factory-verification.json`: factory trampoline / reset / mailbox paths.
- `slow-zero-break-verification.json`: 600-baud initial entry and hold cases.
- `power-no-led-verification.json`: initial entry with LED disabled.

These reports identify their exact firmware inputs. The private-zero register
assertion adaptation is explicit in `tests/power_abi.py`; it does not modify
instruction semantics, register values or program execution.

Other verification reports in this directory retain historical results for
earlier firmware. In particular, `break-oracle-verification.json` and
`native-pulse-hold-verification.json` were not rerun for 0.8.0 and are not
qualification evidence for the new initial window. Hardware results for this
release are in [hardware/power-entry](../../hardware/power-entry).
