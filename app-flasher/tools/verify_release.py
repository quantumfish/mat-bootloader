"""Run the complete offline App Flasher regression suite and retain its receipt."""
import datetime
import hashlib
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from mat_flasher import __version__
from mat_flasher.protocol import DEVICES,allowed_clocks,allowed_bauds

started=datetime.datetime.now(datetime.timezone.utc).isoformat()
suite=unittest.defaultTestLoader.discover(str(ROOT/'tests'))
result=unittest.TextTestRunner(verbosity=2).run(suite)
paths=[ROOT/'build/mat_profile.dll',ROOT/'native/profile_bridge.c',
       ROOT/'native/include/mat_boottool.h',*sorted((ROOT/'native/core').glob('*.c')),
       *sorted((ROOT/'native/core').glob('templates*.h'))]
hashes={str(path.relative_to(ROOT)).replace('\\','/'):hashlib.sha256(path.read_bytes()).hexdigest()
        for path in paths if path.is_file()}
report=dict(status='PASS' if result.wasSuccessful() else 'FAIL',version=__version__,
    started_utc=started,completed_utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),
    hardware_access=False,tests_run=result.testsRun,failures=len(result.failures),
    errors=len(result.errors),skipped=len(result.skipped),
    failed_tests=[str(test) for test,_ in result.failures+result.errors],
    mcu_names=list(DEVICES),
    generated_clock_profile_cases=sum(len(allowed_bauds(hz))*4 for mcu in DEVICES for hz in allowed_clocks(mcu)),
    source_and_dll_sha256=hashes)
(ROOT/'build/release-validation.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
raise SystemExit(0 if result.wasSuccessful() else 1)
