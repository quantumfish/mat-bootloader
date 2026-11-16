"""0.7.0 release-EXE qualification on the already installed Nano PB.

Only the two named application fixtures may be written. Boot/fuses/EEPROM are
never written; original memory is compared in RAM, never retained as a dump.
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
from mat_flasher.transport import HardwareLease

ID = 0xF36C
APP = 32256
BOOT_SHA = 'eaf1126dfecc0f8eba495ee2ff27846e4f5659e312df7a7f8702ed15e9d05892'
CODE_SHA = 'a1a5362fda12e4f67785e4ee85992c45cb217f04eeb88df19b745bca956507b8'
EE_SHA = '5446826e1ded6249879d44afb1ec661b904fb2cd71e9d721a7abfffb3e0837da'


def require(value, message):
    if not value:
        raise RuntimeError(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def read_json(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def ihex(data, size):
    result = bytearray(b'\xff' * size)
    base = 0
    eof = False
    for line in data.decode('ascii').splitlines():
        if not line:
            continue
        require(line.startswith(':'), 'Invalid HEX prefix')
        row = bytes.fromhex(line[1:])
        require(len(row) == row[0] + 5 and sum(row) % 256 == 0, 'HEX checksum/length error')
        n, addr, kind = row[0], int.from_bytes(row[1:3], 'big'), row[3]
        if kind == 0:
            require(base + addr + n <= size, 'HEX exceeds memory')
            result[base + addr:base + addr + n] = row[4:4+n]
        elif kind == 1:
            eof = True
        elif kind == 4:
            base = int.from_bytes(row[4:6], 'big') << 16
        else:
            raise RuntimeError('Unexpected HEX record')
    require(eof, 'HEX missing EOF')
    return bytes(result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', required=True)
    parser.add_argument('--output-dir', required=True, type=Path)
    parser.add_argument('--yes-write', action='store_true')
    parser.add_argument('--boottool-exe', type=Path)
    parser.add_argument('--app-flasher-exe', type=Path)
    parser.add_argument('--console-exe', type=Path)
    args = parser.parse_args()
    require(args.yes_write, '--yes-write required for the two planned fixture writes')
    out = args.output_dir.resolve()
    require(out.is_relative_to(HERE) and out != HERE, 'Output must be a new child of this bench directory')
    out.mkdir(exist_ok=False)
    report = dict(status='STARTED', version='0.7.0', port=args.port, mcu='atmega328pb',
                  cpu_hz=16000000, baud=250000, identity='00F36C', stages=[], break_mode_requested='auto', break_mode='native',
                  started_utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),
                  boot_writes=False, fuse_writes=False, eeprom_writes=False,
                  original_memory_dumps_saved=False, automatic_retry=False,
                  boottool_gui_isp_programming_tested=False, arduino_ide_end_to_end_tested=False)

    def save():
        (out/'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')

    def stage(name, **data):
        item = dict(name=name, status='PASS', **data)
        report['stages'].append(item)
        save()
        print(json.dumps(item, ensure_ascii=False), flush=True)

    def run(label, command, *, expected=0, binary=False, timeout=55):
        started = time.monotonic()
        result = subprocess.run([str(x) for x in command], capture_output=True, timeout=timeout)
        (out/(label+'.stderr.log')).write_bytes(result.stderr)
        if not binary:
            (out/(label+'.stdout.log')).write_bytes(result.stdout)
        require(result.returncode == expected,
                f'{label}: expected exit {expected}, got {result.returncode}; see retained logs')
        return result, round(time.monotonic()-started, 3)

    bt = args.boottool_exe or REPO/'boottool/build/windows-wdt-off/MAT_BootTool_x64.exe'
    app = args.app_flasher_exe or REPO/'app-flasher/build/windows/MAT_AppFlasher_x64.exe'
    console = args.console_exe or REPO/'app-flasher/build/windows/MAT_Guard24_avrdude_x64.exe'
    dll = REPO/'app-flasher/build/mat_profile.dll'
    avrdude = REPO/'boottool/deps/avrdude.exe'
    avconf = REPO/'boottool/deps/avrdude.conf'
    profile = REPO/'boottool/examples/nano-atmega328pb-16mhz-pd2-pd5.json'
    fixture_dir = REPO/'hardware/wdt/build'
    fixtures = {mode:fixture_dir/f'atmega328pb-{mode}'/'wdt_fixture.hex' for mode in ('off', 'service')}
    images = {mode:load_image(path, 'atmega328pb') for mode, path in fixtures.items()}
    base = [console, '-pm328pb', '-carduino', '-P'+args.port, '-b250000',
            '-xclock=16000000L', '-xbackup=none']
    expected_hashes = {bt:'bc2f7cbee8a25e7bca12c79b7c76fd4a3d0d817d18fea349cd42e3997c347296',
                       app:'8a31ae0c5fd8934bb777772a26dfd56a55dd6c0912da2bbb95c356f69dc3f1cc',
                       console:'b01b8d9df7f32b2efc1bb6982bb31d53018a7f5cc93e7454609768b2cb851060',
                      dll:'73c67f08fb15934d2acab4d6da2ed3488a32e849163108428e4c2f85b0e780fa'}
    spec = importlib.util.spec_from_file_location('fixture_decoder', REPO/'hardware/wdt/protocol.py')
    decoder = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(decoder)

    def isp(label, fuses=False):
        command = [avrdude, '-C', avconf, '-pm328pb', '-cusbasp', '-Pusb:002:008', '-B8', '-n',
                   '-U', 'signature:r:-:r']
        if fuses:
            for mem in ('lfuse', 'hfuse', 'efuse', 'lock'):
                command.extend(['-U', f'{mem}:r:-:r'])
        result, elapsed = run(label, command, binary=True, timeout=25)
        require(result.stdout == bytes.fromhex('1e9516ffdef4ef' if fuses else '1e9516'), 'ISP signature/fuse mismatch')
        return dict(signature='1E9516', seconds=elapsed, raw_hex=result.stdout.hex())

    def console_flash(label, operations, expected_image, *, dry_run=False, fmt='r'):
        command = base + (['-n'] if dry_run else []) + operations + ['-U', 'flash:r:-:'+fmt]
        result, elapsed = run(label, command, binary=True)
        full = ihex(result.stdout, 32768) if fmt == 'i' else result.stdout
        require(full == expected_image + expected_boot, label+': full Flash compare failed')
        logs = result.stderr.decode('utf-8', 'replace')
        jobs = []
        for value in re.findall(r'job: ([^\r\n]+)', logs):
            job = Path(value.strip())
            require(job.is_dir(), 'Missing console job')
            require(not (job/'before.flash.bin').exists() and not (job/'after.flash.bin').exists(), 'Unexpected backup dump')
            jobs.append(dict(path=str(job), report=read_json(job/'result.json')))
        if any('flash:w:' in str(x) for x in operations) and not dry_run:
            require(jobs and 'programmed and verified' in logs, 'Mandatory write Verify missing')
        stage(label, full_flash_sha256=sha(full), boot_unchanged=True, seconds=elapsed,
              raw_stdout_bytes=len(result.stdout), jobs=jobs, backup_dumps_absent=True)

    def app_verify_with_isp_reset():
        command = [str(app), '--mcu', 'atmega328pb', '--clock', '16000000', 'verify',
                   '--file', str(fixtures['off']), '--id', '00F36C', '--baud', '250000',
                   '--transport', 'serial', '--port', args.port, '--reset-prompt']
        process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        chunks = {'stdout':[], 'stderr':[]}
        notices = queue.Queue()
        def drain(name, pipe):
            seen = bytearray()
            while True:
                value = pipe.read(1)
                if not value:
                    return
                chunks[name].append(value)
                seen.extend(value)
                if seen.endswith(b'Enter: '):
                    notices.put('ready')
        workers = [threading.Thread(target=drain, args=(name, getattr(process, name)), daemon=True)
                   for name in chunks]
        for worker in workers:
            worker.start()
        try:
            require(notices.get(timeout=20) == 'ready', 'Missing held-BREAK reset prompt')
            # Child owns COM and the global lease. Only reset/read ISP here,
            # precisely while its explicit reset prompt holds UART BREAK.
            reset = isp('app-exe-read-only-reset')
            process.stdin.write(b'\n')
            process.stdin.flush()
            code = process.wait(timeout=30)
            for worker in workers:
                worker.join(timeout=2)
            for name, parts in chunks.items():
                (out/('app-exe-verify.'+name+'.log')).write_bytes(b''.join(parts))
            require(code == 0, 'App Flasher EXE verification failed')
            stdout = b''.join(chunks['stdout']).decode('utf-8')
            data = json.loads(stdout[stdout.index('{'):])
            require(data['info']['id'] == '00F36C' and data['flash_bytes'] == 32768, 'Wrong EXE verify target')
            require(data['info']['profile']['watchdog_on_at_application'] is False, 'EXE did not use WDT-off inspector')
            stage('app-flasher-packaged-exe-verify', result=data, reset=reset)
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=5)

    def gui_worker_check(mode, *, final=False):
        connection = Connection(threading.Event(), lambda *args:None, lambda message:None)
        params = dict(baud=250000, mcu='atmega328pb', transport='serial', port=args.port,
                      reset_dtr=True, cpu_hz=16000000)
        try:
            found = connection.execute('find', **params)
            require(len(found) == 1 and found[0]['id'] == '00F36C', 'GUI worker discovery mismatch')
            evidence=connection.io.break_metadata()
            require(evidence['break_mode_requested']=='auto' and evidence['break_mode']=='native'
                    and evidence['break_qualification'], 'Auto BREAK was not proven on Nano USB')
            connection.execute('verify', identity=ID, image_path=fixtures[mode], **params)
            connection.hold()
            connection.io.pause(4.0)
            session = Session(connection.io, ID, 250000, connection.inspect, mcu='atmega328pb')
            info, full = session.probe()
            require(full == images[mode]+expected_boot and info['address'] == 1, 'GUI worker retained session mismatch')
            require(info['profile']['code_bytes'] == 256 and info['profile']['watchdog_on_at_application'] is False,
                    'GUI worker boot profile mismatch')
            require(connection.io.break_metadata()==evidence, 'Auto qualification changed across Verify/hold')
            stage('gui-worker-'+mode+'-find-verify-hold', info=info, held_seconds=4, boot_unchanged=True, break_evidence=evidence)
            def ping(command=b'p'):
                connection.io.check_clean()
                at = time.monotonic()
                connection.io.write(command)
                raw = connection.io.read(20, .5)
                answer = decoder.parse_reply(raw, command)
                connection.io.check_clean()
                return dict(answer, host_monotonic=at)
            require(connection.io.dtr_asserted and connection.io.break_held, 'Unexpected line state before handoff')
            connection.io.set_break(False)
            connection.io.pause(2)
            first = ping()
            connection.io.pause(10 if mode == 'off' else 2.5)
            second = ping()
            for result in (first, second):
                require(result['startup_wdtcsr'] == 0 and result['application_mcusr'] == 0,
                        'WDT/MCUSR was not cleared before application')
                require(result['boot_reset_flags'] & 8, 'r2 does not preserve WDRF')
                require(result['current_wdtcsr'] == (14 if mode == 'service' else 0), 'Unexpected application WDT policy')
                require(result['service_wdt'] is (mode == 'service'), 'Wrong application')
            require(second['request_counter'] == first['request_counter']+1, 'Application restarted')
            host_elapsed = second['host_monotonic']-first['host_monotonic']
            target_elapsed = (second['uptime_ms']-first['uptime_ms'])/1000
            require(.8*host_elapsed < target_elapsed < 1.2*host_elapsed, 'Independent uptime comparison failed')
            if mode == 'off':
                require(second['uptime_ms'] > 10000, 'Insufficient WDT-off uptime')
            stage('application-'+mode+'-observation', observations=[first,second], same_com_handle=True,
                  dtr_unchanged=True, host_seconds=host_elapsed, application_seconds=target_elapsed)
            if final:
                ack = ping(b'b')
                connection.io.pause(.002)
                connection.hold()
                connection.io.pause(.100)
                info, full = Session(connection.io,ID,250000,connection.inspect,mcu='atmega328pb').probe()
                require(full == images['off']+expected_boot, 'Mailbox entry modified Flash')
                stage('production-inspector-mailbox-reentry', acknowledgement=ack, boot_unchanged=True)
                connection.io.set_break(False)
                connection.io.pause(2)
                result=ping()
                require(result['startup_wdtcsr'] == result['current_wdtcsr'] == 0, 'Final WDT-off application not running')
                report.update(final_application_running=True, final_application='off',
                              final_flash_sha256=sha(full), boot_unchanged=True)
        finally:
            connection.release()

    try:
        require(read_json(REPO/'boottool/build/windows-wdt-off/build-receipt.json')['version'] == '0.7.0', 'Wrong BootTool receipt')
        require(read_json(REPO/'app-flasher/build/build-receipt.json')['version'] == '0.7.0', 'Wrong App receipt')
        for path, digest in expected_hashes.items():
            require(sha(path.read_bytes()) == digest, 'Executable/DLL input hash mismatch: '+path.name)
        report['artifact_sha256'] = {path.name:digest for path,digest in expected_hashes.items()}
        for command in ('validate', 'plan'):
            run('boottool-'+command, [bt, command, '--config', profile])
        prefix=out/'known-factory-generated'
        run('boottool-generate', [bt, 'generate-test', '--config', profile, '--id', '00F36C', '--output', prefix])
        factory=ihex(prefix.with_suffix('.flash.hex').read_bytes(),32768)
        expected_boot=factory[APP:]
        require(sha(expected_boot) == BOOT_SHA and sha(expected_boot[:256]) == CODE_SHA, 'Final BootTool boot differs from installed candidate')
        require(sha(ihex(prefix.with_suffix('.eeprom.hex').read_bytes(),1024)) == EE_SHA, 'Generated known EEPROM differs')
        stage('boottool-final-exe-generated-exact-installed-boot', code_bytes=256, boot_bytes=512,
              code_sha256=CODE_SHA, boot_sha256=BOOT_SHA, expected_fuses=['FF','DE','F4','EF'])
        run('app-exe-validate', [app,'--mcu','atmega328pb','--clock','16000000','validate',
                               '--baud','250000','--file',fixtures['off']])
        for operation in 'rwv':
            result,_=run('console-eeprom-'+operation,[console,'-pm328pb','-carduino','-PCOM999',
                         '-b250000','-U',f'eeprom:{operation}:not-present.bin:r'], expected=2)
            require(b'EEPROM' in result.stderr or b'eeprom' in result.stderr,'EEPROM diagnostic missing')
        stage('packaged-exe-offline-and-eeprom-preflight', eeprom_operations_rejected=['read','write','verify'])
        with HardwareLease():
            values=isp('final-isp-fuse-preflight', fuses=True)
        stage('read-only-physical-signature-and-fuses', **values)
        detected,elapsed=run('boottool-find-programmer',[bt,'find-programmer','--mcu','atmega328pb'])
        require(b'USBasp' in detected.stdout or b'usbasp' in detected.stdout, 'BootTool did not find USBasp')
        stage('boottool-exe-find-usbasp-target', stdout=detected.stdout.decode('utf-8','replace'),seconds=elapsed)
        console_flash('console-auto-id-read', [], images['off'])
        console_flash('console-write-service-verify-read', ['-U',f'flash:w:{fixtures["service"]}:i',
                      '-U',f'flash:v:{fixtures["service"]}:i'], images['service'])
        gui_worker_check('service')
        console_flash('console-dry-run-no-write', ['-U',f'flash:w:{fixtures["off"]}:i'], images['service'], dry_run=True)
        result,_=run('console-intentional-verify-mismatch',base+['-U',f'flash:v:{fixtures["off"]}:i'],expected=3)
        stage('console-intentional-verify-mismatch', exit_code=3)
        console_flash('console-write-off-verify-hex-read', ['-U',f'flash:w:{fixtures["off"]}:i',
                      '-U',f'flash:v:{fixtures["off"]}:i'], images['off'],fmt='i')
        app_verify_with_isp_reset()
        gui_worker_check('off',final=True)
        for path,digest in expected_hashes.items():
            require(sha(path.read_bytes()) == digest, 'Artifact changed during test')
        report['status']='PASS'
        return 0
    except BaseException as exc:
        report.update(status='FAIL',error=str(exc),error_type=type(exc).__name__)
        (out/'failure.log').write_text(traceback.format_exc(),encoding='utf-8')
        print(str(exc), file=sys.stderr, flush=True)
        return 1
    finally:
        report['finished_utc']=datetime.datetime.now(datetime.timezone.utc).isoformat()
        save()
        print(out/'report.json',flush=True)


if __name__ == '__main__':
    raise SystemExit(main())
