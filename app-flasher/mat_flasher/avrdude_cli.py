"""Documented AVRDUDE argument subset for Guard24, never an ISP/STK emulator."""
import argparse
from dataclasses import dataclass
import os
from pathlib import Path
import re
import sys
import threading

from . import __version__
from .engine import Session,discover
from .profile import ProfileInspector
from .protocol import device,validate_baud,validate_image,resolve_clock
from .transport import HardwareLease,SerialTransport,Cancelled,validate_port
from .workflow import prepare_transport,job_root,transport_label,validate_break_mode

PARTS={}
for canonical,aliases in {
    'atmega8':('m8','atmega8'),
    'atmega8l':('m8l','atmega8l'),
    'atmega16':('m16','atmega16'),
    'atmega16l':('m16l','atmega16l'),
    'atmega16a':('m16a','atmega16a'),
    'atmega88':('m88','atmega88'),
    'atmega88p':('m88p','m88pa','atmega88p','atmega88pa'),
    'atmega168':('m168','atmega168'),
    'atmega168p':('m168p','m168pa','atmega168p','atmega168pa'),
    'atmega328':('m328','atmega328'),
    'atmega328p':('m328p','atmega328p'),
    'atmega328pb':('m328pb','atmega328pb'),
}.items():
    for alias in aliases:PARTS[alias]=canonical

class VerifyMismatch(RuntimeError):pass

@dataclass
class MemoryOperation:
    operation:str
    path:str
    format:str
    data:bytes|None=None
    addresses:tuple=()

def memory_operation(value):
    fields=value.split(':',2)
    if fields[0]=='eeprom':
        raise ValueError('Guard24 has no EEPROM read/write/verify command; INFO is only a snapshot of EEPROM[0]. Use AVRDUDE with an ISP programmer for EEPROM.')
    if len(fields)!=3 or fields[0]!='flash' or fields[1] not in ('w','r','v'):
        raise ValueError('-U requires flash:w|r|v:filename[:i|r|a]; other memories are unsupported')
    operation,path=fields[1:]
    fmt='r' if operation=='r' else 'a'
    # Split the final format suffix, retaining C:\\... and colons in the path.
    if ':' in path and len(path.rsplit(':',1)[1])==1:
        path,fmt=path.rsplit(':',1)
    if not path or fmt not in ('i','r','a'):
        raise ValueError('Supported -U formats: i (Intel HEX), r (raw), a (input auto/output raw)')
    if '\0' in path:raise ValueError('Invalid filename')
    return MemoryOperation(operation,path,fmt)

def decode_input(raw,fmt,limit):
    """Return only specified addresses; verify may include the protected boot area."""
    if fmt=='a':fmt='i' if re.match(br'(?:\xef\xbb\xbf)?[ \r\n\t]*:[0-9a-fA-F]{8}',raw) else 'r'
    if fmt=='r':
        if not raw or len(raw)>limit:raise ValueError('Raw input is empty or exceeds the selected memory region')
        return bytes(raw),tuple(range(len(raw)))
    image=bytearray(b'\xff'*limit);seen=set();base=0;eof=False
    for line in raw.decode('utf-8-sig').splitlines():
        if not line.strip():continue
        if eof or not line.startswith(':'):raise ValueError('Malformed Intel HEX or data after EOF')
        try:record=bytes.fromhex(line[1:])
        except ValueError as exc:raise ValueError('Invalid Intel HEX digits') from exc
        if len(record)<5 or len(record)!=record[0]+5 or sum(record)&255:
            raise ValueError('Intel HEX length/checksum error')
        address=int.from_bytes(record[1:3],'big');kind=record[3];data=record[4:-1]
        if kind==0:
            at=base+address
            if at+len(data)>limit:raise ValueError('Input addresses protected boot or memory outside the selected region')
            for offset,value in enumerate(data):
                if at+offset in seen:raise ValueError('Overlapping Intel HEX records')
                seen.add(at+offset);image[at+offset]=value
        elif kind in (2,4):
            if address or len(data)!=2:raise ValueError('Invalid Intel HEX base record')
            base=int.from_bytes(data,'big')<<(4 if kind==2 else 16)
        elif kind==1:
            if address or data:raise ValueError('Invalid Intel HEX EOF')
            eof=True
        else:raise ValueError('Unsupported Intel HEX record type')
    if not eof or not seen:raise ValueError('Intel HEX needs data and EOF')
    return bytes(image),tuple(sorted(seen))

