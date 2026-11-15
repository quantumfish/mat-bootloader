"""One selected guard24-r2 node, full backup and app-only page programming."""
import hashlib
import json
import os
from pathlib import Path
import time
import uuid
from .protocol import device,token,range_packet,read_packet,write_packet,info_packet,validate_image

class ProtocolError(RuntimeError):pass

def durable_write(path,data):
    with Path(path).open('xb') as file:
        file.write(data);file.flush();os.fsync(file.fileno())

class Session:
    def __init__(self,transport,identity,baud,inspect,clock=time.monotonic,mcu='atmega8l'):
        self.io=transport;self.identity=identity;self.baud=baud;self.inspect=inspect;self.clock=clock
        self.device=device(mcu)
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
        if self.poisoned:raise ProtocolError('Сеанс недействителен. Автоматических повторов записи нет.')
        try:
            self.io.check_cancel();now=self.clock()
            if self.last is None or now-self.last>.2:raise ProtocolError('Пауза сеанса больше 200 мс; запись не начата/не продолжена.')
            self.io.check_clean()
            if self.clock()-now>.2:raise ProtocolError('Задержка драйвера перед командой')
            start=self.clock()
            if writing:self.write_attempts+=1
            self.io.write(request)
            reply=self.io.read(count,.5)
            if self.clock()-start>.5:raise ProtocolError('Команда превысила предел 500 мс')
            if len(reply)!=count or reply[:1]!=b'\x20' or reply[-1:]!=b'\x2e':raise ProtocolError(f'Неполный/неверный ответ: {reply[:20].hex()} ({len(reply)}/{count})')
            self.io.check_clean();self.last=self.clock();return reply[1:-1]
        except BaseException:
            self.poisoned=True;raise
    def read_range(self,address,length):
        return self.exchange(read_packet(address,length,self.device),length+2)
    def read_boot(self):
        # The 328 reserves 512 bytes even though its code occupies 256 bytes.
        # Each READ completes independently, refreshing the active session.
        return b''.join(self.read_range(address,min(256,self.device.flash_size-address))
                        for address in range(self.device.app_size,self.device.flash_size,256))
    def read_flash(self,progress=lambda *args:None,stage='Чтение Flash'):
        result=bytearray()
        for address in range(0,self.device.flash_size,256):
            result.extend(self.read_range(address,256));progress(stage,address+256,self.device.flash_size)
        return bytes(result)
    def info(self):return self.exchange(info_packet(self.device),3)[0]
    def probe(self,progress=lambda *args:None):
        self.select();flash=self.read_flash(progress)
        # Profile matching may take arbitrary desktop time. Hold r2 BREAK.
        self.hold();profile=self.inspect(flash,self.baud,self.identity)
        self.select();address=self.info();self.hold()
        return {'id':f'{self.identity:06X}','address':address,'profile':profile},flash
    def flash(self,image,job_root,source_name='',progress=lambda *args:None,keep_boot=False,transport_metadata=None,retain_backup=True):
        image=validate_image(image,self.device)
        app_size=self.device.app_size;page_size=self.device.page_size
        root=Path(job_root);root.mkdir(parents=True,exist_ok=True);job=root/str(uuid.uuid4());job.mkdir()
        report={'status':'started','id':f'{self.identity:06X}','mcu':self.device.name,
                'flash_bytes':self.device.flash_size,'boot_start':app_size,'boot_bytes':self.device.boot_bytes,'page_bytes':page_size,
                'source':source_name,'writes_attempted':0,'pages_verified':0,'boot_changed':False,
                'backup_retained':bool(retain_backup)}
        if transport_metadata is not None:report['transport']=dict(transport_metadata)
        def persist(name,value):durable_write(job/name,json.dumps(value,ensure_ascii=False,indent=2).encode('utf-8'))
        persist('request.json',report)
        try:
            info,before=self.probe(progress)
            self.select();second=self.read_flash(progress,'Повторное чтение резервной копии')
            if before!=second:raise ProtocolError('Два полных чтения Flash не совпали. Запись запрещена.')
            address=self.info();self.hold()
            if retain_backup:durable_write(job/'before.flash.bin',before)
            durable_write(job/'application.bin',image)
            report.update(info=info,eeprom_address=address,flash_before_sha256=hashlib.sha256(before).hexdigest(),application_sha256=hashlib.sha256(image).hexdigest())
            persist('preflight.json',report)
            changed=[at for at in range(0,app_size,page_size) if before[at:at+page_size]!=image[at:at+page_size]]
            changed.sort(key=lambda at:(at==0,at))
            self.select()
            if self.read_boot()!=before[app_size:]:raise ProtocolError('Загрузчик изменился до первой WRITE')
            if self.info()!=address:raise ProtocolError('Адрес EEPROM изменился до WRITE')
            for index,at in enumerate(changed):
                page=image[at:at+page_size];self.exchange(write_packet(at,page,self.device),2,writing=True)
                if self.read_range(at,page_size)!=page:raise ProtocolError(f'Проверка страницы {at:04X} не совпала')
                self.pages_written+=1;progress('Запись и проверка страниц',index+1,len(changed))
            actual=self.read_flash(progress,'Итоговая проверка всей Flash')
            if actual[:app_size]!=image:raise ProtocolError('Итоговая проверка приложения не совпала')
            if actual[app_size:]!=before[app_size:]:report['boot_changed']=True;raise ProtocolError('Проверка загрузчика не совпала')
            if self.info()!=address:raise ProtocolError('Проверка адреса EEPROM не совпала')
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

def discover(transport,max_nodes=16,progress=lambda *args:None):
    def presence(lower,upper):
        transport.check_cancel();transport.set_break(True);transport.pause(.025)
        transport.set_break(False);transport.pause(.005);transport.purge()
        transport.write(range_packet(lower,upper));reply=transport.read(1,.035)
        transport.check_clean()
        if reply not in (b'',b'\1'):raise ProtocolError('Неожиданный ответ Discovery01')
        return reply==b'\1'
    identities=[];lower=0
    while presence(lower,0xFFFFFF):
        lo,hi=lower,0xFFFFFF
        while hi-lo>1:
            mid=(lo+hi)//2
            if presence(lower,mid):hi=mid
            else:lo=mid
            progress('Поиск ID',24-(hi-lo).bit_length(),24)
        if hi in (0,0xFFFFFF):raise ProtocolError('Недопустимый ID обнаружен')
        identities.append(hi);lower=hi
        if len(identities)>=max_nodes:raise ProtocolError('Слишком много плат; ограничьте обслуживаемый сегмент')
    return identities
