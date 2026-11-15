"""Separate console entry point: never starts the App Flasher GUI."""
import sys
from mat_flasher.avrdude_cli import main

if __name__=='__main__':
    if sys.stderr:sys.stderr.reconfigure(encoding='utf-8')
    raise SystemExit(main())
