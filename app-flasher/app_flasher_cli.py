"""Console-only entry point: no arguments print help, never open the GUI."""
import sys
from main import main

if __name__=='__main__':
    if sys.stdout:sys.stdout.reconfigure(encoding='utf-8')
    if sys.stderr:sys.stderr.reconfigure(encoding='utf-8')
    if len(sys.argv)==1:sys.argv.append('--help')
    raise SystemExit(main())
