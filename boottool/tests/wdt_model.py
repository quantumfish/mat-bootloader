"""Offline current-firmware verification. Original CPU executors stay unchanged.

The WDT peripheral fixture explicitly uses WDTON=unprogrammed, write windows,
WDRF forcing WDE on modern parts, and reserved bit masks. No running registers,
PC, SRAM, flash, or flags are repaired. Initial SRAM and reset WDT are fixtures.
"""
from pathlib import Path
import hashlib, json, sys, time
sys.dont_write_bytecode=True
BOOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(BOOT/'tests'),str(BOOT/'tools')]
from test_firmware_model import ConfiguredMCU as M8
from m16_model import ConfiguredMCU as M16
from modern_model import ConfiguredMCU as Modern
from power_abi import configure
configure(M8,M16,Modern)
from test_no_de_model import SerialMixin
from test_modern_model import decode
from support_modern import geometry
from support_modern.discovery_model import DiscoveryImage
from support_modern.model_bus import crc8
import prepare_templates
F_CPU=7372800

class WdtFixture:
    modern=False
    zero_register=17

    def zero_boundary_active(self):
        return self.pc!=self.image.symbols['park'] or (self.r[28]==0x88 if self.modern else bool(self.io[0x0a]&8))
    def __init__(self,*args,initial_wde=None,wdton_programmed=False,**kwargs):
        self.wdton_programmed=wdton_programmed
        super().__init__(*args,**kwargs)
        enabled=bool(kwargs.get('flags',0)&8) if initial_wde is None else initial_wde
        enabled=enabled or wdton_programmed
        self.io[0x21]=8 if enabled else 0
        self.wd_period=int(F_CPU*.016) if enabled else float('inf')
        self.wdt_writes=[]
        self.transient_9bit=[]
        if self.modern:self._zero_boundaries.discard(self.image.symbols['park'])
    def watchdog_write(self,value):
        assert not self.i
        # Classic WDTCR bits7:5 are read-zero; modern bit7 is W1C WDIF,
        # and our reset fixture has no pending watchdog interrupt.
        effective=value&(0x7f if self.modern else 0x1f)
        if self.wdton_programmed:effective|=8
        if self.modern and self.io[0x34]&8:effective|=8
        if effective&0x10:
            assert effective&8,'unlock must set WDE'
            self.wd_window=self.cycles+4
            mask=0x27 if self.modern else 7
            effective=(effective&~mask)|(self.io[0x21]&mask)
        else:
            assert self.cycles<=self.wd_window,'WDT four-cycle window exceeded'
            assert not self.io[0x34]&8,'WDRF must be cleared before disable'
        self.io[0x21]=effective
        setting=(effective&7)|((effective>>2)&8 if self.modern else 0)
        if effective&(0x48 if self.modern else 8):
            assert setting<=9
            self.wd_period=int(F_CPU*(.016,.032,.064,.125,.25,.5,1,2,4,8)[setting])
        else:self.wd_period=float('inf')
        self.wdt_writes.append((self.cycles,self.current_pc,value,effective,self.wd_period))
        self.trace.append((self.cycles,0x21,value))

class Classic8(WdtFixture,M8):
    def write_io(self,a,v):
        if a==0x21:return self.watchdog_write(v)
        return super().write_io(a,v)
class Classic16(WdtFixture,M16):
    def write_io(self,a,v):
        if a==0x21:return self.watchdog_write(v)
        return super().write_io(a,v)
