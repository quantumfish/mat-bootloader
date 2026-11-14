#!/usr/bin/env python3
"""Execute generated ATmega16 AVR words in the bounded device-specific model.

No target access. The model checks instruction/Flash/UART semantics, not silicon
errata, oscillator tolerances, interrupted power or analog RS-485 contention.
"""
import argparse
import ctypes as C
import hashlib
import json
from pathlib import Path
import sys
import time
from test_firmware_model import Config, Generated, Error, Pin
from m16_model import ConfiguredMCU, BOOT, F_CPU, RAMEND, WatchdogReset, PINS
from support_m16.discovery_model import DiscoveryImage, DiscoveryBus
from support_m16.model_bus import crc8

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'tools'))
import prepare_m16_templates


class Device(ConfiguredMCU):
    def __init__(self,*args,eewe_clear_cycle=None,**kwargs):
        self.eewe_clear_cycle=eewe_clear_cycle
        super().__init__(*args,**kwargs)
    def advance(self,cycles):
        super().advance(cycles)
        if self.eewe_clear_cycle is not None and self.cycles>=self.eewe_clear_cycle:
            self.eewe_busy=False


class Generator:
    def __init__(self,path):
        self.dll=C.CDLL(str(path.resolve()))
        self.dll.mat_config_defaults.argtypes=[C.POINTER(Config)]
        self.dll.mat_config_set_mcu.argtypes=[C.POINTER(Config),C.c_char_p,C.POINTER(Error)]
        self.dll.mat_generate_image.argtypes=[C.POINTER(Config),C.c_uint32,C.POINTER(Generated),C.POINTER(Error)]
        self.encoder=prepare_m16_templates.encoder()
        self.count=0
    def make(self,rate=115200,de=('D',2),led=('D',5),active=1,identity=0x123456):
        c,g,e=Config(),Generated(),Error()
        self.dll.mat_config_defaults(C.byref(c))
        assert self.dll.mat_config_set_mcu(C.byref(c),b'atmega16',C.byref(e)),e.message
        c.rs485_baud=rate;c.de=Pin(de[0].encode(),de[1]);c.led_enabled=led is not None
        if led:c.led=Pin(led[0].encode(),led[1])
        c.led_active_level=active;c.bus_address=37
        assert self.dll.mat_generate_image(C.byref(c),identity,C.byref(g),C.byref(e)),e.message
        assert g.flash_bytes==16384 and g.page_bytes==128 and g.boot_start==0x3f00 and g.info_address==0x8000
        assert g.factory_stub_bytes==4 and bytes(g.flash[:2])==b'\x0c\x94'
        assert bytes(g.flash_sha256).decode()==hashlib.sha256(bytes(g.flash)).hexdigest()
        assert bytes(g.flash[0x3ffa:])==b'\xff'*6
        _,symbols,_,size=self.encoder.assemble(path=prepare_m16_templates.SOURCE,led_enabled=led is not None)
        code={pc:self.encoder.base.decode(pc,int.from_bytes(bytes(g.flash[pc:pc+2]),'little'))
              for pc in range(BOOT,BOOT+g.code_bytes,2)}
        code[0]=('jmp',[],g.boot_enable_address)
        widths={pc:2 for pc in code};widths[0]=4
        for pc,(op,args,target) in code.items():
            if op in ('rjmp','rcall','jmp') or op.startswith('br'):
                assert target is not None and target&0x3fff in code,(pc,op,target)
        token=identity.to_bytes(3,'little');token+=bytes([crc8(token)])
        image=DiscoveryImage(ROOT/'build/gnu-m16',bytes(g.flash[BOOT:]),dict(enumerate(g.flash)),
                             code,symbols,widths,None,token,tuple(symbols[n] for n in ('select_id0','select_id1','select_id2','select_crc')))
        self.count+=1
        return g,image,dict(de=de,led=led,active=active)


