#!/usr/bin/env python3
"""Execute no-DE code on a full-duplex USART link, without a DE wire.

Host TX drives MCU RX; MCU TX goes only to host, with no local echo. RXEN/FIFO,
UART timing, CPU, stack, SPM and EEPROM behavior remain modeled as before.
The TX peripheral asserts TXEN and disabled RXEN, but has no DE prerequisite.
Every GPIO write must be the RX pull-up or selected LED; no spare pin is driven.
This is a bounded software model, not electrical/physical qualification.
"""
import argparse,ctypes as C,hashlib,json,sys,time
from pathlib import Path
from test_firmware_model import Config,Generated,Error,Pin,ConfiguredMCU as M8
from m16_model import ConfiguredMCU as M16
from modern_model import ConfiguredMCU as Modern,IO_MAP
from support_modern import geometry as geom
from support_modern.discovery_model import DiscoveryImage
from support_modern.model_bus import crc8
from test_modern_model import decode
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'tools'))
import prepare_no_de_templates as prepared
import prepare_templates
F_CPU=7372800

class SerialMixin:
    def __init__(self,*args,led=('D',5),**kwargs):
        # The parent stores a diagnostic DE pin; it is unconnected and never
        # written. The UART transmit implementation below does not read it.
        diagnostic=('B',0) if led!=('B',0) else ('C',0)
        super().__init__(*args,de=diagnostic,led=led,tied_receiver=False,self_echo=False,**kwargs)
    def serial_write(self,address,value,parent):
        if address in (0x11,0x12,0x14,0x15,0x17,0x18,0x1a,0x1b):
            op,args,_=self.instructions[self.current_pc]
            actual,bit=(int(item,0) for item in args)
            canonical=IO_MAP.get(actual,actual) if self.modern else actual
            allowed={(0x12,0)}
            if self.led_pin:allowed|={(self.led_port_address,self.led_pin[1]),(self.led_ddr_address,self.led_pin[1])}
            assert (canonical,bit) in allowed,'No-DE image drove an unrelated GPIO'
        if address!=0x0c:return parent(address,value)
        self._update_spm();self.trace.append((self.cycles,address,value))
        assert self.udre and self.io[0x0a]&8 and not self.io[0x0a]&0x10
        assert not self.txc and (self.tx_done is None or self.cycles>=self.tx_done)
        assert self.io[0x12]&1 and not self.io[0x11]&1 and not self.i
        bit=self.uart_bit_cycles;self.udre=False
        self.udre_at=self.cycles+1+((self.uart_phase-self.cycles-1)%bit)
        self.tx_done=self.udre_at+self.uart_frame_cycles;self.tx_complete_delivered=False
        self.tx.append(value);self.tx_bit_periods.append(bit)
        # Independent TX line: no source=self RX frame, no transceiver bus.
        assert self.bus is None and not self.self_echo and not self.tied_receiver

class Serial8(SerialMixin,M8):
    modern=False
    def write_io(self,a,v):return self.serial_write(a,v,super().write_io)
class Serial16(SerialMixin,M16):
    modern=False
    def write_io(self,a,v):return self.serial_write(a,v,super().write_io)
class SerialModern(SerialMixin,Modern):
    modern=True
    def write_peripheral(self,a,v):return self.serial_write(a,v,super().write_peripheral)