class ModernDevice(WdtFixture,Modern):
    """Actual WDT/UART peripherals; original strict RX restart oracle."""
    modern=True
    zero_register=29
    def __init__(self,*args,initial_clkps=0,**kwargs):
        assert 0<=initial_clkps<=8
        self.initial_clkps=self.clkps=initial_clkps;self.clkpce_until=-1;self.clock_writes=[]
        super().__init__(*args,**kwargs)
    def read_data(self,address):
        if address==0x61:return self.clkps | (0x80 if self.cycles<=self.clkpce_until else 0)
        return super().read_data(address)
    def write_data(self,address,value):
        if address!=0x61:return super().write_data(address,value)
        value&=255;before=self.clkps;accepted=False
        if value==0x80:self.clkpce_until=self.cycles+4
        elif self.cycles<=self.clkpce_until:
            assert not value&0x80 and value&15<=8
            self.clkps=value&15;self.clkpce_until=-1;accepted=True
        self.clock_writes.append((self.cycles,self.current_pc,value,before,self.clkps,accepted))
    def step(self):
        if self.pc==self.image.symbols['park'] and self.r[28]==0x88:assert self.r[self.zero_register]==0
        result=super().step()
        assert self.clkps==self.initial_clkps,'Firmware changed the CPU clock'
        return result
    def write_peripheral(self,a,v):
        if a==0x21:return self.watchdog_write(v)
        if a==0xa and v==0x18:
            assert self.current_pc!=self.image.symbols.get('initial_wdt_disable'), 'Runtime RX pulse is forbidden'
        if a==0xa and v in (0,0x8e):
            assert not self.i and not self.de_on
            assert self.tx_done is None or self.cycles>=self.tx_done
            self.flushed_frames+=len(self.rx);self.rx.clear()
            self.io[a]=v;self._record_gate(self._rxen_history,False)
            self.trace.append((self.cycles,a,v))
            if v==0x8e:self.transient_9bit.append((self.cycles,self.current_pc))
            return
        if a==0xc:assert not self.io[0xa]&4, '9-bit TX'
        return super().write_peripheral(a,v)
    def read_peripheral(self,a):
        if a==0xc:assert not self.io[0xa]&4, '9-bit RX'
        return super().read_peripheral(a)
class Node8(SerialMixin,Classic8):
    def write_io(self,a,v):return self.serial_write(a,v,super().write_io)
class Node16(SerialMixin,Classic16):
    def write_io(self,a,v):return self.serial_write(a,v,super().write_io)
class NodeModern(SerialMixin,ModernDevice):
    def write_peripheral(self,a,v):
        if a==0xc:assert not self.io[0xa]&4,'9-bit TX'
        return self.serial_write(a,v,super().write_peripheral)

class Profile:
    def __init__(self,row):
        self.row=row;self.family=row['family'];self.flash=row['flash'];self.boot=row['boot']
        self.page=row['page'];self.ramend=row['ramend'];self.ee=row['eeprom']
        self.nrww={8192:0x1800,16384:0x3800,32768:0x7000}[self.flash]
        if self.family=='modern':geometry.configure(self.flash,self.boot,self.page,self.ramend,self.ee,self.nrww)
        folder=Path(row['folder']);blob=(folder/'code.bin').read_bytes()
        assert len(blob)==row['code_bytes']<=256 and hashlib.sha256(blob).hexdigest()==row['code_sha256']
        symbols=json.loads((folder/'symbols.json').read_text())
        memory=bytearray(b'\xff'*self.flash);memory[self.boot:self.boot+len(blob)]=blob
        encoder=prepare_templates.load_encoder()
        code={pc:decode(encoder.base,pc,int.from_bytes(memory[pc:pc+2],'little')) for pc in range(self.boot,self.boot+len(blob),2)}
        code[0]=('rjmp',[],0)
        widths={pc:2 for pc in code}
        token=row['identity'].to_bytes(3,'little');token+=bytes([crc8(token)])
        self.image=DiscoveryImage(folder,bytes(memory[self.boot:]),dict(enumerate(memory)),code,symbols,widths,None,token,
            tuple(symbols[x] for x in ('select_id0','select_id1','select_id2','select_crc')))
        self.cls=({'m8':Classic8,'m16':Classic16,'modern':ModernDevice} if row['de'] else {'m8':Node8,'m16':Node16,'modern':NodeModern})[self.family]
    def fresh(self,flags=2,mailbox=0,lows=(),**kwargs):
        args=dict(flags=flags,seed=31+flags+mailbox,stack_top=(self.ramend&0xff00)|0x18 if self.family=='modern' else 0x86,
            eeprom=bytes([37])+b'\xff'*(self.ee-1),eear_initial=0x1a5,lows=lows,
            led=tuple(self.row['led']) if self.row['led'] else None,active=self.row['active'])
        if self.row['de']:args['de']=tuple(self.row['de_pin'])
        m=self.cls(self.image,**args,**kwargs)
        m.ram[self.ramend-1:self.ramend+1]=mailbox.to_bytes(2,'little')
        return m
    def ready(self,**kwargs):
        m=self.fresh(**kwargs);m.run_until(lambda:m.pc==self.image.symbols['select_start'])
        assert m.wd_period==F_CPU and m.io[0x21]&8 and m.r[m.zero_register]==0
        return m