def encode_hex(data):
    records=[]
    for address in range(0,len(data),16):
        part=data[address:address+16];record=bytes((len(part),address>>8,address&255,0))+part
        records.append(':'+(record+bytes((-sum(record)&255,))).hex().upper())
    return ('\n'.join(records)+'\n:00000001FF\n').encode('ascii')

def parser():
    result=argparse.ArgumentParser(prog='MAT_Guard24_avrdude_x64',allow_abbrev=False,
        description='Guard24 console '+__version__+'; AVRDUDE argument subset, application Flash only.',
        epilog='Guard24 has no EEPROM read/write commands and does not read ISP signatures or fuses. -c arduino is a Guard24 alias, not STK500. See AVRDUDE_COMPAT.md.')
    result.add_argument('--version',action='version',version='MAT Guard24 '+__version__)
    result.add_argument('-p',metavar='PART',required=True)
    result.add_argument('-c',default='matguard24',choices=('matguard24','arduino'),help='arduino defaults to DTR reset on ordinary COM')
    result.add_argument('-P',metavar='COMn',required=True,help='Selected COM port, e.g. COM3')
    result.add_argument('-b',type=int,default=115200,metavar='BAUD')
    result.add_argument('-U',action='append',default=[],metavar='flash:OP:FILE:FORMAT')
    result.add_argument('-x',action='append',default=[],metavar='KEY=VALUE',help='id=HEX, clock=HZ (Arduino L suffix accepted), reset=dtr|none|prompt, break=auto|native|slow-zero (default auto checks actual behavior before programming; auto/slow-zero supports power-cycle or RESET after the 600-baud stream starts), backup=full|none')
    result.add_argument('-C',action='append',default=[],metavar='CONFIG',help='Arduino compatibility placeholder; config is NOT read')
    result.add_argument('-D',action='store_true',help='No chip erase (always true); bootloader erases written application pages')
    result.add_argument('-A',action='store_true',help='Keep all FF bytes (always true for full Flash reads and application replacement)')
    result.add_argument('-n',action='store_true',help='Read-only: validate requested writes and probe, never send WRITE')
    result.add_argument('-v',action='count',default=0,help='Verbose diagnostics on stderr')
    result.add_argument('-q',action='count',default=0,help='Reduce stderr diagnostics')
    for flag,message in (('-V','Verification cannot be disabled'),('-F','ISP signature override is unsupported'),('-e','Chip erase is unsupported')):
        result.add_argument(flag,action='store_true',help=message+' (rejected)')
    return result

