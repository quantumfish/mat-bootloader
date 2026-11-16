#!/usr/bin/env python3
"""Bounded instruction proof for 300-baud zero BREAK on current Guard24.

No CPU executor, firmware, register, PC or watchdog state is repaired. Long
steady loops are checked by executing 64 real iterations, then only peripheral
time advances over a proven event-free suffix shorter than the WDT deadline.
The LOW loop's real WDR is executed again before release. Reset phase coverage
uses the exact first pin sample and qualification threshold to partition every
possible phase, with executed boundary and representative phase checks.
"""
import argparse
import json
from pathlib import Path
import time

from test_wdt_models import ROOT,build,v,timing


def cpu_state(m):
    return (m.pc,bytes(m.r),bytes(m.ram),tuple(m.io),
            tuple(m.stack),m.c,m.z,m.n,m.v,m.s,m.t,m.i)


def step(m):
    assert m.pc!=0,'Unexpected application handoff during a live boot session'
    m.step()
    assert m.pc!=0,'Unexpected application handoff during a live boot session'


def until(m,predicate,limit=100000):
    for _ in range(limit):
        if predicate():return
        step(m)
    raise AssertionError('Bounded instruction deadline')


def loop_proof(m,label,period,feeds):
    assert m.pc==label
    # First pass establishes a stable UART status register/T-bit value.
    before=m.cycles;step(m);until(m,lambda:m.pc==label)
    assert m.cycles-before==period
    stable=cpu_state(m);previous_wdr=m.last_wdr
    for _ in range(64):
        before=m.cycles;step(m);until(m,lambda:m.pc==label)
        assert m.cycles-before==period and cpu_state(m)==stable
        if feeds:assert m.cycles-m.last_wdr==period
        else:assert m.last_wdr==previous_wdr
    assert not m.scheduled_rx and not m.rx and not m.pending_spm and not m.de_on


def quiet_advance(m,cycles):
    if cycles<=0:return
    assert not m.scheduled_rx and not m.rx and not m.pending_spm and not m.de_on
    assert cycles+m.cycles-m.last_wdr<m.wd_period,'Cannot skip a possible WDT event'
    before=cpu_state(m)
    m.advance(cycles)
    assert cpu_state(m)==before and not m.wd_reset


def settle_getch(m):
    until(m,lambda:m.pc==m.image.symbols['getch'] and not m.rx and not m.scheduled_rx)


def prepare(profile,state):
    m=profile.ready()
    if state=='unselected':settle_getch(m)
    elif state=='parked':v.park(m,b'\0\0\0\0\x30\x20')
    elif state in ('discovery-upper','discovery-presence'):
        def frame(identity,mode):
            raw=identity.to_bytes(3,'little')
            return raw+bytes([v.crc8(raw)^0xf8,mode])
        if state=='discovery-upper':
            before=len(m.tx);m.feed(frame(0xffffff,0));settle_getch(m)
            assert len(m.tx)==before
        else:v.park(m,frame(0xffffff,0)+frame(0,1),b'\x01')
    else:
        v.select(m)
        if state=='write-partial':
            m.feed(bytes([2,0,0,profile.page])+b'\x12\x34\x56\x78')
            settle_getch(m);assert m.dirty_words and not m.spm_actions
        elif state=='write-bad-eop':
            v.park(m,bytes([2,0,0,profile.page])+bytes(profile.page)+b'\x21')
            assert m.dirty_words and not m.spm_actions
        else:assert state=='selected'
    return m