def exchange(m,packet,reply):
    count=len(m.tx);m.feed(bytes(packet))
    m.run_until(lambda:len(m.tx)>=count+len(reply) and m.pc==m.image.symbols['getch'] and not m.rx and not m.scheduled_rx)
    assert bytes(m.tx[count:])==reply,(bytes(m.tx[count:]),reply)
    assert not m.pending_spm and not m.dirty_words and not m.rx_overruns and not m.partial_gate_frames
    assert m.r[m.zero_register]==0 and m.io[0xa]&0x18==0x18 and not m.de_on
def select(m):exchange(m,m.image.token+b'\x30\x20',b'\x20\x2e')
def reenter(m):
    before=len(m.eeprom_reads);until=m.break_signal(duration=30000)
    m.run_until(lambda:m.cycles>=until and m.pc==m.image.symbols['select_start'] and len(m.eeprom_reads)==before+1)
    assert not m.led_on and not m.dirty_words and not m.rx
def park(m,packet,reply=b'',errors=None):
    before=len(m.tx);m.feed(bytes(packet),errors=errors)
    targets={m.image.symbols[x] for x in ('park_high','park_low','high_dispatch')}
    m.run_until(lambda:m.pc in targets and not m.io[0xa]&16 and not m.rx and not m.scheduled_rx)
    assert bytes(m.tx[before:])==reply and not m.led_on
def timeout(m):
    last=m.last_wdr
    for _ in range(64):m.step()
    assert m.last_wdr==last,'Unexpected WDR in idle state'
    m.advance(m.wd_period-(m.cycles-m.last_wdr)-1)
    assert not m.wd_reset
    try:m.advance(1)
    except Exception as exc:assert type(exc).__name__=='WatchdogReset'
    else:raise AssertionError('WDT deadline missed')