def prepare(arguments,stdin=None):
    """All options and every input are validated before enumeration/open/reset."""
    for flag,message in (('V','-V cannot disable mandatory verification'),('F','-F cannot override a Guard24 profile'),('e','-e chip erase is not supported')):
        if getattr(arguments,flag):raise ValueError(message)
    name=PARTS.get(arguments.p.lower())
    if name is None:raise ValueError('Unsupported part: '+arguments.p)
    arguments.target=device(name)
    extras={}
    for option in arguments.x:
        if '=' not in option:raise ValueError('-x requires KEY=VALUE')
        key,value=option.split('=',1)
        if key not in ('id','clock','reset','break','transport','uid','backup') or not value or key in extras:
            raise ValueError('Unknown, empty or duplicate -x option: '+key)
        extras[key]=value
    arguments.cpu_hz=resolve_clock(extras.get('clock'),arguments.b,arguments.target)
    validate_baud(arguments.b,arguments.target,arguments.cpu_hz)
    arguments.identity=None
    if 'id' in extras:
        if not re.fullmatch(r'(?:0x)?[0-9a-fA-F]{1,6}',extras['id']):raise ValueError('id must be 1..6 hexadecimal digits')
        arguments.identity=int(extras['id'],16)
        if not 1<=arguments.identity<=0xfffffe:raise ValueError('id must be 000001..FFFFFE')
    arguments.transport=extras.get('transport','cntr440' if arguments.P.lower()=='cntr440' else 'serial')
    arguments.uid=extras.get('uid');arguments.port=None
    if arguments.transport=='serial':
        arguments.port=validate_port(arguments.P.upper())
        if arguments.uid:raise ValueError('uid applies only to cntr440')
    elif arguments.transport=='cntr440':
        if arguments.P.lower()!='cntr440':raise ValueError('CNTR440 selection requires -P cntr440; optional -x uid=...')
    else:raise ValueError('transport must be serial or cntr440')
    arguments.break_mode=extras.get('break','auto')
    validate_break_mode(arguments.transport,arguments.break_mode)
    arguments.reset=extras.get('reset','dtr' if arguments.c=='arduino' else 'none')
    if arguments.reset not in ('dtr','none','prompt'):raise ValueError('reset must be dtr, none or prompt')
    arguments.retain_backup=extras.get('backup','full')=='full'
    if extras.get('backup','full') not in ('full','none'):raise ValueError('backup must be full or none')
    arguments.operations=[memory_operation(value) for value in arguments.U]
    outputs={}
    for op in arguments.operations:
        # All input bytes are intentionally frozen before opening hardware.
        # Reject a later input depending on an earlier output, rather than
        # accidentally verifying the old file or introducing late unsafe input.
        key='-' if op.path=='-' else os.path.normcase(str(Path(op.path).resolve()))
        alias=key in outputs
        if not alias and op.path!='-' and Path(op.path).exists():
            alias=any(path!='-' and Path(path).exists() and os.path.samefile(path,op.path)
                      for path in outputs.values())
        if op.operation=='r':
            if alias:raise ValueError('Each read output path may be specified only once')
            outputs[key]=op.path
        elif op.path!='-' and alias:
            raise ValueError('A read output cannot be reused as a later -U input in one invocation; run a second command')
    if arguments.reset=='prompt' and any(op.path=='-' and op.operation!='r' for op in arguments.operations):
        raise ValueError('Reset prompt cannot share stdin with an input image')
    for op in arguments.operations:
        if op.operation=='r':
            if op.path!='-':
                path=Path(op.path)
                if not path.parent.is_dir() or path.is_dir():raise ValueError('Read output directory is missing or output is a directory')
            continue
        if op.path=='-':
            if stdin is None:stdin=sys.stdin.buffer
            raw=stdin.read(131073)
        else:
            path=Path(op.path)
            if not path.is_file() or path.stat().st_size>131072:raise ValueError('Input is not a bounded ordinary file: '+op.path)
            raw=path.read_bytes()
        if len(raw)>131072:raise ValueError('Input exceeds 131072 bytes')
        limit=arguments.target.app_size if op.operation=='w' else arguments.target.flash_size
        op.data,op.addresses=decode_input(raw,op.format,limit)
        if op.operation=='w':
            if 0 not in op.addresses or 1 not in op.addresses:raise ValueError('Application write needs a reset vector')
            op.data=validate_image(op.data+b'\xff'*(limit-len(op.data)),arguments.target)
    return arguments