def pulse(m,hz,high_cycles,low_ms=30):
    symbols=m.image.symbols
    before_tx=len(m.tx);before_spm=len(m.spm_events);before_actions=len(m.spm_actions)
    before_flash=bytes(m.flash);before_ee=bytes(m.eeprom)
    # Default is00 at300baud: LOW9/300s. A separately qualified native pulse
    # may also use this primitive. Any supported boot UART (>=9600baud)
    # completes an all-zero frame with a LOW stop bit inside these long LOWs.
    start=m.cycles;end=start+hz*low_ms//1000
    m.break_signal(start=start,duration=end-start,inject_fe=True)
    until(m,lambda:m.pc==symbols['break_wait_release'])
    qualification=m.cycles-start
    assert qualification<end-start
    loop_proof(m,symbols['break_wait_release'],5,True)
    # CPU loop is invariant and contains WDR every5cycles; the conservative
    # peripheral-only skip omits those feeds but still cannot reach expiry.
    quiet_advance(m,max(0,((end-m.cycles-25)//5)*5))
    until(m,lambda:m.cycles>=end and m.pc==symbols['select_start'])
    assert m.cycles-m.last_wdr<100 and not m.led_on
    settle_getch(m)
    idle_period=5 if m.modern else 3
    loop_proof(m,symbols['getch'],idle_period,False)
    high_end=end+high_cycles
    assert m.cycles<high_end
    quiet_advance(m,((high_end-m.cycles)//idle_period)*idle_period)
    while m.cycles<high_end:step(m)
    assert len(m.tx)==before_tx and len(m.spm_actions)==before_actions
    assert bytes(m.flash)==before_flash and bytes(m.eeprom)==before_ee
    assert not m.dirty_words and not m.de_on and not m.led_on
    commands=[event[1] for event in m.spm_events[before_spm:]]
    assert commands==[17],commands  # Required RWW/page-buffer cleanup only.
    return qualification


def initial_outcome(profile,flags,mailbox,lows):
    m=profile.fresh(flags=flags,mailbox=mailbox,lows=lows)
    for _ in range(20000):
        if m.pc in (0,m.image.symbols['break_wait_release']):
            accepted=m.pc!=0
            assert accepted or m.wd_period==float('inf') and not m.io[0x21]&8
            assert not m.tx and not m.spm_actions
            return accepted
        m.step()
    raise AssertionError('Initial phase did not resolve')


def high_gaps(hz):
    # Native300baud stop bit, nominal80ms send period, and conservative
    #100/200ms HIGH intervals including the host MAX_GAP guard boundary.
    return ((hz+299)//300,hz//20,hz//10,hz//5)


def phase_sweep(profile,hz):
    low=hz*3//100
    results=[]
    # EXTRF and a matching WDRF mailbox are unconditional entry branches.
    reset_classes=[('POR',1,0,False),('BOR',4,0,False),('WDT-no-mailbox',8,0,False),
                   ('EXTRF',2,0,True),('WDT-mailbox',8,0xffd3,True)]
    for name,flags,mailbox,unconditional in reset_classes:
        first=None;threshold=None
        if not unconditional:
            m=profile.fresh(flags=flags,mailbox=mailbox)
            m.run_until(lambda:m.pc==m.image.symbols['park_low'])
            first=m.cycles
            lo,hi=0,low
            assert not initial_outcome(profile,flags,mailbox,())
            assert initial_outcome(profile,flags,mailbox,((0,hi),))
            while hi-lo>1:
                mid=(lo+hi)//2
                if initial_outcome(profile,flags,mailbox,((0,mid),)):hi=mid
                else:lo=mid
            threshold=hi-first
        for gap in high_gaps(hz):
            period=low+gap
            # Full phase partition: until first PIND sample the CPU has no
            # RX input-dependent path. Then LOW qualification is monotone;
            # a HIGH sample exits directly before the next LOW (gap>=3.33ms).
            boundaries=[0,low,period,(low-threshold-first) % period if threshold else 0,
                        (period-first) % period if first is not None else 0,
                        (hz*65//1000) % period]
            phases={period*i//8 for i in range(8)}
            for boundary in boundaries:
                phases.update((boundary+delta)%period for delta in (-2,-1,0,1,2))
            yes=no=0
            for phase in sorted(phases):
                lows=[]
                if phase<low:lows.append((0,low-phase))
                next_start=period-phase
                lows.append((next_start,next_start+low))
                accepted=initial_outcome(profile,flags,mailbox,tuple(lows))
                expected=unconditional or ((phase+first)%period<low and
                    low-(phase+first)%period>=threshold)
                assert accepted==expected,(name,hz,profile.row['mcu'],phase,first,threshold,accepted,expected)
                yes+=accepted;no+=not accepted
            assert yes and (unconditional or no)
            results.append(dict(reset=name,high_cycles=gap,first_pin_sample=first,
                uninterrupted_low_cycles_from_first_sample=threshold,
                executed_boundary_and_representative_phases=len(phases),accepted=yes,rejected_to_app_wdt_off=no,
                all_phase_partition_verified=True,startup_65ms_is_phase_rotation=True))
    return results


def specifications():
    rows=[]
    for mcu,maximum in [('atmega8l',8000000),('atmega16',16000000),('atmega88',20000000),
                        ('atmega168',20000000),('atmega328p',20000000)]:
        for hz in (3686400,7372800,maximum):
            rows.append((mcu,hz,True))
        rows.append((mcu,7372800,False))
    return rows


def main():
    if not __debug__:raise RuntimeError('Assertions must remain enabled')
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--avr-bin',required=True,type=Path)
    parser.add_argument('--output',type=Path,default=ROOT/'build/slow-zero-break/verification.json')
    parser.add_argument('--smoke',action='store_true')
    args=parser.parse_args()
    report=dict(status='INCOMPLETE',hardware_access=False,cpu_models_patched=False,
        sources_sha256={k:r['sha256'] for k,r in build.sources().items()},profiles=[],
        scope='Existing boot session and explicit EXTRF/mailbox entry; periodic zeros do not guarantee POR/BOR entry.',
        bounded_proof='64 real5-cycle WDR hold loops and64 stable UART idle loops before event-free peripheral-time skips; no CPU/register/PC repairs.',
        uart_stimulus='300baud zero produces30msLOW; an active boot receiver sees zero with FE because its stop sample occurs while LOW.',
        high_gaps_seconds=[1/300,.050,.100,.200],
        limitations=['No USB/driver scheduling, adapter DE behavior, analog bus or silicon qualification.',
          'HIGH gaps must remain comfortably below the boot watchdog timeout; OS/thread stalls are not bounded here.',
          'Every accepted pulse executes normal SPM17 RWW/buffer cleanup; no erase/write or flash changes are permitted.'])
    args.output.parent.mkdir(parents=True,exist_ok=True)
    def save():args.output.write_text(json.dumps(report,indent=2)+'\n')
    save();started=time.monotonic()
    states=('unselected','selected','parked','discovery-upper','discovery-presence','write-partial','write-bad-eop')
    specs=specifications()[:1] if args.smoke else specifications()
    for mcu,hz,de in specs:
        rate=115200 if hz in (3686400,7372800) else 250000
        row=build.assemble(args.avr_bin,mcu,de=de,enabled=True,led=('D',5),cpu_hz=hz,rate=rate,
                           folder=ROOT/'build/slow-zero-break'/f'{mcu}-{hz}-de{int(de)}')
        timing(hz);profile=v.Profile(row)
        result=dict(mcu=mcu,cpu_hz=hz,baud=rate,de=de,code_bytes=row['code_bytes'],code_sha256=row['code_sha256'],cases=[])
        for state in states:
            for gap in high_gaps(hz):
                m=prepare(profile,state);qualifications=[]
                for _ in range(2):qualifications.append(pulse(m,hz,gap))
                v.select(m);assert m.led_on
                result['cases'].append(dict(state=state,high_cycles=gap,pulses=2,
                    low_cycles=hz*3//100,qualification_cycles=qualifications,
                    no_tx_or_flash_write=True,select_after_series=True,status='PASS'))
        result['initial_reset_phases']=phase_sweep(profile,hz)
        result['status']='PASS_WITH_POR_PHASE_LIMITATION'
        report['profiles'].append(result);save()
        print('PASS slow zero',mcu,hz,'DE',de,flush=True)
    report.update(status='PASS_WITH_DOCUMENTED_ENTRY_LIMITATIONS',
        profiles_count=len(report['profiles']),session_cases=sum(len(r['cases']) for r in report['profiles']),
        actual_pulses=sum(c['pulses'] for r in report['profiles'] for c in r['cases']),
        phase_checks=sum(c['executed_boundary_and_representative_phases'] for r in report['profiles'] for c in r['initial_reset_phases']),
        elapsed_seconds=round(time.monotonic()-started,3))
    save();print(args.output)


if __name__=='__main__':main()