def test_profile(row,full=False):
    p=Profile(row);s=p.image.symbols;checks={};start=time.monotonic()
    for flags in range(16):
        for mailbox in (0,0xffd3,0xffff):
            for low in (False,True):
                m=p.fresh(flags,mailbox,((0,30000),) if low else ())
                m.run_until(lambda:m.pc in (0,s['break_wait_release']))
                accepted=bool(flags&2 or flags&8 and mailbox==0xffd3 or low)
                assert (m.pc!=0)==accepted,(flags,mailbox,low,m.pc)
                assert m.r[2]==flags and not m.io[0x34]&8
                assert bytes(m.ram[p.ramend-1:p.ramend+1])!=b'\xd3\xff'
                if accepted:assert m.wd_period==F_CPU and m.io[0x21]&8
                else:
                    assert m.wd_period==float('inf') and not m.io[0x21]&0x48
                    m.advance(3*F_CPU);assert not m.wd_reset
    checks['reset_flags_mailbox_break_and_3s_app_wdt_off']=96
    # A WDE-enabled pre-reset fixture must still be disabled on direct handoff.
    for flags in (0,1,4,8):
        m=p.fresh(flags=flags,initial_wde=True);m.run_until(lambda:m.pc==0)
        assert m.wd_period==float('inf') and not m.io[0x21]&0x48
    checks['initial_wde_enabled_handoff']=4
    if p.family!='m16':
        for flags in (1,8):
            m=p.fresh(flags=flags,wdton_programmed=True)
            m.run_until(lambda:m.pc==0)
            assert m.io[0x21]&8 and m.wd_period!=float('inf')
        checks['programmed_WDTON_expected_cannot_disable']=2
    m=p.ready();select(m);assert m.led_on==bool(row['led'])
    info=0x4000 if p.family=='m8' else 0x8000
    exchange(m,bytes([3,info&255,info>>8,1,32]),b'\x20\x25\x2e')
    for address,length in ((0,1),(p.boot-1,1),(p.boot,256),(p.flash-1,1)):
        exchange(m,bytes([3,address&255,address>>8,length&255,32]),b'\x20'+bytes(m.flash[address:address+length])+b'\x2e')
    checks['select_led_info_read_boundaries']=6
    for lower,upper in ((0,0xffffff),(row['identity']-1,row['identity']),(row['identity'],row['identity']+1),(0,row['identity']-1)):
        m=p.ready()
        def frame(v,mode):
            raw=v.to_bytes(3,'little');return raw+bytes([crc8(raw)^248,mode])
        park(m,frame(upper,0)+frame(lower,1),b'\x01' if lower<row['identity']<=upper else b'')
    for offset in range(4):
        m=p.ready();token=bytearray(m.image.token);token[offset]^=1;park(m,token+b'\x30\x20')
    checks['discovery_and_select_rejections']=8
    for packet in (b'\x00',b'\x01',b'\x30\x21',bytes([2,0,0,128 if p.page==64 else 64]),bytes([3,0,0,1,0x21])):
        m=p.ready();select(m);park(m,packet);assert not m.spm_actions
    # Inject FE at each byte of SELECT+SYNC, READ and WRITE including footer.
    packets=[(False,p.image.token+b'\x30\x20'),(True,bytes([3,0,0,1,32])),
             (True,bytes([2,0,0,p.page])+bytes(range(p.page))+b'\x20')]
    errors_checked=0
    for selected,packet in packets:
        offsets=range(len(packet)) if full else sorted(set((0,1,len(packet)//2,len(packet)-1)))
        for at in offsets:
            m=p.ready()
            if selected:select(m)
            old=bytes(m.flash);errors=[0]*len(packet);errors[at]=0x10
            park(m,packet,errors=errors)
            assert bytes(m.flash)==old and not m.spm_actions
            reenter(m);select(m);errors_checked+=1
    checks['malformed_commands_and_FE_each_phase']=5+errors_checked
    for low,busy in ((True,False),(False,True),(True,True)):
        m=p.fresh(lows=((0,100000),) if low else (),eewe_busy=busy)
        m.run_until(lambda:m.pc==s['break_wait_release'])
        for _ in range(64):
            before=m.cycles;m.step();m.run_until(lambda:m.pc==s['break_wait_release'])
            assert m.cycles-before==5 and m.cycles-m.last_wdr==5
            assert not m.spm_events and not m.eeprom_reads
    checks['hold_and_eeprom_busy_real_five_cycle_loops']=192
    m=p.ready();select(m);protected=bytes(m.flash[p.boot:])
    pages=range(0,p.boot,p.page) if full else sorted(set((0,p.nrww-p.page,p.nrww,p.boot-p.page)))
    # Nominal 4.5ms SPM on boundary tests; full-page matrix uses explicit faster
    # peripheral fixture only to bound execution time (separate from CPU steps).
    if full:m=p.ready(erase_cycles=64,write_cycles=64);select(m)
    count=0
    for address in pages:
        payload=bytes((i*17+address//p.page)&255 for i in range(p.page))
        exchange(m,bytes([2,address&255,address>>8,p.page])+payload+b'\x20',b'\x20\x2e')
        exchange(m,bytes([3,address&255,address>>8,p.page,32]),b'\x20'+payload+b'\x2e')
        assert bytes(m.flash[address:address+p.page])==payload and bytes(m.flash[p.boot:])==protected
        count+=1
    checks['application_pages_write_read']=count
    for address in (p.boot,p.flash-1,p.flash,0xff80):
        actions=len(m.spm_actions)
        exchange(m,bytes([2,address&255,address>>8,p.page])+bytes(p.page)+b'\x20',b'\x20\x2e')
        assert len(m.spm_actions)==actions and bytes(m.flash[p.boot:])==protected
    checks['protected_write_addresses']=4
    for _ in range(5):reenter(m);select(m)
    checks['repeated_BREAK']=5
    m=p.ready();select(m);park(m,bytes([2,0,0,p.page])+bytes(p.page)+b'\x21')
    assert m.dirty_words and not m.spm_actions
    reenter(m);select(m);assert not m.dirty_words
    checks['aborted_page_cleanup']=1
    m=p.ready();select(m);timeout(m)
    # Reset fixture preserves SRAM after a real modeled watchdog event.
    reset=p.fresh(flags=8);reset.ram[:]=m.ram
    reset.run_until(lambda:reset.pc==0)
    assert reset.wd_period==float('inf') and not reset.io[0x21]&0x48
    checks['idle_watchdog_reset_then_application_wdt_off']=1
    # No partial WRITE may reach page erase/write; abandoned buffer is volatile.
    for cut in ((0,1,2,3,4,5,p.page//2,p.page+3,p.page+4) if full else (3,p.page+4)):
        m=p.ready();select(m);packet=bytes([2,0,0,p.page])+bytes(p.page)+b'\x20'
        if cut:
            m.feed(packet[:cut]);m.run_until(lambda:not m.rx and not m.scheduled_rx and m.pc==s['getch'])
        timeout(m);assert not m.spm_actions
    checks['truncated_write_timeout_no_flash_erase_or_write']=9 if full else 2
    return dict(mcu=row['mcu'],de=row['de'],led=row['led'],code_bytes=row['code_bytes'],code_sha256=row['code_sha256'],
        full_page_matrix=full,status='PASS',checks=checks,elapsed_seconds=round(time.monotonic()-start,3))
