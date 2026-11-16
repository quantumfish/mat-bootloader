"""Periodic native BREAK for an automatically qualified serial connection.

Some adapters convert a sustained BREAK request into a short LOW pulse. Repeat
the clear/assert edge while the connection is parked. The owner must join this
worker before normal COM traffic; explicit native mode can retain static BREAK.
"""
import threading
import time


class NativePulseHold:
    PERIOD = .080
    HIGH_TIME = .005
    MAX_GAP = .200
    START_TIMEOUT = .600
    JOIN_TIMEOUT = .600

    def __init__(self, assert_break, clear_break, cancel_io, cancel,
                 clock=time.monotonic):
        self.assert_break=assert_break; self.clear_break=clear_break
        self.cancel_io=cancel_io; self.cancel=cancel; self.clock=clock
        self.thread=None; self.held=False; self.restored=True; self.error=None
        self.last_sent=None; self.started=None
        self.stopping=threading.Event(); self.ready=threading.Event()
        self.lock=threading.Lock()

    def fail(self,error):
        with self.lock:
            if self.error is None:self.error=error
        self.stopping.set()

    def check(self):
        with self.lock:
            error=self.error; last=self.last_sent; held=self.held
        if error is None and held and last is not None and not self.stopping.is_set():
            if self.clock()-last>self.MAX_GAP:
                self.fail(RuntimeError('BREAK native прерван: превышен интервал 200 мс; соединение недействительно.'))
                error=self.error
        if error is not None:
            raise RuntimeError('Ошибка удержания BREAK native; соединение недействительно: '+str(error)) from error

    def start(self):
        self.check()
        if self.thread is not None:
            if not self.held:raise RuntimeError('BREAK native уже завершён; освободите соединение.')
            return
        self.stopping.clear(); self.ready.clear(); self.last_sent=None
        self.started=self.clock(); self.held=True; self.restored=False
        self.thread=threading.Thread(target=self.work,name='MAT native BREAK',daemon=False)
        self.thread.start()
        if not self.ready.wait(self.START_TIMEOUT):
            self.fail(TimeoutError('Не началось удержание BREAK native.'))
        try:self.check()
        except BaseException:
            self.stop(check=False)
            raise

    def _deadline(self,now=None):
        with self.lock:last=self.last_sent
        if now is None:now=self.clock()
        if now-(self.started if last is None else last)>self.MAX_GAP:
            raise TimeoutError('Начало BREAK native задержалось более чем на 200 мс.' if last is None else
                               'Между включениями BREAK native прошло более 200 мс.')

    def work(self):
        try:
            while not self.stopping.is_set() and not self.cancel.is_set():
                self.check()
                self.clear_break()
                self._deadline()
                if self.stopping.wait(self.HIGH_TIME) or self.cancel.is_set():break
                self._deadline()
                self.assert_break()
                completed=self.clock()
                self._deadline(completed)
                with self.lock:self.last_sent=completed
                self.ready.set()
                if self.stopping.wait(self.PERIOD):break
        except BaseException as error:self.fail(error)
        finally:
            try:
                self.clear_break()
                self.restored=True
            except BaseException as error:self.fail(error)
            finally:
                self.held=False
                self.ready.set()

    def stop(self,*,check=True):
        thread=self.thread
        if thread is not None:
            # Check before setting the stop flag, which would hide a stale LOW.
            try:self.check()
            except RuntimeError:pass
            self.stopping.set()
            thread.join(self.JOIN_TIMEOUT)
            if thread.is_alive():
                self.fail(TimeoutError('Поток BREAK native не завершился в срок.'))
                self.cancel_io(thread.native_id)
                thread.join(self.JOIN_TIMEOUT)
            if thread.is_alive():
                raise RuntimeError('Драйвер COM не завершил отменённый BREAK native; снятие BREAK не подтверждено.')
            self.thread=None
            # A suspended caller can resume after a successful join. Keep the
            # final assertion deadline even after held/stopping changed.
            if self.last_sent is not None and self.clock()-self.last_sent>self.MAX_GAP:
                self.fail(TimeoutError('Снятие BREAK native задержалось более чем на 200 мс после последнего включения.'))
        else:
            self.restored=False
            started=self.clock()
            try:
                self.clear_break()
                self.restored=True
                if self.clock()-started>self.MAX_GAP:
                    raise TimeoutError('Снятие BREAK native заняло более 200 мс.')
            except BaseException as error:self.fail(error)
        if check:self.check()
