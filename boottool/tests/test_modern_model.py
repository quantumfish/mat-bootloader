#!/usr/bin/env python3
"""Execute generated modern AVR words, independently compared with GNU builds.

All three geometries, 64/128-byte pages, GPIO, discovery, reset/mailbox, BREAK,
UART, EEPROM readiness, contiguous328 boot protection and watchdog are exercised.
This bounded software model is not silicon/analog/power-loss qualification.
"""
import argparse
import ctypes as C
import hashlib
import json
from pathlib import Path
import sys
import time
from test_firmware_model import Config, Generated, Error, Pin
from modern_model import ConfiguredMCU, F_CPU, WatchdogReset, PINS
from support_modern import geometry as geom
from support_modern.discovery_model import DiscoveryImage, DiscoveryBus
from support_modern.model_bus import crc8

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'tools'))
import prepare_templates
import prepare_modern_templates


class Device(ConfiguredMCU):
    def __init__(self,*args,eewe_clear_cycle=None,**kwargs):
        self.eewe_clear_cycle=eewe_clear_cycle
        super().__init__(*args,**kwargs)
    def advance(self,cycles):
        super().advance(cycles)
        if self.eewe_clear_cycle is not None and self.cycles>=self.eewe_clear_cycle:
            self.eewe_busy=False


def decode(base,pc,word):
    if word & 0xd208 in (0x8008,0x8208):
        q=(word&7)|((word>>7)&24)|((word>>8)&32)
        register='r'+str((word>>4)&31)
        return ('ldd',[register,'Y+'+str(q)],None) if word&0x200==0 else ('std',['Y+'+str(q),register],None)
    if word & 0xfe08 == 0xfa00:return 'bst',['r'+str((word>>4)&31),str(word&7)],None
    branch={0xf406:'brtc',0xf006:'brts',0xf402:'brpl'}
    if word & 0xfc07 in branch:
        k=(word>>3)&127;k=k-128 if k&64 else k
        return branch[word&0xfc07],[f'.{k*2:+d}'],pc+2+2*k
    return base.decode(pc,word)

class Generator:
    def __init__(self,path,avr_bin,mcu):
        self.dll=C.CDLL(str(path.resolve()));self.avr_bin=avr_bin;self.mcu=mcu
        self.dll.mat_config_defaults.argtypes=[C.POINTER(Config)]
        self.dll.mat_config_set_mcu.argtypes=[C.POINTER(Config),C.c_char_p,C.POINTER(Error)]
        self.dll.mat_generate_image.argtypes=[C.POINTER(Config),C.c_uint32,C.POINTER(Generated),C.POINTER(Error)]
        self.encoder=prepare_templates.load_encoder();self.count=0
    def make(self,rate=115200,de=('D',2),led=('D',5),active=1,identity=0x123456):
        c,out,e=Config(),Generated(),Error();self.dll.mat_config_defaults(C.byref(c))
        assert self.dll.mat_config_set_mcu(C.byref(c),self.mcu.encode(),C.byref(e)),e.message
        c.rs485_baud=rate;c.de=Pin(de[0].encode(),de[1]);c.led_enabled=led is not None
        if led:c.led=Pin(led[0].encode(),led[1])
        c.led_active_level=active;c.bus_address=37
        assert self.dll.mat_generate_image(C.byref(c),identity,C.byref(out),C.byref(e)),e.message
        assert out.flash_bytes==geom.FLASH_BYTES and out.page_bytes==geom.PAGE_BYTES and out.boot_start==geom.BOOT and out.info_address==0x8000
        assert bytes(out.flash_sha256).decode()==hashlib.sha256(bytes(out.flash)).hexdigest()
        data,symbols,size=prepare_modern_templates.assemble(self.avr_bin,self.mcu,led is not None,rate,de,led or ('D',3),active,identity,ROOT/'build/gnu-modern-model'/self.mcu/str(self.count))
        assert bytes(out.flash[geom.BOOT:])==data and out.code_bytes==size
        spans=[(geom.BOOT,size)]
        code={pc:decode(self.encoder.base,pc,int.from_bytes(bytes(out.flash[pc:pc+2]),'little')) for start,size in spans for pc in range(start,start+size,2)}
        if out.factory_stub_bytes==4:
            assert bytes(out.flash[:2])==b'\x0c\x94'  # JMP with high target bits zero
            target=int.from_bytes(bytes(out.flash[2:4]),'little')*2
            assert target==out.boot_enable_address
            code[0]=('jmp',[],target)
        else:code[0]=decode(self.encoder.base,0,int.from_bytes(bytes(out.flash[:2]),'little'))
        widths={pc:2 for pc in code};widths[0]=out.factory_stub_bytes
        for pc,(op,args,target) in code.items():
            if op in ('rjmp','rcall','jmp') or op.startswith('br'):
                assert target is not None and target&(geom.FLASH_BYTES-1) in code,(pc,op,target)
        token=identity.to_bytes(3,'little');token+=bytes([crc8(token)])
        image=DiscoveryImage(ROOT/'build/gnu-modern',data,dict(enumerate(out.flash)),code,symbols,widths,None,token,tuple(symbols[n] for n in ('select_id0','select_id1','select_id2','select_crc')))
        self.count+=1
        return out,image,dict(de=de,led=led,active=active)