def fresh(profile,*,flags=2,mailbox=0,lows=(),**kwargs):
    g,image,pins=profile
    m=Device(image,flags=flags,seed=flags+mailbox,stack_top=0x8e,eeprom=bytes(g.eeprom),
             eear_initial=0x1a5,lows=lows,**pins,**kwargs)
    m.ram[RAMEND-1:RAMEND+1]=mailbox.to_bytes(2,'little')
    assert m.io[0x21]==0 and m.wd_period==float('inf')
    return m


def ready(profile,**kwargs):
    m=fresh(profile,**kwargs)
    m.run_until(lambda:m.pc==m.image.symbols['select_start'])
    assert m.wd_period==F_CPU and m.io[0x21]&8 and m.r[1]==0
    return m


def exchange(m,packet,response):
    before=len(m.tx);m.feed(bytes(packet))
    m.run_until(lambda:len(m.tx)>=before+len(response) and m.pc==m.image.symbols['getch']
                and not m.rx and not m.scheduled_rx and not m.de_on)
    assert bytes(m.tx[before:])==bytes(response),(bytes(m.tx[before:]),bytes(response))
    assert not m.pending_spm and not m.dirty_words and not m.rx_overruns and not m.partial_gate_frames
    assert m.r[1]==0 and not m.self_echo_received


def select(m):exchange(m,m.image.token+b'\x30\x20',b'\x20\x2e')


def reenter(m):
    count=len(m.eeprom_reads);until=m.break_signal()
    m.run_until(lambda:m.pc==m.image.symbols['select_start'] and len(m.eeprom_reads)==count+1 and m.cycles>=until)
    assert not m.led_on and not m.de_on and not m.dirty_words and m.get_sp()==0x8e