class Generator:
    def __init__(self,args,mcu):
        self.args,self.mcu=args,mcu;self.count=0;self.dll=C.CDLL(str(args.library.resolve()))
        self.encoder=prepare_templates.load_encoder()
        self.family,_,self.flash,self.boot,self.page=prepared.DEVICES[mcu]
        self.ramend=0x45f if self.family!='modern' else 0x8ff if self.flash==32768 else 0x4ff
        self.nrww={8192:0x1800,16384:0x3800,32768:0x7000}[self.flash]
        if self.family=='modern':geom.configure(self.flash,self.boot,self.page,self.ramend,1024 if self.flash==32768 else 512,self.nrww)
    def make(self,rate=115200,led=('D',5),active=1,identity=0x123456):
        c,out,e=Config(),Generated(),Error();self.dll.mat_config_defaults(C.byref(c))
        assert self.dll.mat_config_set_mcu(C.byref(c),self.mcu.encode(),C.byref(e)),e.message
        assert self.dll.mat_config_set_de_enabled(C.byref(c),0,C.byref(e)),e.message
        c.rs485_baud=rate;c.led_enabled=led is not None;c.led_active_level=active;c.bus_address=37
        if led:c.led=Pin(led[0].encode(),led[1]);c.de=c.led  # Stored DE is deliberately the same pin.
        assert self.dll.mat_generate_image(C.byref(c),identity,C.byref(out),C.byref(e)),e.message
        folder=ROOT/'build/gnu-no-de-model'/self.mcu/str(self.count)
        data,symbols,size=prepared.assemble(self.args.avr_bin,self.mcu,led is not None,rate,led or ('D',3),active,identity,folder)
        assert data==bytes(out.flash[self.boot:]) and out.code_bytes==size
        spans=[(self.boot,size)] if self.flash!=32768 else [(self.boot,160),(0x7fa6,size-160)]
        code={pc:decode(self.encoder.base,pc,int.from_bytes(bytes(out.flash[pc:pc+2]),'little')) for start,n in spans for pc in range(start,start+n,2)}
        if out.factory_stub_bytes==4:
            assert bytes(out.flash[:2])==b'\x0c\x94';target=int.from_bytes(bytes(out.flash[2:4]),'little')*2
            assert target==out.boot_enable_address;code[0]=('jmp',[],target)
        else:code[0]=decode(self.encoder.base,0,int.from_bytes(bytes(out.flash[:2]),'little'))
        widths={pc:2 for pc in code};widths[0]=out.factory_stub_bytes
        for pc,(op,_,target) in code.items():
            if op in ('rjmp','rcall','jmp') or op.startswith('br'):assert target&(self.flash-1) in code,(pc,op,target)
        token=identity.to_bytes(3,'little');token+=bytes([crc8(token)])
        image=DiscoveryImage(folder,data,dict(enumerate(out.flash)),code,symbols,widths,None,token,tuple(symbols[x] for x in ('select_id0','select_id1','select_id2','select_crc')))
        self.count+=1;return out,image,dict(led=led,active=active)
    def fresh(self,profile,flags=2,mailbox=0,lows=(),**kwargs):
        out,image,pins=profile;cls=Serial8 if self.family=='m8' else Serial16 if self.family=='m16' else SerialModern
        m=cls(image,flags=flags,seed=flags+mailbox,stack_top=((self.ramend&0xff00) if self.family=='modern' else 0)|0x8e,eeprom=bytes(out.eeprom),eear_initial=0x1a5,lows=lows,**pins,**kwargs)
        m.ram[self.ramend-1:self.ramend+1]=mailbox.to_bytes(2,'little');return m
    def ready(self,profile,**kwargs):
        m=self.fresh(profile,**kwargs);m.run_until(lambda:m.pc==m.image.symbols['select_start']);return m

def exchange(m,packet,response):
    before=len(m.tx);m.feed(bytes(packet))
    m.run_until(lambda:len(m.tx)>=before+len(response) and m.pc==m.image.symbols['getch'] and not m.rx and not m.scheduled_rx)
    assert bytes(m.tx[before:])==bytes(response),(bytes(m.tx[before:]),bytes(response))
    assert not m.pending_spm and not m.dirty_words and not m.rx_overruns and not m.partial_gate_frames
    assert not m.de_edges and not m.initialized_de and not m.self_echo_received
    assert m.io[0xa]&0x18==0x18 and m.r[1]==0
def select(m):exchange(m,m.image.token+b'\x30\x20',b'\x20\x2e')
def reenter(m):
    snapshots=len(m.eeprom_reads);until=m.break_signal(duration=30000)
    m.run_until(lambda:m.cycles>=until and m.pc==m.image.symbols['select_start'] and len(m.eeprom_reads)==snapshots+1)
    assert not m.led_on and not m.dirty_words and not m.rx
def park(m,packet,expected=b'',errors=None):
    before=len(m.tx);m.feed(bytes(packet),errors=errors)
    m.run_until(lambda:m.pc in {m.image.symbols[x] for x in ('park_high','park_low','high_dispatch')} and not m.io[0xa]&16 and not m.rx and not m.scheduled_rx)
    assert bytes(m.tx[before:])==expected and not m.led_on