def fresh(profile,*,flags=2,mailbox=0,lows=(),**kwargs):
    g,image,pins=profile
    m=Device(image,flags=flags,seed=flags+mailbox,stack_top=(geom.RAMEND&0xff00)|0x8e,eeprom=bytes(g.eeprom),
             eear_initial=0x1a5,lows=lows,**pins,**kwargs)
    m.ram[geom.RAMEND-1:geom.RAMEND+1]=mailbox.to_bytes(2,'little')
    assert m.io[0x21]==8 and m.wd_period==int(F_CPU*.016)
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
    assert not m.led_on and not m.de_on and not m.dirty_words and m.get_sp()==(geom.RAMEND&0xff00)|0x8e


def park(m,packet,expected=b'',errors=None):
    before=len(m.tx);m.feed(bytes(packet),errors=errors)
    parked={m.image.symbols[n] for n in ('park_high','park_low','high_dispatch')}
    m.run_until(lambda:m.pc in parked and not m.io[0xa]&16 and not m.scheduled_rx and not m.rx and not m.led_on)
    assert bytes(m.tx[before:])==expected


def run_family(args,mcu):
    flash,boot,page,ee=prepare_modern_templates.DEVICES[mcu]
    geom.configure(flash,boot,page,0x8ff if flash==32768 else 0x4ff,ee,{8192:0x1800,16384:0x3800,32768:0x7000}[flash])
    start=time.monotonic();gen=Generator(args.library,args.avr_bin,mcu);checks={}
    baseline=gen.make();count=0
    for flags in range(16):
        for mailbox in (0,0xffd3,0xffff):
            for low in (False,True):
                m=fresh(baseline,flags=flags,mailbox=mailbox,lows=((0,30000),) if low else ())
                wait=m.image.symbols['break_wait_release'];m.run_until(lambda:m.pc in (0,wait))
                accepted=bool(flags&2 or flags&8 and mailbox==0xffd3 or low)
                assert (m.pc==wait)==accepted
                assert m.io[0x34]==0 and bytes(m.ram[geom.RAMEND-1:geom.RAMEND+1])!=b"\xd3\xff"
                if accepted:assert m.wd_period==F_CPU and m.get_sp()==(geom.RAMEND&0xff00)|0x8e
                else:
                    assert m.wd_period==int(F_CPU*.016) and m.io[0x21]&8
                    m.step();assert m.pc==baseline[0].boot_enable_address # actual4-byte JMP
                    m.run_until(lambda:m.pc==wait);assert m.wd_period==F_CPU
                count+=1
    checks['reset_mailbox_break_factory_trampoline']=count
    print('PASS modern reset/mailbox/BREAK/factory trampoline',count,flush=True)
    for rate in (9600,19200,38400,57600,115200,230400,460800):
        for led,active,de in ((('D',5),1,('D',2)),(('B',5),0,('C',5)),(('D',2),1,('B',0)),(None,1,('C',0))):
            profile=gen.make(rate,de,led,active);m=ready(profile)
            select(m);assert m.led_on==bool(led)
            exchange(m,b'\x03\x00\x80\x01\x20',b'\x20\x25\x2e')
            # Last Flash byte remains Flash, never the EEPROM INFO snapshot.
            exchange(m,bytes([3,255,(geom.FLASH_BYTES-1)>>8,1,32]),bytes([32,profile[0].flash[-1],46]))
            reenter(m);select(m);exchange(m,b'\x30\x20',b'\x20\x2e')
    checks['baud_gpio_led_info_lastbyte_repeated_break']=28
    print('PASS modern baud/GPIO/LED/INFO/final Flash byte/repeated BREAK',28,flush=True)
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
    print('PASS modern hold-loop/EEPROM readiness',flush=True)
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
    for command in (b'\x00',b'\x01',b'\x30\x21',bytes([2,0,0,128 if geom.PAGE_BYTES==64 else 64])):
        m=ready(baseline);select(m);park(m,command);assert not m.spm_actions
    m=ready(baseline);select(m);park(m,b'\x30',errors=[0x10]);assert not m.spm_actions
    checks['invalid_mode_eop_wrong_page_length_frame_error']=5
    # A rejected EOP may leave only the temporary SPM page buffer populated.
    # BREAK must discard it before a subsequent valid application write.
    profile=gen.make(rate=460800);m=ready(profile);select(m)
    original=bytes(m.flash)
    park(m,bytes([2,0,0,geom.PAGE_BYTES])+bytes(range(geom.PAGE_BYTES))+b'\x21')
    assert bytes(m.flash)==original and not m.spm_actions and m.dirty_words
    reenter(m);assert not m.dirty_words
    select(m)
    exchange(m,bytes([2,geom.PAGE_BYTES-1,1,geom.PAGE_BYTES])+bytes([0x5a])*geom.PAGE_BYTES+b'\x20',b'\x20\x2e')
    assert bytes(m.flash[0x100:0x100+geom.PAGE_BYTES])==bytes([0x5a])*geom.PAGE_BYTES
    assert bytes(m.flash[:0x100])==original[:0x100] and bytes(m.flash[0x100+geom.PAGE_BYTES:])==original[0x100+geom.PAGE_BYTES:]
    checks['aborted_buffer_cleanup_and_page_alignment']=2
    # Every reserved boot byte, including the erased328 tail and physical end.
    m=ready(baseline);select(m)
    for address in range(geom.BOOT,geom.FLASH_BYTES,256):
        exchange(m,bytes([3,address&255,address>>8,0,32]),b'\x20'+bytes(baseline[0].flash[address:address+256])+b'\x2e')
    checks['full_reserved_boot_readback_bytes']=geom.FLASH_BYTES-geom.BOOT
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
    # Every application page. Fast SPM peripheral fixture
    # is explicit; separate first/last-page tests below use nominal4.5ms delays.
    profile=gen.make(rate=460800);m=ready(profile,erase_cycles=64,write_cycles=64);select(m)
    protected=bytes(m.flash[geom.BOOT:])
    for address in range(0,geom.BOOT,geom.PAGE_BYTES):
        payload=bytes(((address>>7)*19+i*31)&255 for i in range(geom.PAGE_BYTES))
        exchange(m,bytes([2,address&255,address>>8,geom.PAGE_BYTES])+payload+b'\x20',b'\x20\x2e')
        assert bytes(m.flash[address:address+geom.PAGE_BYTES])==payload
        exchange(m,bytes([3,address&255,address>>8,geom.PAGE_BYTES,0x20]),b'\x20'+payload+b'\x2e')
        assert bytes(m.flash[geom.BOOT:])==protected
    for address in (geom.BOOT,geom.FLASH_BYTES-1,geom.FLASH_BYTES,0xff80):
        before=len(m.spm_actions)
        exchange(m,bytes([2,address&255,address>>8,geom.PAGE_BYTES])+bytes(geom.PAGE_BYTES)+b'\x20',b'\x20\x2e')
        assert len(m.spm_actions)==before and bytes(m.flash[geom.BOOT:])==protected
    for address in (0,geom.NRWW_START-geom.PAGE_BYTES,geom.NRWW_START,geom.BOOT-geom.PAGE_BYTES):
        slow=ready(profile);select(slow);payload=bytes(range(geom.PAGE_BYTES))
        exchange(slow,bytes([2,address&255,address>>8,geom.PAGE_BYTES])+payload+b'\x20',b'\x20\x2e')
        assert bytes(slow.flash[address:address+geom.PAGE_BYTES])==payload, hex(address)
        assert (slow.spm_busy_reads>0)==(address<geom.NRWW_START), (hex(address),slow.spm_busy_reads)
    checks['all_application_pages_readback']=geom.BOOT//geom.PAGE_BYTES
    checks['protected_addresses']=4;checks['nominal_spm_boundary_pages']=4
    print('PASS modern',mcu,geom.BOOT//geom.PAGE_BYTES,'application pages/readback, boot guards, nominal RWW/NRWW timings',flush=True)
    m=ready(baseline);select(m)
    # An event-free polling loop may be advanced by whole periods only. The
    # final executed step/advance raises the actual peripheral watchdog event.
    try:m.advance(F_CPU-(m.cycles-m.last_wdr))
    except WatchdogReset:pass
    else:raise AssertionError('watchdog did not reset selected idle session')
    assert m.wd_reset
    checks['selected_idle_watchdog']=1
    return dict(status='PASS_MODERN_BOUNDED_MODEL',mcu=mcu,hardware_access=False,physical_tests=False,
        generated_images=gen.count,checks=checks,elapsed_seconds=round(time.monotonic()-start,3),
        source_sha256=hashlib.sha256(prepare_modern_templates.SOURCE.read_bytes()).hexdigest())

def main():
    provenance=json.loads((ROOT/'tests/support_modern/provenance.json').read_text())
    for name,record in provenance.items():
        assert hashlib.sha256((ROOT/'tests/support_m16'/name).read_bytes()).hexdigest()==record['original_sha256']
        assert hashlib.sha256((ROOT/'tests/support_modern'/name).read_bytes()).hexdigest()==record['derived_sha256']
    parser=argparse.ArgumentParser();parser.add_argument('--library',type=Path,required=True);parser.add_argument('--avr-bin',type=Path,required=True);parser.add_argument('--mcu',choices=tuple(prepare_modern_templates.DEVICES));args=parser.parse_args()
    (ROOT/'build/modern-model-verification.json').write_text(json.dumps(dict(status='INCOMPLETE'))+'\n')
    reports=[run_family(args,mcu) for mcu in ((args.mcu,) if args.mcu else prepare_modern_templates.DEVICES)]
    (ROOT/'build/modern-model-verification.json').write_text(json.dumps(dict(status='PASS_MODERN_BOUNDED_MODEL',profiles=reports),indent=2)+'\n')
    print('PASS modern bounded AVR instruction model',[(r['mcu'],r['elapsed_seconds']) for r in reports],flush=True)
if __name__=='__main__':main()
