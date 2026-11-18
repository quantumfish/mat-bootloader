"""Own several COM connections in the same GUI hardware worker."""
from .maintenance import Connection
from .transport import serial_ports,Cancelled


class Connections:
    def __init__(self,cancel,progress,log,notify=lambda *a:None):
        self.cancel=cancel;self.progress=progress;self.log=log;self.notify=notify
        self.connections={};self.active=None;self.blinker=self
    @property
    def connected(self):return any(c.connected for c in self.connections.values())
    def _notify(self,*event):
        if event[0]=='connection':self.notify('connection',self.connected)
    def _get(self,port):
        if port not in self.connections:
            self.connections[port]=Connection(self.cancel,self.progress,self.log,self._notify)
        return self.connections[port]
    def tick(self):
        if self.active and self.connections[self.active].connected:
            self.connections[self.active].blinker.tick()
    def hold(self):
        self.active=None
        for c in self.connections.values():
            if c.connected:c.hold()
    def release(self):
        self.active=None;error=None
        for c in self.connections.values():
            try:c.release()
            except Exception as exc:error=error or exc
        self.notify('connection',self.connected)
        if error:raise error
    def execute(self,operation,**args):
        try:return self._execute(operation,**args)
        except Cancelled:
            try:self.release()
            except Exception as exc:self.log('COM cleanup: '+str(exc))
            raise
    def _execute(self,operation,**args):
        if operation=='release':return self.release()
        if operation in ('program_all','verify_all'):
            from .batch import execute_batch
            return execute_batch(self,operation,args)
        port=args.pop('board_port',None) or args.get('port')
        if operation=='find' and args.get('port')=='auto':
            if args.get('reset_dtr'):raise ValueError('Choose a specific COM port for DTR reset')
            self.hold()
            ports=[p['port'] for p in serial_ports() if p.get('usb')]
            for stale,c in self.connections.items():
                if stale not in ports:c.release()
            ready=[];new=False
            for name in ports:
                if self.cancel.is_set():raise Cancelled('Search cancelled')
                c=self._get(name);was_connected=c.connected
                try:
                    if not was_connected:
                        c.open(args.get('baud','auto'),mcu=args.get('mcu','atmega8l'),
                               cpu_hz=args.get('cpu_hz'),port=name,break_mode=args.get('break_mode','auto'))
                    ready.append(name);new=new or not was_connected
                except Cancelled:raise
                except Exception as exc:self.log(f'{name}: {exc}')
            if not ready:return []
            # Every opened adapter is already holding BREAK before the single
            # power/reset prompt. No reset is sent to another adapter implicitly.
            if new and args.get('entry'):
                try:
                    if args.get('entry_guarded'):
                        def check_entry():
                            for name in ready:self.connections[name].io.check_cancel()
                        args['entry'](check_entry)
                    else:args['entry']()
                    for name in ready:self.connections[name].io.pause(1.)
                except BaseException:
                    self.release();raise
            found=[]
            for name in ready:
                if self.cancel.is_set():raise Cancelled('Search cancelled')
                c=self.connections[name]
                options={**args,'port':name,'entry':None,'reset_dtr':False,
                         'mcu':c.device.name,'cpu_hz':c.cpu_hz}
                try:
                    nodes=c.execute('find',**options)
                    for node in nodes:node['port']=name
                    found.extend(nodes)
                    if not nodes:c.release()
                except Cancelled:raise
                except Exception as exc:
                    self.log(f'{name}: {exc}')
                    try:c.release()
                    except Exception as cleanup:self.log(f'{name}: COM cleanup: {cleanup}')
            self.notify('connection',self.connected)
            return found
        if port=='auto' or not port:raise ValueError('Select a detected board and its COM port')
        if operation in ('select','program','verify'):
            self.hold()
            if port not in self.connections or not self.connections[port].connected:
                raise ValueError('Find this board again before using it')
        c=self._get(port)
        result=c.execute(operation,**{**args,'port':port})
        if operation=='find':
            for node in result:node['port']=port
        elif operation=='select':
            result['port']=port;self.active=port if result.get('selection_matches',True) else None
        elif operation in ('program','verify'):self.active=port
        return result
