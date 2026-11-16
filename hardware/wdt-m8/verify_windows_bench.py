# Generated from the locally executed harness; only input/path resolution is adapted.
"""Explicit 0.7.0 MAT ATmega8L application qualification; no automatic retries.

Only the named off/service fixture applications may be written. All ISP calls
read signature through an explicitly selected USBasp under a confirmed held-BREAK entry prompt.
Boot/fuses/EEPROM are never written. Readback Flash stays in RAM, not logs.
Run from a source checkout with the native profile DLL and pinned EXEs prepared.
See WINDOWS_BENCH.md. --check-only is offline; hardware needs --yes-write.
"""
import argparse
import datetime
import hashlib
import importlib.util
import json
from pathlib import Path
import queue
import re
import subprocess
import sys
import threading
import time
import traceback

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO / 'app-flasher'))
from mat_flasher.protocol import load_image
from mat_flasher.engine import Session
from mat_flasher.maintenance import Connection
from mat_flasher.transport import validate_port

ID, APP, FLASH, BAUD, CLOCK = 0x010012, 7936, 8192, 115200, 7372800
USBASP = 'usb:002:010'
FACTORY_FILES = HERE/'fixtures'
FACTORY_SHA = '1a3d8b3e031cf0b25f1fbe2fc3948fd536ccf8f1684162e3e69961e7df115baf'
EEPROM_SHA = 'c12ed693a77ddf44a7a4c912f93c6ad2378b57b2c02f722169e7f432795dcfae'
BOOT_SHA = '4b60a8d68a0e97cf074d68ad5bae94a36451e93a54a2ae0f76475e141040aa2e'
CODE_SHA = '07cfd37dece38ac17b5448aba9eb17264c99f86cbe6d51470cee10bf48a67cb2'


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def read_json(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def decode_hex(data, size):
    result, seen, base, eof = bytearray(b'\xff' * size), set(), 0, False
    for line in data.decode('ascii').splitlines():
        if not line:
            continue
        require(not eof and line.startswith(':'), 'HEX framing/record after EOF')
        row = bytes.fromhex(line[1:])
        require(len(row) >= 5 and len(row) == row[0]+5 and sum(row) % 256 == 0, 'HEX checksum/length')
        n, address, kind = row[0], int.from_bytes(row[1:3], 'big'), row[3]
        if kind == 0:
            at = base + address
            require(at+n <= size and not seen.intersection(range(at, at+n)), 'HEX overlap/outside memory')
            result[at:at+n] = row[4:4+n]
            seen.update(range(at, at+n))
        elif kind == 1:
            require(n == address == 0, 'Malformed HEX EOF')
            eof = True
        elif kind == 4:
            require(n == 2 and address == 0, 'Malformed HEX extended address')
            base = int.from_bytes(row[4:6], 'big') << 16
        else:
            raise RuntimeError('Unexpected HEX record type')
    require(eof and len(seen) == size, 'Full readback HEX must cover every Flash byte')
    return bytes(result)


def inputs(args):
    bt = args.boottool_exe or REPO/'boottool/build/windows-wdt-off/MAT_BootTool_x64.exe'
    app = args.app_flasher_exe or REPO/'app-flasher/build/windows/MAT_AppFlasher_x64.exe'
    console = args.console_exe or REPO/'app-flasher/build/windows/MAT_Guard24_avrdude_x64.exe'
    dll = REPO/'app-flasher/build/mat_profile.dll'
    hashes = {bt:'bc2f7cbee8a25e7bca12c79b7c76fd4a3d0d817d18fea349cd42e3997c347296',
              app:'8a31ae0c5fd8934bb777772a26dfd56a55dd6c0912da2bbb95c356f69dc3f1cc',
              console:'b01b8d9df7f32b2efc1bb6982bb31d53018a7f5cc93e7454609768b2cb851060',
              dll:'73c67f08fb15934d2acab4d6da2ed3488a32e849163108428e4c2f85b0e780fa'}
    for path, digest in hashes.items():
        require(sha(path.read_bytes()) == digest, 'Release artifact pin mismatch: '+path.name)
    factory = (args.factory_flash or FACTORY_FILES/'expected-factory-010012.flash.bin').read_bytes()
    eeprom = (args.factory_eeprom or FACTORY_FILES/'expected-factory-010012.eeprom.bin').read_bytes()
    require(len(factory) == FLASH and sha(factory) == FACTORY_SHA, 'Factory expected Flash pin mismatch')
    require(len(eeprom) == 512 and sha(eeprom) == EEPROM_SHA, 'Factory expected EEPROM pin mismatch')
    boot = factory[APP:]
    require(sha(boot) == BOOT_SHA and sha(boot[:254]) == CODE_SHA and boot[254:] == b'\xff\xff', 'Boot pin/padding mismatch')
    fixture_root = REPO/'hardware/wdt-m8'
    manifest = read_json(fixture_root/'evidence/fixture-build.json')
    require(manifest['status'] == 'PASS' and manifest['hardware_access'] is False, 'Fixture build is unverified')
    for name, digest in manifest['sources_sha256'].items():
        require(sha((fixture_root/name).read_bytes()) == digest, 'Fixture source changed: '+name)
    fixtures, images = {}, {}
    for mode in ('off', 'service'):
        fixtures[mode] = fixture_root/f'build/atmega8l-{mode}/wdt_fixture.hex'
        if not fixtures[mode].is_file():
            fixtures[mode] = fixture_root/f'hex/atmega8l-{mode}.hex'
        row = next(v for v in manifest['variants'] if v['mode'] == mode)
        require(row['mcu'] == 'atmega8l' and row['cpu_hz'] == CLOCK and row['baud'] == BAUD, 'Wrong fixture target')
        require(sha(fixtures[mode].read_bytes()) == row['hex_sha256'], 'Fixture HEX changed: '+mode)
        images[mode] = load_image(fixtures[mode], 'atmega8l')
        require(len(images[mode]) == APP, 'Fixture must fill application only')
    require(images['off'] != images['service'], 'Fixture modes unexpectedly identical')
    spec = importlib.util.spec_from_file_location('mat8l_fixture_decoder', fixture_root/'protocol.py')
    decoder = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(decoder)
    return bt, app, console, hashes, factory, eeprom, boot, fixtures, images, decoder


def main():
    global USBASP
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', required=True)
    parser.add_argument('--output-dir', type=Path)
    parser.add_argument('--yes-write', action='store_true')
    parser.add_argument('--boottool-exe', type=Path)
    parser.add_argument('--app-flasher-exe', type=Path)
    parser.add_argument('--console-exe', type=Path)
    parser.add_argument('--factory-flash', type=Path, help='Optional exact known factory image; SHA must match')
    parser.add_argument('--factory-eeprom', type=Path, help='Optional exact known factory EEPROM; SHA must match')
    parser.add_argument('--usbasp-port', default=USBASP, help='Explicit ISP programmer USB address for read-only resets')
    parser.add_argument('--check-only', action='store_true', help='Verify pinned local inputs; no port, ISP or EXE is opened')
    parser.add_argument('--initial', choices=('factory','off'), default='factory')
    args = parser.parse_args()
    require(re.fullmatch(r'usb:\d{3}:\d{3}', args.usbasp_port), 'Use an explicit USBasp bus/device address')
    USBASP = args.usbasp_port
    validate_port(args.port)
    require(args.check_only or args.yes_write, '--yes-write is required for fixture programming')
    bt, app, console, hashes, factory, eeprom, boot, fixtures, images, decoder = inputs(args)
    if args.check_only:
        print(json.dumps(dict(status='PASS_OFFLINE_INPUT_CHECK', hardware_access=False,
                             identity=f'{ID:06X}', programmer=USBASP, factory_sha256=sha(factory),
                             fixtures={k:sha(p.read_bytes()) for k,p in fixtures.items()}), indent=2))
        return 0
    require(args.output_dir is not None, '--output-dir is required')
    out = args.output_dir.resolve()
    require(out.is_relative_to(HERE) and out != HERE, 'Output must be a new child of this bench directory')
    out.mkdir(exist_ok=False)
    report = dict(status='STARTED', version='0.7.0', mcu='atmega8l', port=args.port,
                  cpu_hz=CLOCK, baud=BAUD, identity=f'{ID:06X}', programmer=USBASP,
                  stages=[], initial_application=args.initial, break_mode='slow-zero', break_mode_requested='auto',
                  started_utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),
                  boot_writes=False, fuse_writes=False, eeprom_writes=False, automatic_retry=False,
                  original_memory_dumps_saved=False, flash_stdout_retained=False, reset_dtr_used=False,
                  known_factory_fixture=str(args.factory_flash or FACTORY_FILES/'expected-factory-010012.flash.bin'), expected_factory_fuses=['BF','CE','EF'],
                  expected_eeprom_sha256=sha(eeprom), eeprom_full_read_by_this_test=False,
                  artifact_sha256={p.name:h for p,h in hashes.items()}, gui_visual_tested=False)

    def save():
        (out/'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')

    def stage(name, **data):
        row = dict(name=name, status='PASS', **data)
        report['stages'].append(row)
        save()
        print(json.dumps(row, ensure_ascii=False), flush=True)

    avrdude, avconf = REPO/'boottool/deps/avrdude.exe', REPO/'boottool/deps/avrdude.conf'
    backend = read_json(REPO/'boottool/win/backend.lock.json')
    base = [console, '-pm8l', '-cmatguard24', '-P'+args.port, '-b115200',
            '-xclock=7372800', '-xbackup=none', '-xreset=prompt', '-xid=010012', '-xbreak=auto']
    fixture_hashes = {path:sha(path.read_bytes()) for path in fixtures.values()}

    def unchanged_inputs():
        for path, digest in {**hashes, **fixture_hashes}.items():
            require(sha(path.read_bytes()) == digest, 'Pinned input changed: '+str(path))

    def isp_reset(label, held_break_context):
        require(bool(held_break_context), 'ISP reset requires held-BREAK context')
        command = [avrdude, '-C', avconf, '-pm8', '-cusbasp', '-P'+USBASP, '-B8', '-n', '-U', 'signature:r:-:r']
        start = time.monotonic()
        result = subprocess.run(list(map(str, command)), capture_output=True, timeout=25)
        (out/(label+'.stderr.log')).write_bytes(result.stderr)
        require(result.returncode == 0 and result.stdout == b'\x1e\x93\x07', 'Read-only ISP reset/signature failed: '+label)
        return dict(signature='1E9307', port=USBASP, read_only=True, break_context=held_break_context,
                    seconds=round(time.monotonic()-start, 3))

    def prompted(label, command, *, kind='console', expected=0, flash_stdout=False):
        """Drain both pipes; reset only after the child's explicit BREAK prompt."""
        unchanged_inputs()
        start = time.monotonic()
        process = subprocess.Popen(list(map(str, command)), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        chunks, notices = {'stdout':bytearray(), 'stderr':bytearray()}, queue.Queue()
        marker = b'press Enter.' if kind == 'console' else b'Enter: '
        def drain(name):
            pipe = getattr(process, name)
            while True:
                value = pipe.read(1)
                if not value:
                    return
                chunks[name].extend(value)
                if len(chunks[name]) > 1024*1024:
                    notices.put(('error', 'Excess child output'))
                    return
                if (kind != 'console' or name == 'stderr') and chunks[name].endswith(marker):
                    notices.put(('ready', name))
        workers = [threading.Thread(target=drain, args=(name,), daemon=True) for name in chunks]
        for worker in workers:
            worker.start()
        reset = None
        try:
            notice = notices.get(timeout=20)
            require(notice[0] == 'ready', 'Missing held-BREAK prompt: '+label)
            reset = isp_reset(label+'-isp-reset', 'child '+kind+' prompt on '+notice[1])
            process.stdin.write(b'\n')
            process.stdin.flush()
            process.stdin.close()
            code = process.wait(timeout=60)
            for worker in workers:
                worker.join(timeout=3)
            require(not any(w.is_alive() for w in workers), 'Child output drain did not finish')
            require(notices.empty(), 'Unexpected additional reset prompt/output overflow')
            require(code == expected, f'{label}: expected exit {expected}, got {code}')
            return bytes(chunks['stdout']), bytes(chunks['stderr']), reset, round(time.monotonic()-start, 3)
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=5)
            for worker in workers:
                worker.join(timeout=2)
            (out/(label+'.stderr.log')).write_bytes(chunks['stderr'])
            if not flash_stdout:
                (out/(label+'.stdout.log')).write_bytes(chunks['stdout'])

    def jobs_from(stderr):
        jobs = []
        for value in re.findall(r'job: ([^\r\n]+)', stderr.decode('utf-8', 'replace')):
            job = Path(value.strip())
            require(job.is_dir(), 'Missing programming job')
            require(not (job/'before.flash.bin').exists() and not (job/'after.flash.bin').exists(), 'Unexpected original/readback dump')
            data = read_json(job/'result.json')
            require(data['status'] == 'programmed_and_verified' and data['backup_retained'] is False, 'Job did not verify without backup')
            require(data['id'] == f'{ID:06X}' and data['mcu'] == 'atmega8l' and data['boot_unchanged'], 'Job target/boot mismatch')
            jobs.append(dict(path=str(job), result=data))
        return jobs

    def console_flash(label, operations, expected_full, *, dry_run=False, fmt='r'):
        raw, stderr, reset, elapsed = prompted(label, base+(['-n'] if dry_run else [])+operations+['-U','flash:r:-:'+fmt], flash_stdout=True)
        full = decode_hex(raw, FLASH) if fmt == 'i' else raw
        require(full == expected_full and full[APP:] == boot, label+': exact Flash/boot compare failed')
        jobs = jobs_from(stderr)
        if any(str(op).startswith('flash:w:') for op in operations) and not dry_run:
            require(jobs and b'programmed and verified' in stderr, 'Mandatory Program+Verify missing')
        if dry_run:
            require(not jobs and b'WRITE skipped' in stderr, '-n did not explicitly skip WRITE')
        stage(label, flash_sha256=sha(full), boot_sha256=sha(full[APP:]), boot_unchanged=True,
              stdout_bytes=len(raw), stdout_saved=False, seconds=elapsed, reset=reset, jobs=jobs)

    def gui_worker_check(mode, label, *, final=False):
        unchanged_inputs()
        connection = Connection(threading.Event(), lambda *a:None, lambda message:None)
        resets = []
        def entry():
            resets.append(isp_reset(label+'-isp-reset', 'Connection.open entry callback after set_break(True)'))
        params = dict(baud=BAUD, mcu='atmega8l', transport='serial', port=args.port,
                      reset_dtr=False, cpu_hz=CLOCK, entry=entry, break_mode='auto')
        try:
            found = connection.execute('find', **params)
            require(len(found) == 1 and found[0]['id'] == f'{ID:06X}', 'GUI worker discovery mismatch')
            evidence=connection.io.break_metadata()
            require(evidence['break_mode_requested']=='auto' and evidence['break_mode']=='slow-zero'
                    and evidence['break_qualification'], 'Auto BREAK was not proven on FT232')
            connection.execute('verify', identity=ID, image_path=fixtures[mode], **params)
            require(len(resets) == 1, 'GUI verify reopened/reset the connection')
            connection.hold()
            connection.io.pause(4)
            info, full = Session(connection.io, ID, BAUD, connection.inspect, mcu='atmega8l').probe()
            require(full == images[mode]+boot and info['address'] == eeprom[0], 'Held GUI session changed Flash/address')
            require(info['profile']['code_bytes'] == 254 and info['profile']['watchdog_on_at_application'] is False, 'Wrong WDT-off boot profile')
            require(connection.io.break_metadata()==evidence, 'Auto qualification changed across Verify/hold')
            stage(label+'-find-verify-hold', info=info, held_seconds=4, reset=resets[0], boot_unchanged=True, break_evidence=evidence)
            io, handle = connection.io, connection.io.handle
            def ping(command=b'p'):
                require(io.handle == handle and io.dtr_asserted is False, 'COM handle or DTR changed')
                io.check_clean()
                at = time.monotonic()
                io.write(command)
                answer = decoder.parse_reply(io.read(20, .5), command)
                io.check_clean()
                return dict(answer, host_monotonic=at)
            require(io.break_held is True and io.dtr_asserted is False, 'Unexpected line state before handoff')
            io.set_break(False)
            io.pause(2)
            first = ping()
            io.pause(10.5 if mode == 'off' else 2.5)
            second = ping()
            for observation in (first, second):
                require(observation['startup_wdtcr'] == 4 and not observation['startup_wde'], 'WDT was not disabled before app entry')
                require(not observation['application_mcucsr'] & 8 and observation['boot_reset_flags'] & 8, 'WDRF/r2 handoff mismatch')
                require(observation['current_wdtcr'] == (14 if mode == 'service' else 4), 'Wrong current WDTCR')
                require(observation['service_wdt'] is (mode == 'service'), 'Wrong application fixture')
            require(second['request_counter'] == first['request_counter']+1, 'Application restarted')
            host_elapsed = second['host_monotonic']-first['host_monotonic']
            target_elapsed = ((second['uptime_ms']-first['uptime_ms']) & 0xffffffff)/1000
            require(.8*host_elapsed < target_elapsed < 1.2*host_elapsed, 'Host/app monotonic uptime mismatch')
            require(second['uptime_ms'] > (10000 if mode == 'off' else 2000), 'Insufficient observation duration')
            stage(label+'-application-observation', observations=[first,second], host_seconds=host_elapsed,
                  application_seconds=target_elapsed, same_com_handle=True, dtr_unchanged=True)
            if mode == 'off':
                ack = ping(b'b')
                io.pause(.002)
                connection.hold()
                io.pause(.100)
                info, full = Session(io, ID, BAUD, connection.inspect, mcu='atmega8l').probe()
                require(full == images['off']+boot and info['id'] == f'{ID:06X}', 'Mailbox reentry changed target/Flash')
                stage(label+'-mailbox-reentry', acknowledgement=ack, info=info, boot_unchanged=True)
                io.set_break(False)
                io.pause(2)
                running = ping()
                require(running['startup_wdtcr'] == running['current_wdtcr'] == 4, 'WDT-off did not resume after mailbox')
                if final:
                    report.update(final_application_running=True, final_application='off',
                                  final_flash_sha256=sha(full), final_application_sha256=sha(full[:APP]),
                                  final_boot_sha256=sha(full[APP:]), boot_unchanged=True,
                                  final_observer=running)
        finally:
            connection.release()

    try:
        save()
        require(sha(avrdude.read_bytes()) == backend['exe_sha256'] and sha(avconf.read_bytes()) == backend['conf_sha256'], 'ISP backend pins changed')
        stage('pinned-release-inputs', factory_flash_sha256=sha(factory), boot_sha256=sha(boot), code_sha256=CODE_SHA,
              fixtures={mode:sha(path.read_bytes()) for mode,path in fixtures.items()})
        console_flash('console-initial-'+args.initial+'-raw-read', [], factory if args.initial=='factory' else images['off']+boot)
        write = lambda mode:['-U',f'flash:w:{fixtures[mode]}:i','-U',f'flash:v:{fixtures[mode]}:i']
        console_flash('console-write-off-verify-read', write('off'), images['off']+boot)
        gui_worker_check('off', 'gui-first-off')
        console_flash('console-write-service-verify-read', write('service'), images['service']+boot)
        gui_worker_check('service', 'gui-service')
        console_flash('console-dry-run-off-no-write', ['-U',f'flash:w:{fixtures["off"]}:i'], images['service']+boot, dry_run=True)
        stdout, stderr, reset, elapsed = prompted('console-intentional-mismatch', base+['-U',f'flash:v:{fixtures["off"]}:i'], expected=3)
        require(not stdout and b'verify mismatch' in stderr.lower(), 'Expected explicit verify mismatch')
        stage('console-intentional-mismatch', exit_code=3, reset=reset, seconds=elapsed)
        console_flash('console-restore-off-verify-ihex-read', write('off'), images['off']+boot, fmt='i')
        command = [app,'--mcu','atmega8l','--clock',str(CLOCK),'verify','--file',fixtures['off'],
                   '--id',f'{ID:06X}','--baud',str(BAUD),'--transport','serial','--port',args.port,'--reset-prompt',
                   '--break-mode','auto']
        stdout, stderr, reset, elapsed = prompted('app-exe-verify-off', command, kind='app')
        text = stdout.decode('utf-8')
        result = json.loads(text[text.index('{'):])
        require(result['info']['id'] == f'{ID:06X}' and result['flash_bytes'] == FLASH, 'Wrong App EXE target')
        require(result['info']['profile']['watchdog_on_at_application'] is False, 'App EXE did not inspect WDT-off')
        stage('app-flasher-packaged-exe-verify', result=result, reset=reset, seconds=elapsed)
        gui_worker_check('off', 'gui-final-off', final=True)
        for path, digest in hashes.items():
            require(sha(path.read_bytes()) == digest, 'Release artifact changed during test')
        report['status'] = 'PASS'
        return 0
    except BaseException as error:
        report.update(status='FAIL', error=str(error), error_type=type(error).__name__)
        (out/'failure.log').write_text(traceback.format_exc(), encoding='utf-8')
        print(str(error), file=sys.stderr, flush=True)
        return 1
    finally:
        report['finished_utc'] = datetime.datetime.now(datetime.timezone.utc).isoformat()
        save()
        print(out/'report.json', flush=True)


if __name__ == '__main__':
    raise SystemExit(main())
