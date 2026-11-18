"""One selected guard24-r2 node, full backup and app-only page programming."""
import hashlib
import json
import os
from pathlib import Path
import time
import uuid
from .protocol import device,token,range_packet,read_packet,write_packet,info_packet,validate_image

class ProtocolError(RuntimeError):pass
class DiscoveryReplyError(ProtocolError):pass

def break_metadata(transport):
    """Current selection evidence; protocol-only test transports may omit it."""
    method=getattr(transport,'break_metadata',None)
    if callable(method):
        value=method()
        if isinstance(value,dict):return value
    return {}

def durable_write(path,data):
    with Path(path).open('xb') as file:
        file.write(data);file.flush();os.fsync(file.fileno())

class Session:
    def __init__(self,transport,identity,baud,inspect,clock=time.monotonic,mcu='atmega8l',log=lambda message:None):
        self.io=transport;self.identity=identity;self.baud=baud;self.inspect=inspect;self.clock=clock
        self.device=device(mcu);self.log=log
        self.last=None;self.poisoned=False;self.held=False;self.hold_started=0
        self.write_attempts=0;self.pages_written=0
    def hold(self):
        self.io.set_break(True);self.held=True;self.hold_started=self.clock();self.last=None
    def select(self):
        self.io.check_cancel()
        if not self.held:self.hold()
        self.io.pause(max(0,.025-(self.clock()-self.hold_started)))
        self.io.set_break(False);self.held=False;self.io.pause(.005);self.io.purge()
        self.poisoned=False;self.last=self.clock()
        self.exchange(token(self.identity)+b'\x30\x20',2)
    def exchange(self,request,count,writing=False):
        if self.poisoned:raise ProtocolError('Session invalid. Writes are not retried automatically.')
        try:
            if writing and self.auto_break_pending():
                raise ProtocolError('Automatic BREAK is not yet confirmed; WRITE is blocked.')
            self.io.check_cancel();now=self.clock()
            if self.last is None or now-self.last>.2:raise ProtocolError('Session idle exceeded 200 ms; writing was not started or continued.')
            self.io.check_clean()
            if self.clock()-now>.2:raise ProtocolError('Driver delay before command')
            start=self.clock()
            if writing:self.write_attempts+=1
            self.io.write(request)
            reply=self.io.read(count,.5)
            received_at=self.clock()
            if len(reply)!=count:
                command=(f'SELECT ID {self.identity:06X}' if len(request)==6 else
                         f'READ 0x{int.from_bytes(request[1:3],"little"):04X}' if request[:1]==b'\x03' else
                         'WRITE' if writing else 'UART command')
                raise ProtocolError(f'{command} at {self.baud} baud: received {len(reply)}/{count} bytes '
                                    f'in {(received_at-start)*1000:.0f} ms. Check the connection and repeat discovery.')
            if received_at-start>.5:raise ProtocolError('Command exceeded 500 ms')
            if len(reply)!=count or reply[:1]!=b'\x20' or reply[-1:]!=b'\x2e':raise ProtocolError(f'Incomplete or invalid reply: {reply[:20].hex()} ({len(reply)}/{count})')
            self.io.check_clean()
            if self.clock()-start>.5:raise ProtocolError('Command exceeded 500 ms')
            self.last=received_at;return reply[1:-1]
        except BaseException:
            self.poisoned=True;raise
    def auto_break_pending(self):
        return (getattr(self.io,'requested_break_mode',None)=='auto' and
                getattr(self.io,'break_qualification',None) is None)
    def qualify_break(self,known_boot,progress=lambda *args:None):
        """Read-only behavioral probe after genuine bootstrap and exact profile.

        Other nodes are in ID/PARK. The zero guard parks a selected target:
        a lost SYNC reply must not turn SELECT bytes into WRITE arguments.
        """
        if not self.auto_break_pending():return
        try:
            if self.io.break_mode!='slow-zero':
                raise ProtocolError('Automatic qualification requires initial slow-zero hold.')
            progress('Checking BREAK',0,1)
            self.select()
            if self.read_boot()!=known_boot:
                raise ProtocolError('Bootloader changed before BREAK qualification.')
            started=self.last
            if self.clock()-started>.200:
                raise ProtocolError('Idle before BREAK qualification exceeded 200 ms; WRITE is blocked.')
            # This is a complete read-only transaction (two BREAKs, guard byte
            # and SELECT), not an inter-command idle gap. Use the same 500-ms
            # ceiling as exchange(), including Windows/USB scheduling time.
            # The loader watchdog is configured for 1 s. The 200-ms idle and
            # continuous-hold gap checks remain independent and unchanged.
            def remaining():
                self.io.check_cancel()
                value=.500-(self.clock()-started)
                if value<=0:
                    raise ProtocolError('BREAK qualification exceeded 500 ms; WRITE is blocked.')
                return value
            def reply_timeout(request_bytes):
                # WriteFile may return before the request leaves the adapter.
                # Include both directions at 8N1 plus USB/polling allowance.
                return min(.050+(request_bytes+2)*10/self.baud,remaining())
            remaining();self.io.configure_break_mode('native');remaining()
            self.io.check_clean();remaining()
            self.io.set_break(True);self.held=True;remaining()
            self.io.pause(.025);remaining()
            self.io.set_break(False);self.held=False;remaining()
            self.io.pause(.005);remaining()
            self.io.check_clean();remaining()
            self.io.write(b'\x30\x20',timeout=min(.050,remaining()));remaining()
            reply=self.io.read(2,reply_timeout(2));remaining()
            self.io.check_clean();remaining()
            if reply not in (b'',b'\x20\x2e'):
                raise ProtocolError('Unexpected reply during BREAK qualification: '+reply.hex())
            native=not reply
            # Ignored native + lost ACK: zero is bad_command -> PARK. Genuine
            # native: SYNC consumed two ID bytes; zero is only the third byte.
            # Both cases need a real second BREAK before the next SELECT.
            self.io.write(b'\x00',timeout=min(.050,remaining()));remaining()
            self.io.drain_output(timeout=min(.050,remaining()));remaining()
            self.io.pause(max(.005,10/self.baud));remaining()
            self.io.check_clean();remaining()
            if not native:
                self.io.configure_break_mode('slow-zero');remaining()
            self.io.set_break(True);self.held=True;remaining()
            first_phase_elapsed=self.clock()-started
            if not native:
                # Positive ACK already proved native ineffective. Starting the
                # known slow hold supplies a new bounded phase; do not count
                # its 80-ms drain against the native silence proof deadline.
                started=self.clock()
            self.io.pause(.025);remaining()
            self.io.set_break(False);self.held=False;remaining()
            self.io.pause(.005);remaining()
            # No purge: delayed replies and line noise must remain observable.
            self.io.check_clean();remaining()
            self.io.write(token(self.identity)+b'\x30\x20',timeout=min(.050,remaining()));remaining()
            selected=self.io.read(2,reply_timeout(6));received_at=self.clock();remaining()
            self.io.check_clean();remaining()
            if selected!=b'\x20\x2e':
                raise ProtocolError('BREAK unconfirmed: SELECT after the guard zero failed.')
            proof_elapsed=self.clock()-started;self.last=received_at
            # At 4800 baud a full 512-byte boot read exceeds 500 ms. Ordinary
            # bounded READ chunks independently refresh the active session.
            if self.read_boot()!=known_boot:
                raise ProtocolError('Bootloader mismatch after BREAK qualification; WRITE is blocked.')
            self.hold()
            evidence={'method':'sync-zero-park-select-v1','status':'confirmed',
                      'native_response':'silent' if native else '202e',
                      'resolved_mode':self.io.break_mode,'id':f'{self.identity:06X}',
                      'boot_sha256':hashlib.sha256(known_boot).hexdigest(),
                      'proof_elapsed_ms':round(proof_elapsed*1000,3),
                      'proof_limit_ms':500,
                      'native_phase_elapsed_ms':round(first_phase_elapsed*1000,3),
                      'total_elapsed_ms':round((proof_elapsed+(0 if native else first_phase_elapsed))*1000,3),
                      'guard_zero_sent':True,'boot_rechecked':True}
            self.io.confirm_break_mode(evidence)
            self.log('BREAK detected: '+('native BREAK.' if native else '600-baud zero stream.'))
            progress('Checking BREAK',1,1)
        except BaseException:
            self.poisoned=True
            raise
    def read_range(self,address,length):
        # Validate the complete public request before sending any fragment.
        read_packet(address,length,self.device)
        # 258 response bytes alone take 537.5 ms at 4800 baud. Keep each
        # command inside the existing 500-ms deadline, including wire time.
        if self.baud<9600 and length>128:
            return b''.join(self.exchange(read_packet(at,min(128,address+length-at),self.device),
                                         min(128,address+length-at)+2)
                            for at in range(address,address+length,128))
        return self.exchange(read_packet(address,length,self.device),length+2)
    def read_boot(self):
        # The 328 reserves 512 bytes even though its code occupies 256 bytes.
        # Each READ completes independently, refreshing the active session.
        return b''.join(self.read_range(address,min(256,self.device.flash_size-address))
                        for address in range(self.device.app_size,self.device.flash_size,256))
    def read_flash(self,progress=lambda *args:None,stage='Reading Flash'):
        result=bytearray()
        for address in range(0,self.device.flash_size,256):
            result.extend(self.read_range(address,256));progress(stage,address+256,self.device.flash_size)
        return bytes(result)
    def info(self):return self.exchange(info_packet(self.device),3)[0]
    def probe_boot(self,progress=lambda *args:None):
        """Identify a node without reading or claiming to verify its application."""
        self.select();boot=self.read_boot();self.hold()
        profile=self.inspect.boot(boot,self.baud,self.identity)
        self.qualify_break(boot,progress)
        self.select();address=self.info();self.hold()
        metadata=break_metadata(self.io)
        return {'id':f'{self.identity:06X}','address':address,'profile':profile,
                'baud':self.baud,'discovery_read':'boot_only',
                **({'break':metadata} if metadata else {})},boot
    def probe(self,progress=lambda *args:None):
        self.select();flash=self.read_flash(progress)
        # Profile matching may take arbitrary desktop time. Hold r2 BREAK.
        self.hold();profile=self.inspect(flash,self.baud,self.identity)
        self.qualify_break(flash[self.device.app_size:],progress)
        self.select();address=self.info();self.hold()
        metadata=break_metadata(self.io)
        return {'id':f'{self.identity:06X}','address':address,'profile':profile,
                **({'break':metadata} if metadata else {})},flash
    def flash(self,image,job_root,source_name='',progress=lambda *args:None,keep_boot=False,transport_metadata=None,retain_backup=True):
        image=validate_image(image,self.device)
        app_size=self.device.app_size;page_size=self.device.page_size
        root=Path(job_root);root.mkdir(parents=True,exist_ok=True);job=root/str(uuid.uuid4());job.mkdir()
        report={'status':'started','id':f'{self.identity:06X}','mcu':self.device.name,
                'flash_bytes':self.device.flash_size,'boot_start':app_size,'boot_bytes':self.device.boot_bytes,'page_bytes':page_size,
                'source':source_name,'writes_attempted':0,'pages_verified':0,'boot_changed':False,
                'backup_retained':bool(retain_backup)}
        if transport_metadata is not None:report['transport']=dict(transport_metadata)
        def persist(name,value):
            metadata=break_metadata(self.io)
            if metadata:value.setdefault('transport',{}).update(metadata)
            durable_write(job/name,json.dumps(value,ensure_ascii=False,indent=2).encode('utf-8'))
        persist('request.json',report)
        try:
            info,before=self.probe(progress)
            self.select();second=self.read_flash(progress,'Checking backup again')
            if before!=second:raise ProtocolError('Two complete Flash reads differ. Writing is blocked.')
            address=self.info();self.hold()
            if retain_backup:durable_write(job/'before.flash.bin',before)
            durable_write(job/'application.bin',image)
            report.update(info=info,eeprom_address=address,flash_before_sha256=hashlib.sha256(before).hexdigest(),application_sha256=hashlib.sha256(image).hexdigest())
            persist('preflight.json',report)
            changed=[at for at in range(0,app_size,page_size) if before[at:at+page_size]!=image[at:at+page_size]]
            changed.sort(key=lambda at:(at==0,at))
            self.select()
            if self.read_boot()!=before[app_size:]:raise ProtocolError('Bootloader changed before the first WRITE')
            if self.info()!=address:raise ProtocolError('EEPROM address changed before WRITE')
            for index,at in enumerate(changed):
                page=image[at:at+page_size];self.exchange(write_packet(at,page,self.device),2,writing=True)
                if self.read_range(at,page_size)!=page:raise ProtocolError(f'Page {at:04X} verification failed')
                self.pages_written+=1;progress('Programming and verifying pages',index+1,len(changed))
            actual=self.read_flash(progress,'Final full Flash verification')
            if actual[:app_size]!=image:raise ProtocolError('Final application verification failed')
            if actual[app_size:]!=before[app_size:]:report['boot_changed']=True;raise ProtocolError('Bootloader verification failed')
            if self.info()!=address:raise ProtocolError('EEPROM address verification failed')
            self.hold()
            if retain_backup:durable_write(job/'after.flash.bin',actual)
            report.update(status='programmed_and_verified',writes_attempted=self.write_attempts,pages_verified=self.pages_written,
                          pages_skipped=app_size//page_size-len(changed),boot_unchanged=True,boot_retained=keep_boot,flash_after_sha256=hashlib.sha256(actual).hexdigest())
            persist('result.json',report)
            # GUI maintenance keeps BREAK held; a finite CLI command releases it.
            if not keep_boot:
                self.io.set_break(False);self.held=False;self.last=None
            return job,report
        except BaseException as exc:
            report.update(status='failed',error=str(exc),writes_attempted=self.write_attempts,pages_verified=self.pages_written,
                          write_may_have_occurred=bool(self.write_attempts),automatic_retry=False,automatic_rollback=False)
            try:persist('result.json',report)
            except OSError:pass
            raise

def _presence_once(transport,lower,upper):
    transport.check_cancel();transport.set_break(True);transport.pause(.025)
    transport.set_break(False);transport.pause(.005);transport.purge()
    transport.write(range_packet(lower,upper))
    # WriteFile may return before the ten request bytes have left USB/UART.
    reply=transport.read(1,.100+110/getattr(transport,'baud',4800))
    transport.check_clean()
    if reply not in (b'',b'\1'):raise DiscoveryReplyError('Unexpected Discovery01 reply')
    return reply==b'\1'

def presence(transport,lower=0,upper=0xFFFFFF):
    # A lost one-byte answer must not move the binary-search boundary past a
    # real ID. Confirm silence with a fresh BREAK and one read-only retry.
    return _presence_once(transport,lower,upper) or _presence_once(transport,lower,upper)

def discover(transport,max_nodes=16,progress=lambda *args:None):
    identities=[];lower=0
    try:
        while presence(transport,lower,0xFFFFFF):
            for attempt in range(3):
                lo,hi=lower,0xFFFFFF
                while hi-lo>1:
                    mid=(lo+hi)//2
                    if presence(transport,lower,mid):hi=mid
                    else:lo=mid
                    progress('Finding IDs',24-(hi-lo).bit_length(),24)
                # Reject a fictitious ID produced by missed range replies
                # before ever issuing SELECT. Memory writes are never retried.
                if presence(transport,hi-1,hi):break
            else:raise DiscoveryReplyError('Discovery replies are inconsistent; no board ID confirmed. Check the UART connection.')
            if hi in (0,0xFFFFFF):raise ProtocolError('Invalid ID found')
            identities.append(hi);lower=hi
            if len(identities)>=max_nodes:raise ProtocolError('Too many boards; use a smaller bus segment')
        return identities
    finally:
        transport.set_break(True)