def family(args,mcu):
    start=time.monotonic();gen=Generator(args,mcu);base=gen.make();checks={}
    for flags in range(16):
        for magic in (0,0xffd3,0xffff):
            for low in (False,True):
                m=gen.fresh(base,flags=flags,mailbox=magic,lows=((0,30000),) if low else ())
                wait=m.image.symbols['break_wait_release'];m.run_until(lambda:m.pc in (0,wait))
                assert (m.pc==wait)==bool(flags&2 or flags&8 and magic==0xffd3 or low)
                if m.pc==0:m.step();assert m.pc==base[0].boot_enable_address
    checks['reset_mailbox_break_factory_stub']=96
    for rate in (9600,19200,38400,57600,115200,230400,460800):
        for led,active in ((('D',2),1),(('D',2),0),(('C',5),0),(None,1)):
            p=gen.make(rate,led,active);m=gen.ready(p);select(m)
            assert m.led_on==bool(led)
            info=p[0].info_address;exchange(m,bytes([3,info&255,info>>8,1,32]),b'\x20\x25\x2e')
            exchange(m,bytes([3,255,(gen.flash-1)>>8,1,32]),bytes([32,p[0].flash[-1],46]))
            reenter(m);select(m)
    checks['baud_gpio_freed_pd2_polarity_info_lastbyte_break']=28
    # Range discovery replies are observed on this point-to-point TX line.
    for identity in (1,0x123456,0xfffffe):
        p=gen.make(identity=identity)
        for lower,upper in ((0,0xffffff),(identity-1,identity),(identity,identity+1),(0,identity-1)):
            m=gen.ready(p)
            def frame(v,mode):
                token=v.to_bytes(3,'little');return token+bytes([crc8(token)^248,mode])
            park(m,frame(upper,0)+frame(lower,1),b'\x01' if lower<identity<=upper else b'')
        for i in range(4):
            m=gen.ready(p);token=bytearray(m.image.token);token[i]^=1;park(m,token+b'\x30\x20')
    checks['discovery_crc_select_rejections']=24
    for packet in (b'\x00',b'\x01',b'\x30\x21',bytes([2,0,0,128 if gen.page==64 else 64])):
        m=gen.ready(base);select(m);park(m,packet);assert not m.spm_actions
    m=gen.ready(base);select(m);before=len(m.data_reads)
    park(m,b'\x30',errors=[0x10]);assert len(m.data_reads)==before and m.flushed_frames>=1
    reenter(m);select(m);checks['bad_mode_eop_page_length_fe_before_udr_fifo_flush']=5
    # Unbounded held BREAK and busy EEPROM still service WDR before SPM.
    for low,busy in ((True,False),(False,True),(True,True)):
        m=gen.fresh(base,lows=((0,100000),) if low else (),eewe_busy=busy);wait=m.image.symbols['break_wait_release'];m.run_until(lambda:m.pc==wait)
        for _ in range(1000):
            cycle=m.cycles;m.step();m.run_until(lambda:m.pc==wait)
            assert m.cycles-cycle==5 and m.cycles-m.last_wdr==5 and not m.spm_events and not m.eeprom_reads
    checks['break_eeprom_hold_loop']=3000
    p=gen.make(rate=460800);m=gen.ready(p,erase_cycles=64,write_cycles=64);select(m);protected=bytes(m.flash[gen.boot:])
    for address in range(0,gen.boot,gen.page):
        payload=bytes(((address//gen.page)*19+i*31)&255 for i in range(gen.page))
        exchange(m,bytes([2,address&255,address>>8,gen.page])+payload+b'\x20',b'\x20\x2e')
        exchange(m,bytes([3,address&255,address>>8,gen.page,32]),b'\x20'+payload+b'\x2e')
        assert bytes(m.flash[address:address+gen.page])==payload and bytes(m.flash[gen.boot:])==protected
    for address in (gen.boot,gen.flash-1,gen.flash,0xff80):
        old=len(m.spm_actions);exchange(m,bytes([2,address&255,address>>8,gen.page])+bytes(gen.page)+b'\x20',b'\x20\x2e')
        assert len(m.spm_actions)==old and bytes(m.flash[gen.boot:])==protected
    for address in range(gen.boot,gen.flash,256):exchange(m,bytes([3,address&255,address>>8,0,32]),b'\x20'+protected[address-gen.boot:address-gen.boot+256]+b'\x2e')
    checks['all_application_pages_and_boot_protection']=gen.boot//gen.page
    # An aborted temporary page buffer is cleared by BREAK before new writes.
    m=gen.ready(p);select(m);park(m,bytes([2,0,0,gen.page])+bytes(gen.page)+b'\x21');assert m.dirty_words and not m.spm_actions
    reenter(m);select(m);assert not m.dirty_words
    for address in (0,gen.nrww-gen.page,gen.nrww,gen.boot-gen.page):
        m=gen.ready(p);select(m);payload=bytes(range(gen.page))
        exchange(m,bytes([2,address&255,address>>8,gen.page])+payload+b'\x20',b'\x20\x2e')
        assert bytes(m.flash[address:address+gen.page])==payload
    checks['abort_cleanup_and_nominal_spm_boundaries']=5
    m=gen.ready(base);select(m)
    try:m.advance(F_CPU-(m.cycles-m.last_wdr))
    except Exception as error:assert type(error).__name__=='WatchdogReset'
    else:raise AssertionError('watchdog absent')
    checks['selected_idle_watchdog']=1
    result=dict(mcu=mcu,status='PASS_NO_DE_BOUNDED_MODEL',images=gen.count,checks=checks,seconds=round(time.monotonic()-start,3))
    print('PASS no-DE full-duplex model',mcu,result['seconds'],checks['all_application_pages_and_boot_protection'],'pages',flush=True);return result

def main():
    p=argparse.ArgumentParser();p.add_argument('--library',type=Path,required=True);p.add_argument('--avr-bin',type=Path,required=True);p.add_argument('--mcu',choices=tuple(prepared.DEVICES));args=p.parse_args()
    path=ROOT/'build/no-de-model-verification.json';path.write_text('{"status":"INCOMPLETE"}\n')
    records=[family(args,mcu) for mcu in ((args.mcu,) if args.mcu else prepared.DEVICES)]
    path.write_text(json.dumps(dict(status='PASS_NO_DE_BOUNDED_MODEL',hardware_access=False,physical_tests=False,profiles=records),indent=2)+'\n')
if __name__=='__main__':main()
