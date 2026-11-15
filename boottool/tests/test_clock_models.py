"""Bounded instruction timing smoke over seven selected oscillator frequencies.

All reachable model F_CPU globals, including dynamically imported strict bases,
are changed explicitly. This verifies generated instructions with nominal UART,
SPM and watchdog timing, not silicon clock accuracy or oscillator electronics.
"""
import argparse
import ctypes as C
import hashlib
import json
from pathlib import Path
import sys
import time
import types

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
import test_no_de_model as node
from test_firmware_model import Config, Generated, Error, Pin
from test_modern_model import decode
from support_modern.discovery_model import DiscoveryImage
from support_modern.model_bus import crc8
import prepare_templates


def set_timing(hz):
    pending, seen, found = [node], set(), []
    while pending:
        module = pending.pop()
        if id(module) in seen:
            continue
        seen.add(id(module))
        if not Path(getattr(module, '__file__', '')).resolve().is_relative_to(ROOT / 'tests'):
            continue
        if hasattr(module, 'F_CPU'):
            module.F_CPU = hz
            found.append(module.__name__)
        pending.extend(value for value in vars(module).values() if isinstance(value, types.ModuleType))
    # Imported classes can reference globals of modules not imported as values.
    for cls in (node.Serial8, node.Serial16, node.SerialModern):
        for base in cls.__mro__:
            for value in vars(base).values():
                function = value.fget if isinstance(value, property) else value
                if isinstance(function, types.FunctionType) and 'F_CPU' in function.__globals__:
                    function.__globals__['F_CPU'] = hz
                    found.append(function.__module__)
    return sorted(set(found))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--library', type=Path, required=True)
    parser.add_argument('--output', type=Path, default=ROOT/'build/clock-model-verification.json')
    args = parser.parse_args()
    dll = C.CDLL(str(args.library.resolve()))
    dll.mat_config_set_clock.argtypes = [C.POINTER(Config), C.c_uint32, C.POINTER(Error)]
    encoder = prepare_templates.load_encoder()
    templates = json.loads((ROOT/'refs/no-de-provenance.json').read_text())['profiles']
    report = dict(status='INCOMPLETE', hardware_access=False, cases=[],
                  library_sha256=hashlib.sha256(args.library.read_bytes()).hexdigest(),
                  limitation='Nominal bounded instruction model; not oscillator/silicon/electrical qualification.')
    args.output.parent.mkdir(parents=True, exist_ok=True)
    def save():
        args.output.write_text(json.dumps(report, indent=2)+'\n', encoding='utf-8')
    save()
    started = time.monotonic()
    # Each code architecture gets its lowest and highest supported clock;
    # the modern architecture additionally executes all seven offered clocks.
    cases = [('atmega8l',3686400),('atmega8l',8000000),('atmega16',3686400),('atmega16',16000000)]
    cases += [('atmega328p',hz) for hz in (3686400,4000000,7372800,8000000,12000000,16000000,20000000)]
    for mcu,hz in cases:
        config,out,error = Config(),Generated(),Error()
        dll.mat_config_defaults(C.byref(config))
        assert dll.mat_config_set_mcu(C.byref(config),mcu.encode(),C.byref(error)),error.message
        config.supply_mv=5000;config.bod_mv=0;config.led=Pin(b'D',5)
        assert dll.mat_config_set_de_enabled(C.byref(config),0,C.byref(error)),error.message
        assert dll.mat_config_set_clock(C.byref(config),hz,C.byref(error)),error.message
        assert dll.mat_generate_image(C.byref(config),0x123456,C.byref(out),C.byref(error)),error.message
        flash=bytes(out.flash);eeprom=bytes(out.eeprom);boot=out.boot_start;page=out.page_bytes
        symbols=next(row for row in templates if row['mcu']==mcu and row['enabled'])['symbols']
        code={pc:decode(encoder.base,pc,int.from_bytes(flash[pc:pc+2],'little')) for pc in range(boot,boot+out.code_bytes,2)}
        code[0]=('jmp',[],out.boot_enable_address) if out.factory_stub_bytes==4 else decode(encoder.base,0,int.from_bytes(flash[:2],'little'))
        widths={pc:2 for pc in code};widths[0]=out.factory_stub_bytes
        token=bytes.fromhex('563412');token+=bytes([crc8(token)])
        image=DiscoveryImage(args.output.parent,flash[boot:],dict(enumerate(flash)),code,symbols,widths,None,token,
                             tuple(symbols[n] for n in ('select_id0','select_id1','select_id2','select_crc')))
        modern=mcu=='atmega328p';ramend=0x8ff if modern else 0x45f
        cls=node.SerialModern if modern else node.Serial8 if mcu=='atmega8l' else node.Serial16
        if modern:node.geom.configure(32768,boot,page,ramend,1024,0x7000)
        timing=set_timing(hz)
        def fresh(flags=2,lows=()):
            m=cls(image,flags=flags,seed=42,stack_top=0x88e if modern else 0x8e,eeprom=eeprom,
                  eear_initial=0x1a5,lows=lows,led=('D',5),active=1)
            m.ram[ramend-1:ramend+1]=b'\0\0'
            assert m.operation_cycles[3]==int(hz*.0045) and m.operation_cycles[5]==int(hz*.0045)
            return m
        for lower,upper,reply in ((0,0xffffff,b'\x01'),(0,0x123455,b'')):
            discovery=fresh();discovery.run_until(lambda:discovery.pc==symbols['select_start'])
            def boundary(value,mode):
                part=value.to_bytes(3,'little');return part+bytes([crc8(part)^248,mode])
            node.park(discovery,boundary(upper,0)+boundary(lower,1),reply)
            assert not discovery.spm_actions and not discovery.wd_reset
        # A 25 ms POR BREAK must outlast the fixed-instruction qualification at
        # the slowest clock; explicitly execute every qualification instruction.
        m=fresh(flags=1,lows=((0,hz//40),))
        m.run_until(lambda:m.pc==symbols['break_wait_release'])
        qualification=m.cycles
        assert 0<qualification<hz//40 and m.wd_period==hz
        m.run_until(lambda:m.pc==symbols['select_start']);node.select(m)
        assert m.uart_baud==config.rs485_baud and m.uart_bit_cycles==hz//config.rs485_baud
        assert m.led_on and not m.wd_reset
        info=out.info_address
        node.exchange(m,bytes([3,info&255,info>>8,1,32]),bytes([32,eeprom[0],46]))
        for address,length in ((boot-1,1),(boot,256),(out.flash_bytes-1,1)):
            node.exchange(m,bytes([3,address&255,address>>8,length&255,32]),b'\x20'+flash[address:address+length]+b'\x2e')
        last=boot-page;payload=bytes((i*29+17)&255 for i in range(page));protected=bytes(m.flash[boot:])
        node.exchange(m,bytes([2,last&255,last>>8,page])+payload+b'\x20',b'\x20\x2e')
        node.exchange(m,bytes([3,last&255,last>>8,page,32]),b'\x20'+payload+b'\x2e')
        for address in (boot,out.flash_bytes-1,out.flash_bytes,0xff80):
            count=len(m.spm_actions)
            node.exchange(m,bytes([2,address&255,address>>8,page])+bytes(page)+b'\x20',b'\x20\x2e')
            assert len(m.spm_actions)==count and bytes(m.flash[boot:])==protected
        assert not m.initialized_de and not m.de_edges and not m.eeprom_write_attempts
        # Re-enter and execute actual WDR hold loops, then release and SELECT.
        until=m.break_signal(duration=hz//40)
        m.run_until(lambda:m.pc==symbols['break_wait_release'])
        for _ in range(1000):m.step()
        assert not m.wd_reset and m.cycles-m.last_wdr<8
        m.run_until(lambda:m.cycles>=until and m.pc==symbols['select_start']);node.select(m)
        last_wdr=m.last_wdr
        for _ in range(1000):m.step()
        assert m.last_wdr==last_wdr
        m.advance(hz-(m.cycles-m.last_wdr)-1)
        assert not m.wd_reset
        try:m.advance(1)
        except Exception as exc:assert type(exc).__name__=='WatchdogReset'
        else:raise AssertionError('Idle watchdog missed nominal 1 second deadline')
        report['cases'].append(dict(mcu=mcu,cpu_hz=hz,baud=config.rs485_baud,code_bytes=out.code_bytes,
            break_qualification_cycles=qualification,break_qualification_ms=qualification*1000/hz,
            spm_operation_cycles=int(hz*.0045),watchdog_cycles=hz,timing_modules=timing,
            checks=['DISCOVERY included/excluded ranges','POR BREAK25ms','SELECT LED','INFO','READ boundaries','last application WRITE/readback',
                    'four protected WRITE addresses','BREAK re-entry/hold/release','idle watchdog exact deadline']))
        save();print(f'PASS clock instructions {mcu} {hz}/{config.rs485_baud}',flush=True)
    report.update(status='PASS',elapsed_seconds=round(time.monotonic()-started,3));save()


if __name__=='__main__':main()
