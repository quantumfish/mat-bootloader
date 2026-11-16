#!/usr/bin/env python3
"""Read-only BREAK capability oracle from a known selected Guard24 session.

Tests MCU instructions, not Win32/USB response delivery. A lost negative ACK is
an explicit host-observation fixture; emitted MCU bytes are never removed.
Unknown pending WRITE state is deliberately demonstrated to be unsafe.
"""
import argparse
import json
from pathlib import Path
import time

import test_slow_zero_break as t
from test_wdt_models import ROOT,build,v,timing


def settle(m):
    targets={m.image.symbols[x] for x in ('getch','park_high')}
    # A128-byte packet at9600baud needs about1M CPU cycles at7.3728MHz.
    t.until(m,lambda:m.pc in targets and not m.rx and not m.scheduled_rx,limit=1000000)


def idle(m,hz,milliseconds):
    settle(m);label=m.pc;start=m.cycles
    t.step(m);t.until(m,lambda:m.pc==label)
    period=m.cycles-start
    t.loop_proof(m,label,period,False)
    duration=hz*milliseconds//1000
    t.quiet_advance(m,duration//period*period)


def transmit(m,data,wait_ms=0,hz=7372800):
    before=len(m.tx);m.feed(data);settle(m)
    if wait_ms:idle(m,hz,wait_ms)
    return bytes(m.tx[before:])


def candidate(m,hz,mode,works=True,second=False):
    if not works:
        idle(m,hz,30 if second else 55)
        return
    # Native initial/confirmation25ms, then5ms settle.
    # Slow-zero models30ms LOW and conservative100ms HIGH through release.
    low_ms=30 if mode=='slow-zero' else 25
    high_ms=100 if mode=='slow-zero' else 5
    end=m.break_signal(start=m.cycles,duration=hz*low_ms//1000)
    t.until(m,lambda:m.pc==m.image.symbols['break_wait_release'])
    t.loop_proof(m,m.image.symbols['break_wait_release'],5,True)
    t.quiet_advance(m,max(0,((end-m.cycles-25)//5)*5))
    t.until(m,lambda:m.cycles>=end and m.pc==m.image.symbols['select_start'])
    idle(m,hz,high_ms)


def guard(m,hz):
    # Actual transmitted byte, not a register/parser reset. Conservative50ms
    # drain plus5ms settling budget; host must drain before candidateBREAK.
    assert transmit(m,b'\0')==b''
    idle(m,hz,55)


def exact_read(m,profile):
    expected=bytes(m.flash[profile.boot:]);before=len(m.spm_actions)
    received=bytearray()
    for address in range(profile.boot,profile.flash,64):
        size=min(64,profile.flash-address)
        payload=bytes(m.flash[address:address+size])
        packet=bytes([3,address&255,address>>8,size,32])
        v.exchange(m,packet,b'\x20'+payload+b'\x2e')
        received.extend(payload)
    assert bytes(received)==expected and len(m.spm_actions)==before
    return build.sha(received)


def run_oracle(profile,mode,works,lose_ack=False):
    m=profile.ready();v.select(m)
    v.exchange(m,b'\x30\x20',b'\x20\x2e')
    start=m.cycles;feed=m.last_wdr;original=bytes(m.flash)
    candidate(m,profile.row['cpu_hz'],mode,works)
    actual=transmit(m,b'\x30\x20',35,profile.row['cpu_hz'])
    negative_end=m.cycles
    assert actual==(b'' if works else b'\x20\x2e')
    assert negative_end-feed<profile.row['cpu_hz']//5,'Negative probe could cross WDT ambiguity budget'
    if actual and not lose_ack:
        assert bytes(m.flash)==original and not m.spm_actions
        return dict(result='UNSUPPORTED',negative_actual=actual.hex(),negative_ms=(negative_end-start)*1000/profile.row['cpu_hz'])
    guard(m,profile.row['cpu_hz'])
    if not works:assert m.pc==m.image.symbols['park_high'] and not m.io[0x0a]&16
    guard_end=m.cycles
    candidate(m,profile.row['cpu_hz'],mode,works,second=True)
    if not works:
        assert transmit(m,m.image.token+b'\x30\x20',35,profile.row['cpu_hz'])==b''
        assert m.pc==m.image.symbols['park_high']
        result='REJECTED_LOST_ACK'
        boot_hash=None
    else:
        v.select(m)
        # Native full handshake must fit200ms from fresh acknowledged SYNC.
        # Slow qualification is measured per fresh-input stage because each
        # release itself may take130ms and also services the watchdog.
        if mode=='native':assert m.cycles-start<profile.row['cpu_hz']//5
        assert m.cycles-guard_end<profile.row['cpu_hz']//5
        result='SUPPORTED';boot_hash=exact_read(m,profile)
    assert bytes(m.flash)==original and not m.spm_actions
    assert all(event[1]==17 for event in m.spm_events),'Only RWW/buffer cleanup is allowed'
    return dict(result=result,negative_actual=actual.hex(),host_negative_lost=lose_ack,
                negative_ms=(negative_end-start)*1000/profile.row['cpu_hz'],boot_read_sha256=boot_hash)


def unknown_write_counterexample(profile):
    m=profile.ready();v.select(m);original=bytes(m.flash)
    m.feed(bytes([2,0,0,profile.page])+bytes(profile.page-1));settle(m)
    assert not m.spm_actions
    v.exchange(m,b'\x30\x20',b'\x20\x2e')
    assert bytes(m.flash)!=original and m.spm_actions==[(3,0),(5,0)]
    return dict(status='EXPECTED_UNSAFE_COUNTEREXAMPLE',missing_payload_bytes=1,
                sync_became_last_payload_byte_and_eop=True,erase_write_observed=True)


def other_node(profile):
    # A prior common working BREAK+addressed SELECT leaves all other IDs PARK.
    m=profile.ready();wrong=bytearray(m.image.token);wrong[0]^=1
    v.park(m,bytes(wrong)+b'\x30\x20')
    initial=bytes(m.flash);before=len(m.tx)
    candidate(m,profile.row['cpu_hz'],'native',False)
    assert transmit(m,b'\x30\x20')==b''
    guard(m,profile.row['cpu_hz']);candidate(m,profile.row['cpu_hz'],'native',False,True)
    assert transmit(m,bytes(wrong)+b'\x30\x20')==b''
    assert len(m.tx)==before and bytes(m.flash)==initial and not m.spm_actions
    # A freshly unselected node gets only3 IDbytes from probe+guard, also safe.
    m=profile.ready();before=len(m.tx)
    assert transmit(m,b'\x30\x20\x00')==b''
    assert len(m.tx)==before and not m.spm_actions
    return dict(known_parked_other_node_silent=True,unselected_probe_and_guard_silent=True)


def identities():
    def crc_id(target):
        return next(identity for identity in range(2,0xfffffe,256)
                    if build.crc8(identity.to_bytes(3,'little'))==target)
    return (1,0xfffffe,0x010012,0x002030,0x010000,0x120003,crc_id(64),crc_id(128))


def main():
    if not __debug__:raise RuntimeError('Assertions must remain enabled')
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--avr-bin',type=Path,required=True)
    p.add_argument('--output',type=Path,default=ROOT/'build/break-oracle/verification.json')
    args=p.parse_args();args.output.parent.mkdir(parents=True,exist_ok=True)
    report=dict(status='INCOMPLETE',hardware_access=False,production_modified=False,profiles=[],id_guards=[],
        required_preconditions=['Known boot image and a fresh acknowledged selected SYNC.',
          'Other nodes PARK after a previous working common BREAK and addressed SELECT; arbitrary pending WRITE states are forbidden.',
          'Transmit guard00 and drain it before the second candidate BREAK.',
          'Silence alone never qualifies: second candidate BREAK, positive SELECT ACK and exact boot READ are mandatory.',
          'Native decision handshake bounded below200ms from fresh baseline ACK; partial/extra bytes and deadline misses fail closed.'],
        uart='SYNC3020; native firstLOW25ms/release5ms, noACK35ms, guard00/drain<=50ms+settle5ms, secondLOW25ms/release5ms, SELECT(ID24+CRC+3020).',
        limitations=['Bounded instruction/peripheral model; no OS/driver/analog qualification.',
          'Counterexamples intentionally execute model WRITE to prove an unsafe precondition; no hardware is opened.',
          'ID independence of guard comes from selected opcode00 taking bad_command/PARK before any ID comparison; adversarial ID cases exercise boundaries.'])
    def save():args.output.write_text(json.dumps(report,indent=2)+'\n')
    save();started=time.monotonic()
    for mcu in ('atmega8l','atmega16','atmega88','atmega168','atmega328p'):
        for de in (True,False):
            for rate in (115200,9600):
                row=build.assemble(args.avr_bin,mcu,de=de,rate=rate,led=('D',5),
                    folder=ROOT/'build/break-oracle'/f'{mcu}-de{int(de)}-{rate}')
                timing(row['cpu_hz']);profile=v.Profile(row)
                entry=dict(mcu=mcu,de=de,baud=rate,code_sha256=row['code_sha256'],cases=[])
                for mode,works,lost in [('native',True,False),('native',False,False),
                                        ('native',False,True),('slow-zero',True,False)]:
                    entry['cases'].append(dict(mode=mode,works=works,lost_ack=lost,
                                              **run_oracle(profile,mode,works,lost)))
                entry['other_nodes']=other_node(profile)
                entry['unknown_write']=unknown_write_counterexample(profile)
                report['profiles'].append(entry);save()
                print('PASS oracle',mcu,'DE',de,rate,flush=True)
            for identity in identities():
                row=build.assemble(args.avr_bin,mcu,de=de,led=('D',5),identity=identity,
                    folder=ROOT/'build/break-oracle'/f'{mcu}-de{int(de)}-id{identity:06x}')
                timing(row['cpu_hz']);profile=v.Profile(row)
                result=run_oracle(profile,'native',False,True)
                assert result['result']=='REJECTED_LOST_ACK'
                report['id_guards'].append(dict(mcu=mcu,de=de,identity=f'{identity:06X}',status='PASS'))
            save()
    report.update(status='PASS_WITH_REQUIRED_PRECONDITIONS',profiles_count=len(report['profiles']),
                  oracle_cases=sum(len(row['cases']) for row in report['profiles']),
                  adversarial_id_guard_cases=len(report['id_guards']),elapsed_seconds=round(time.monotonic()-started,3))
    save();print(args.output)


if __name__=='__main__':main()
