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
    from mat_flasher.protocol import DEVICES,parse_clock
    parser.add_argument('--mcu',choices=DEVICES,default='atmega8l',help='Selected target MCU (default: atmega8l)')
    parser.add_argument('--clock',type=parse_clock,help='Selected clock in Hz (default: 7372800; 16000000 at 250000 baud)')
    parser.add_argument('command',choices=['find','probe','program','verify','validate'])
    parser.add_argument('--id',type=lambda x:int(x,16));parser.add_argument('--file',type=Path);parser.add_argument('--baud',type=int,default=115200)
    parser.add_argument('--reset-prompt',action='store_true');parser.add_argument('--uid');parser.add_argument('--yes-write',action='store_true');parser.add_argument('--output',type=Path)
    parser.add_argument('--transport',choices=('cntr440','serial'),default='cntr440',help='CNTR440 RS-485 or ordinary COM with BREAK')
    parser.add_argument('--port',help='COM port for --transport serial, e.g. COM3')
    args=parser.parse_args()
    from mat_flasher.protocol import load_image,validate_baud
    try:validate_baud(args.baud,args.mcu,args.clock)
    except ValueError as exc:parser.error(str(exc))
    if args.command in ('program','verify','validate') and not args.file:parser.error('--file is required')
    if args.command in ('program','verify','probe') and not args.id:parser.error('--id is required')
    if args.command=='program' and not args.yes_write:parser.error('program requires --yes-write')
    if args.command!='program' and args.yes_write:parser.error('--yes-write applies to program only')
    if args.transport=='serial' and args.command!='validate' and not args.port:parser.error('--transport serial requires --port COMn')
    if args.transport=='serial' and args.uid:parser.error('--uid applies to cntr440 only')
    if args.transport=='cntr440' and args.port:parser.error('--port applies to serial only')
    try:
        if args.command=='validate':print(f'Application valid: {len(load_image(args.file,args.mcu))} normalized bytes ({args.mcu})');return 0
        from mat_flasher.workflow import run
        result=run(args.command,args.id,args.file,args.baud,args.uid,threading.Event(),
            lambda stage,current,total:print(f'{stage}: {current}/{total}',file=sys.stderr,flush=True),
            lambda message:print(message,file=sys.stderr,flush=True),entry=(lambda:input('BREAK включён. Перезапустите питание/RESET платы, затем Enter: ')) if args.reset_prompt else None,mcu=args.mcu,transport=args.transport,port=args.port,cpu_hz=args.clock)
        if isinstance(result,dict) and 'flash' in result:
            data=result.pop('flash')
            if args.output:
                from mat_flasher.engine import durable_write
                durable_write(args.output,data)
            result['flash_bytes']=len(data)
        print(json.dumps(result,ensure_ascii=False,indent=2));return 0
    except Exception as exc:print(str(exc),file=sys.stderr);return 1

if __name__=='__main__':
    if sys.stdout:sys.stdout.reconfigure(encoding='utf-8')
    if sys.stderr:sys.stderr.reconfigure(encoding='utf-8')
    raise SystemExit(main())
