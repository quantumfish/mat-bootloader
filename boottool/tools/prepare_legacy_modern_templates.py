#!/usr/bin/env python3
"""Pin immutable r3/r4 sources and sparse328 templates for exact legacy readback.

New factory defaults use r5. These archived inputs retain the previously
published bytes and permit explicit legacy regeneration/verification only.
"""
import argparse
import hashlib
import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def output():
    on = json.loads((ROOT / 'refs/modern-r3-provenance.json').read_text())
    off = json.loads((ROOT / 'refs/no-de-r4-provenance.json').read_text())
    on_sha = hashlib.sha256((ROOT / 'firmware/guard24_hold_modern_r3.S').read_bytes()).hexdigest()
    off_sha = hashlib.sha256((ROOT / 'firmware/guard24_no_de_modern_r4.S').read_bytes()).hexdigest()
    assert on_sha == on['source_sha256']
    assert off_sha == off['sources']['modern']['derived_sha256']
    assert on_sha == off['sources']['modern']['original_sha256']
    lines = ['/* Immutable r3/r4 compatibility templates; see prepare_legacy_modern_templates.py. */',
             '#ifndef MAT_TEMPLATES_MODERN_LEGACY_H', '#define MAT_TEMPLATES_MODERN_LEGACY_H',
             '#include "templates.h"',
             '#define MAT_BOOT_VERSION_MODERN_LEGACY "' + on['version'] + '"',
             '#define MAT_SOURCE_SHA256_MODERN_LEGACY "' + on_sha + '"',
             '#define MAT_BOOT_VERSION_NO_DE_MODERN_LEGACY "mat-guard24-discovery01-id24-256-r4-modern-node"',
             '#define MAT_SOURCE_SHA256_NO_DE_MODERN_LEGACY "' + off_sha + '"']
    for de, records in ((True, on['profiles']), (False, off['profiles'])):
        for r in records:
            if r['mcu'] != 'atmega328p':
                continue
            data = bytes.fromhex(r['hex'])
            assert len(data) == 512 and hashlib.sha256(data).hexdigest() == r['sha256']
            name = 'legacy_' + ('' if de else 'no_de_') + r['name']
            s, boot = r['symbols'], r['boot_start']
            ids = [s[n] - boot for n in ('select_id0', 'select_id1', 'select_id2', 'select_crc')]
            deps = [2, s['putch'] - boot + 2, s['tx_wait'] - boot + 6] if de else [65535] * 3
            led = [s[n] - boot for n in ('led_selected_off', 'led_selected_on', 'led_ddr_enable')] if r['enabled'] else [65535] * 3
            lines += [f'static const uint8_t mat_template_{name}_bytes[512] = {{']
            lines += ['    ' + ','.join(f'0x{x:02x}' for x in data[i:i + 16]) + ',' for i in range(0, 512, 16)] + ['};']
            lines += [f'static const mat_firmware_template mat_template_{name} = {{',
                      f'    mat_template_{name}_bytes, "{r["sha256"]}",',
                      f'    {r["code_bytes"]}u,0x{s["boot_enable"]:04x}u,0x{s["uart_baud_value"] - boot:04x}u,',
                      '    ' + ', '.join('{' + ','.join(f'0x{x:04x}u' for x in row) + '}' for row in (ids, deps, led)), '};']
    return ('\n'.join(lines + ['#endif', ''])).encode()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--write-generated', action='store_true')
    parser.add_argument('--avr-bin', type=Path, help='Also reassemble all four immutable sparse328 variants')
    args = parser.parse_args()
    path = ROOT / 'src/templates_modern_legacy.h'
    data = output()
    if args.write_generated:
        path.write_bytes(data)
    else:
        assert path.read_bytes() == data
    print('PASS immutable modern r3/r4 source pins and four sparse328 templates')
    if args.avr_bin:
        root=ROOT/'build/gnu-legacy-modern'
        root.mkdir(parents=True,exist_ok=True)
        report=dict(status='INCOMPLETE',hardware_access=False,images=[])
        receipt=root/'verification.json'
        receipt.write_text(json.dumps(report,indent=2)+'\n')
        for enabled_de,manifest,source in (
            (True,'modern-r3-provenance.json','guard24_hold_modern_r3.S'),
            (False,'no-de-r4-provenance.json','guard24_no_de_modern_r4.S')):
            rows=json.loads((ROOT/'refs'/manifest).read_text())['profiles']
            for record in rows:
                if record['mcu']!='atmega328p':
                    continue
                folder=root/(('de-' if enabled_de else 'no-de-')+('led' if record['enabled'] else 'none'))
                folder.mkdir(parents=True,exist_ok=True)
                command=[args.avr_bin/'avr-gcc.exe','-mmcu=atmega328p','-Os','-nostartfiles','-nostdlib',
                         '-mrelax','-Wl,--relax','-Wl,--section-start=.text=0x7e00',
                         '-Wl,--section-start=.upper=0x7fa6','-Wl,--section-start=.wrap=0x8000',
                         f'-DMAT_LED_ENABLED={int(record["enabled"])}',ROOT/'firmware'/source,'-o',folder/'program.elf']
                subprocess.run([str(v) for v in command],check=True,capture_output=True)
                command=[args.avr_bin/'avr-objcopy.exe','-j','.text','-j','.upper','--gap-fill','0xff',
                         '--pad-to','0x8000','-O','binary',folder/'program.elf',folder/'program.bin']
                subprocess.run([str(v) for v in command],check=True,capture_output=True)
                binary=(folder/'program.bin').read_bytes()
                assert binary==bytes.fromhex(record['hex'])
                report['images'].append(dict(de_enabled=enabled_de,led_enabled=record['enabled'],
                    code_bytes=record['code_bytes'],reserved_bytes=len(binary),sha256=hashlib.sha256(binary).hexdigest()))
        report['status']='PASS_GNU_LEGACY_MODERN'
        receipt.write_text(json.dumps(report,indent=2)+'\n')
        print('PASS GNU archived modern sources: four sparse328 images reproduced byte-for-byte')


if __name__ == '__main__':
    main()