def park(m,packet,expected=b'',errors=None):
    before=len(m.tx);m.feed(bytes(packet),errors=errors)
    parked={m.image.symbols[n] for n in ('park_high','park_low','high_dispatch')}
    m.run_until(lambda:m.pc in parked and not m.io[0xa]&16 and not m.scheduled_rx and not m.rx and not m.led_on)
    assert bytes(m.tx[before:])==expected


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--library',type=Path,required=True);args=parser.parse_args()
    provenance=json.loads((ROOT/'tests/support_m16/provenance.json').read_text())
    for name,record in provenance.items():
        assert hashlib.sha256((ROOT/'tests/support'/name).read_bytes()).hexdigest()==record['original_sha256']
        assert hashlib.sha256((ROOT/'tests/support_m16'/name).read_bytes()).hexdigest()==record['derived_sha256']
    start=time.monotonic();gen=Generator(args.library);checks={}
    baseline=gen.make();count=0
    for flags in range(16):
        for mailbox in (0,0xffd3,0xffff):
            for low in (False,True):
                m=fresh(baseline,flags=flags,mailbox=mailbox,lows=((0,30000),) if low else ())
                wait=m.image.symbols['break_wait_release'];m.run_until(lambda:m.pc in (0,wait))
                accepted=bool(flags&2 or flags&8 and mailbox==0xffd3 or low)
                assert (m.pc==wait)==accepted
                assert m.io[0x34]==flags&4 and m.ram[RAMEND]==4
                if accepted:assert m.wd_period==F_CPU and m.get_sp()==0x8e
                else:
                    assert m.wd_period==float('inf') and not m.io[0x21]&8
                    m.step();assert m.pc==baseline[0].boot_enable_address # actual4-byte JMP
                    m.run_until(lambda:m.pc==wait);assert m.wd_period==F_CPU
                count+=1
    checks['reset_mailbox_break_factory_jmp']=count
    print('PASS m16 reset/mailbox/BREAK/factory JMP',count,flush=True)
    for rate in (9600,19200,38400,57600,115200,230400,460800):
        for led,active,de in ((('D',5),1,('D',2)),(('A',7),0,('C',7)),(('D',2),1,('B',0)),(None,1,('A',0))):
            profile=gen.make(rate,de,led,active);m=ready(profile)
            select(m);assert m.led_on==bool(led)
            exchange(m,b'\x03\x00\x80\x01\x20',b'\x20\x25\x2e')
            # Last Flash byte remains Flash, never the EEPROM INFO snapshot.
            exchange(m,b'\x03\xff\x3f\x01\x20',b'\x20\xff\x2e')
            reenter(m);select(m);exchange(m,b'\x30\x20',b'\x20\x2e')
    checks['baud_gpio_led_info_lastbyte_repeated_break']=28
    print('PASS m16 baud/GPIO/LED/INFO/final Flash byte/repeated BREAK',28,flush=True)
    # Fixed-point hold-loop proof plus an executed delayed EEPROM completion.
    for low,busy in ((True,False),(False,True),(True,True)):
        m=fresh(baseline,lows=((0,100000),) if low else (),eewe_busy=busy)
        wait=m.image.symbols['break_wait_release'];m.run_until(lambda:m.pc==wait)
        for _ in range(1000):
            cycle=m.cycles;m.step();m.run_until(lambda:m.pc==wait)
            assert m.cycles-cycle==5 and m.cycles-m.last_wdr==5
            assert not m.spm_events and not m.eeprom_reads
    m=fresh(baseline,eewe_busy=True,eewe_clear_cycle=90000,lows=((0,100000),))
    m.run_until(lambda:m.pc==m.image.symbols['select_start'])
    assert m.eeprom_reads[0][0]>=100000 and m.spm_events[0][0]>=100000
    checks['hold_and_eeprom_readiness']=3001
    print('PASS m16 hold-loop/EEPROM readiness',flush=True)
    # Range endpoints/exact ID and CRC mismatch aborts.
    for identity in (1,0x123456,0xfffffe):
        profile=gen.make(identity=identity)
        for lower,upper in ((0,0xffffff),(identity-1,identity),(identity,identity+1),(0,identity-1)):
            m=ready(profile)
            def frame(value,mode):
                token=value.to_bytes(3,'little');return token+bytes([crc8(token)^0xf8,mode])
            packet=frame(upper,0)+frame(lower,1)
            park(m,packet,b'\x01' if lower<identity<=upper else b'')
        for offset in range(4):
            m=ready(profile);token=bytearray(m.image.token);token[offset]^=1
            park(m,token+b'\x30\x20')
    checks['discovery_and_select_rejections']=24
    for command in (b'\x00',b'\x01',b'\x30\x21',b'\x02\x00\x00\x40'):
        m=ready(baseline);select(m);park(m,command);assert not m.spm_actions
    m=ready(baseline);select(m);park(m,b'\x30',errors=[0x10]);assert not m.spm_actions
    checks['invalid_mode_eop_page64_frame_error']=5
    # A rejected EOP may leave only the temporary SPM page buffer populated.
    # BREAK must discard it before a subsequent valid application write.
    profile=gen.make(rate=460800);m=ready(profile);select(m)
    original=bytes(m.flash)
    park(m,b'\x02\x00\x00\x80'+bytes(range(128))+b'\x21')
    assert bytes(m.flash)==original and not m.spm_actions and m.dirty_words
    reenter(m);assert not m.dirty_words
    select(m)
    exchange(m,b'\x02\x7f\x01\x80'+bytes([0x5a])*128+b'\x20',b'\x20\x2e')
    assert bytes(m.flash[0x100:0x180])==bytes([0x5a])*128
    assert bytes(m.flash[:0x100])==original[:0x100] and bytes(m.flash[0x180:])==original[0x180:]
    checks['aborted_buffer_cleanup_and_page_alignment']=2
    # Two independent instruction streams share host requests and device TX.
    nodes=[ready(gen.make(rate=460800,identity=identity)) for identity in (0x123456,0x123457)]
    bus=DiscoveryBus(nodes)
    for selected in (0,1):
        before=len(bus.outputs)
        bus.send(nodes[selected].image.token+b'\x30\x20')
        bus.run_until(lambda:len(bus.outputs)>=before+2 and not bus.active_drivers
            and all(not n.scheduled_rx and not n.rx for n in nodes)
            and nodes[selected].pc==nodes[selected].image.symbols['getch'])
        assert [(who,value) for _,who,value in bus.outputs[before:]]==[(selected,0x20),(selected,0x2e)]
        assert nodes[selected].led_on and not nodes[1-selected].led_on and not bus.collisions
        counts=[len(n.eeprom_reads) for n in nodes]
        until=bus.send_break(duration=30000)
        bus.run_until(lambda:all(n.cycles>=until and n.pc==n.image.symbols['select_start']
            and len(n.eeprom_reads)==counts[i]+1 for i,n in enumerate(nodes)))
        assert all(not n.led_on and not n.dirty_words for n in nodes)
    checks['two_node_select_isolation_and_break']=2
    # Every 128-byte application page including3E80. Fast SPM peripheral fixture
    # is explicit; separate first/last-page tests below use nominal4.5ms delays.
    profile=gen.make(rate=460800);m=ready(profile,erase_cycles=64,write_cycles=64);select(m)
    protected=bytes(m.flash[BOOT:])
    for address in range(0,BOOT,128):
        payload=bytes(((address>>7)*19+i*31)&255 for i in range(128))
        exchange(m,bytes([2,address&255,address>>8,128])+payload+b'\x20',b'\x20\x2e')
        assert bytes(m.flash[address:address+128])==payload
        exchange(m,bytes([3,address&255,address>>8,128,0x20]),b'\x20'+payload+b'\x2e')
        assert bytes(m.flash[BOOT:])==protected
    for address in (BOOT,0x3fff,0x4000,0xff80):
        before=len(m.spm_actions)
        exchange(m,bytes([2,address&255,address>>8,128])+bytes(128)+b'\x20',b'\x20\x2e')
        assert len(m.spm_actions)==before and bytes(m.flash[BOOT:])==protected
    for address in (0,0x3780,0x3800,0x3e80):
        slow=ready(profile);select(slow);payload=bytes(range(128))
        exchange(slow,bytes([2,address&255,address>>8,128])+payload+b'\x20',b'\x20\x2e')
        assert bytes(slow.flash[address:address+128])==payload, hex(address)
        assert (slow.spm_busy_reads>0)==(address<0x3800), (hex(address),slow.spm_busy_reads)
    checks['all_application_pages_readback']=BOOT//128
    checks['protected_addresses']=4;checks['nominal_spm_boundary_pages']=4
    print('PASS m16 all126 application pages/readback, boot guards, nominal RWW/NRWW timings',flush=True)
    m=ready(baseline);select(m)
    # An event-free polling loop may be advanced by whole periods only. The
    # final executed step/advance raises the actual peripheral watchdog event.
    try:m.advance(F_CPU-(m.cycles-m.last_wdr))
    except WatchdogReset:pass
    else:raise AssertionError('watchdog did not reset selected idle session')
    assert m.wd_reset
    checks['selected_idle_watchdog']=1
    report=dict(status='PASS_ATMEGA16_BOUNDED_MODEL',hardware_access=False,physical_tests=False,
        generated_images=gen.count,checks=checks,elapsed_seconds=round(time.monotonic()-start,3),
        source_sha256=hashlib.sha256(prepare_m16_templates.SOURCE.read_bytes()).hexdigest())
    destination=ROOT/'build/m16-model-verification.json';destination.parent.mkdir(exist_ok=True)
    destination.write_text(json.dumps(report,indent=2)+'\n')
    print('PASS m16 bounded AVR instruction model',report['elapsed_seconds'],'seconds',flush=True)


if __name__=='__main__':main()