def execute(args,stdout=None,stderr=None,prompt=None):
    stdout=stdout if stdout is not None else sys.stdout.buffer
    stderr=stderr if stderr is not None else sys.stderr
    def log(message,always=False):
        if always or not args.q:print('guard24: '+message,file=stderr,flush=True)
    def progress(stage,current,total):
        if args.v and not args.q:log(f'{stage}: {current}/{total}')
    for config in args.C:log('-C is accepted for Arduino compatibility; configuration is not read: '+config,True)
    log(f'Selected {args.target.label}, clock {args.cpu_hz} Hz; Guard24 cannot measure the ISP signature or board clock.')
    if args.c=='arduino':log('-c arduino uses Guard24, not STK500.')
    validate_break_mode(args.transport,args.break_mode)
    if args.transport=='cntr440':log('-P cntr440 is deprecated; it only selects a COM port by VID/PID/UID. Prefer -P COMn.',True)
    adapter,_=prepare_transport(args.transport,args.port,args.uid,break_mode=args.break_mode)
    inspect=ProfileInspector(args.target,args.cpu_hz)
    log(f'{transport_label(adapter)}, {args.b} baud, reset={args.reset}, break={args.break_mode}')
    with HardwareLease(),SerialTransport(adapter['port'],args.b,threading.Event(),break_mode=args.break_mode) as io:
        io.set_break(True)
        if args.reset=='dtr':io.reset_dtr();io.pause(1.0 if io.break_mode=='slow-zero' else .100)
        elif args.reset=='prompt':
            log('600-baud zero stream active. Power-cycle or RESET the target, then press Enter; keep the USB adapter powered.'
                if args.break_mode in ('auto','slow-zero') else 'BREAK held. Reset/power-cycle the target, then press Enter.',True)
            if prompt is not None:prompt()
            elif not sys.stdin.readline():raise RuntimeError('reset=prompt received EOF before confirmation')
            io.pause(1.0 if io.break_mode=='slow-zero' else .100)
        identity=args.identity
        if identity is None:
            identities=discover(io,progress=progress)
            io.set_break(True)
            if len(identities)!=1:
                raise RuntimeError('Expected exactly one Guard24 ID; found '+str(len(identities))+': '+', '.join(f'{value:06X}' for value in identities)+'. Select -x id=HEX.')
            identity=identities[0]
        session=Session(io,identity,args.b,inspect,mcu=args.target,log=log)
        flash=None
        # WRITE already performs two complete reads and exact profile checking.
        # Avoid an extra full read, particularly costly on 32 KiB at 9600 baud.
        if not args.operations or args.operations[0].operation!='w' or args.n:
            info,flash=session.probe(progress)
            log(f'ID {identity:06X}; exact boot profile verified; INFO={info["address"]}')
        else:log(f'ID {identity:06X}; starting checked application programming')
        for operation in args.operations:
            if operation.operation=='w':
                if args.n:
                    log('Read-only -n: validated application; WRITE skipped.',True)
                    continue
                session=Session(io,identity,args.b,inspect,mcu=args.target,log=log)
                job,report=session.flash(operation.data,job_root(),operation.path,progress,keep_boot=True,
                    transport_metadata={**adapter,'baud':args.b,'cpu_hz':args.cpu_hz,'break_mode':args.break_mode},retain_backup=args.retain_backup)
                log(f'Application programmed and verified ({report["pages_verified"]} pages); job: {job}')
                # All later operations re-read the actual device, not the input file.
                flash=None
            else:
                if flash is None:info,flash=session.probe(progress)
                if operation.operation=='v':
                    for at in operation.addresses:
                        if flash[at]!=operation.data[at]:
                            raise VerifyMismatch(f'Flash verify mismatch at 0x{at:04X}: device={flash[at]:02X}, file={operation.data[at]:02X}')
                    log(f'Flash verified: {len(operation.addresses)} supplied bytes')
                else:
                    output=encode_hex(flash) if operation.format=='i' else flash
                    if operation.path=='-':stdout.write(output);stdout.flush()
                    else:Path(operation.path).write_bytes(output)
                    log(f'Read complete Flash: {len(flash)} bytes')
        # A finite console invocation releases BREAK when COM closes, then WDT
        # starts the application. GUI maintenance has its independent hold policy.
    return 0

def main(argv=None):
    try:
        args=parser().parse_args(argv)
        try:prepare(args)
        except (ValueError,OSError,UnicodeError) as exc:
            print('guard24: preflight: '+str(exc),file=sys.stderr);return 2
        try:return execute(args)
        except VerifyMismatch as exc:print('guard24: '+str(exc),file=sys.stderr);return 3
        except Cancelled as exc:print('guard24: '+str(exc),file=sys.stderr);return 4
        except (OSError,RuntimeError,ValueError) as exc:print('guard24: '+str(exc),file=sys.stderr);return 1
    except KeyboardInterrupt:
        print('guard24: interrupted; a started page write may have completed',file=sys.stderr);return 130
