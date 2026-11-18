import argparse
import json
import sys
from pathlib import Path
import threading
from mat_flasher import __version__

def main():
    if len(sys.argv)==1:
        import ctypes
        ctypes.windll.kernel32.FreeConsole()
        from mat_flasher.gui import main as gui
        from mat_flasher.singleton import GUILease
        lease=GUILease()
        if not lease.acquire():return 0
        try:return gui()
        finally:lease.release()
    parser=argparse.ArgumentParser(description='MAT application flasher '+__version__+' (RS-485 / COM with BREAK)')
    from mat_flasher.protocol import DEVICES,parse_clock,parse_baud,baud_candidates
    parser.add_argument('--mcu',choices=DEVICES,default='atmega8l',help='Selected target MCU (default: atmega8l)')
    parser.add_argument('--clock',type=parse_clock,help='Selected clock in Hz (default: 7372800; 16000000 at 250000 baud)')
    parser.add_argument('command',choices=['find','probe','program','verify','validate'])
    parser.add_argument('--id',type=lambda x:int(x,16));parser.add_argument('--file',type=Path);parser.add_argument('--baud',type=parse_baud,default='auto',help='Auto (default) or a fixed UART baud rate')
    parser.add_argument('--reset-prompt',action='store_true');parser.add_argument('--uid',help=argparse.SUPPRESS);parser.add_argument('--yes-write',action='store_true');parser.add_argument('--output',type=Path)
    parser.add_argument('--transport',choices=('cntr440','serial'),default='serial',help=argparse.SUPPRESS)
    parser.add_argument('--port',help='COM port, e.g. COM3; auto searches all USB-COM adapters')
    parser.add_argument('--all-matching',action='store_true',help='Sequentially program/verify every discovered board matching --mcu and --clock; stop on the first error')
    parser.add_argument('--break-mode',choices=('auto','native','slow-zero'),action='append',help='BREAK: auto (default, protocol check before programming); explicit native or slow-zero overrides. Auto/slow-zero sends zeros at 600 baud; power-cycle or RESET the target after the stream starts')
    args=parser.parse_args()
    if args.break_mode and len(args.break_mode)!=1:parser.error('--break-mode may be specified only once')
    args.break_mode=(args.break_mode or ['auto'])[0]
    from mat_flasher.protocol import load_image,validate_baud
    try:baud_candidates(args.baud,args.mcu,args.clock)
    except ValueError as exc:parser.error(str(exc))
    if args.command in ('program','verify','validate') and not args.file:parser.error('--file is required')
    if args.all_matching:
        if args.command not in ('program','verify'):parser.error('--all-matching requires program or verify')
        if args.id is not None:parser.error('--id and --all-matching cannot be combined')
        if args.clock is None:parser.error('--all-matching requires an explicit --clock')
        if args.transport!='serial':parser.error('--all-matching requires a COM connection')
    if args.command in ('program','verify','probe') and args.id is None and not args.all_matching:parser.error('--id is required')
    if args.port=='auto' and args.command!='find' and not args.all_matching:
        parser.error('--port auto requires find or --all-matching; use a specific COM port for one board')
    if args.command=='program' and not args.yes_write:parser.error('program requires --yes-write')
    if args.command!='program' and args.yes_write:parser.error('--yes-write applies to program only')
    if args.transport=='serial' and args.command!='validate' and not args.port:parser.error('--port COMn is required')
    if args.transport=='serial' and args.uid:parser.error('--uid applies to cntr440 only')
    if args.transport=='cntr440' and args.port:parser.error('--port applies to serial only')
    from mat_flasher.workflow import validate_break_mode
    try:validate_break_mode(args.transport,args.break_mode)
    except ValueError as exc:parser.error(str(exc))
    try:
        if args.command=='validate':print(f'Application valid: {len(load_image(args.file,args.mcu))} normalized bytes ({args.mcu})');return 0
        if args.transport=='cntr440':print('--transport cntr440 is deprecated; it only selects a COM port by VID/PID/UID. Prefer --port COMn.',file=sys.stderr)
        from mat_flasher.workflow import run
        reset_prompt=('600-baud zeros are active. Power-cycle or RESET the board, then press Enter: '
                      if args.break_mode in ('auto','slow-zero') else 'BREAK is active. Power-cycle or RESET the board, then press Enter: ')
        progress=lambda stage,current,total:print(f'{stage}: {current}/{total}',file=sys.stderr,flush=True)
        log=lambda message:print(message,file=sys.stderr,flush=True)
        entry=(lambda:input(reset_prompt)) if args.reset_prompt else None
        if args.all_matching or args.port=='auto':
            from mat_flasher.fleet import Connections
            from mat_flasher.batch import matching_targets
            owner=Connections(threading.Event(),progress,log)
            options=dict(baud=args.baud,mcu=args.mcu,cpu_hz=args.clock,port=args.port,
                         break_mode=args.break_mode,entry=entry,image_path=args.file)
            # Reject invalid images before taking any COM connection.
            if args.all_matching:load_image(args.file,args.mcu)
            try:
                result=owner.execute('find',**options)
                if args.all_matching:
                    targets=matching_targets(result,args.mcu,args.clock)
                    log('Batch targets: '+', '.join(f"{t['port']} ID {t['id']} ({t['baud']} baud)" for t in targets))
                    result=owner.execute(args.command+'_all',**{**options,'entry':None,'targets':targets})
            finally:
                failed=sys.exc_info()[0] is not None
                try:owner.release()
                except Exception as cleanup:
                    if not failed:raise
                    log('COM cleanup: '+str(cleanup))
        else:
            result=run(args.command,args.id,args.file,args.baud,args.uid,threading.Event(),
                progress,log,entry=entry,mcu=args.mcu,transport=args.transport,port=args.port,
                cpu_hz=args.clock,break_mode=args.break_mode)
        if isinstance(result,dict) and 'flash' in result:
            data=result.pop('flash')
            if args.output:
                from mat_flasher.engine import durable_write
                durable_write(args.output,data)
            result['flash_bytes']=len(data)
        print(json.dumps(result,ensure_ascii=False,indent=2));return 0
    except KeyboardInterrupt:print('Cancelled.',file=sys.stderr);return 130
    except Exception as exc:print(str(exc),file=sys.stderr);return 1

if __name__=='__main__':
    if sys.stdout:sys.stdout.reconfigure(encoding='utf-8')
    if sys.stderr:sys.stderr.reconfigure(encoding='utf-8')
    raise SystemExit(main())
