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
    MIN_LOW = .025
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
                self.fail(RuntimeError('Native BREAK interrupted: interval exceeded 200 ms; connection invalid.'))
                error=self.error
        if error is not None:
            raise RuntimeError('Native BREAK hold failed; connection invalid: '+str(error)) from error

    def start(self):
        self.check()
        if self.thread is not None:
            if not self.held:raise RuntimeError('Native BREAK already stopped; release the connection.')
            return
        self.stopping.clear(); self.ready.clear(); self.last_sent=None
        self.started=self.clock(); self.held=True; self.restored=False
        self.thread=threading.Thread(target=self.work,name='MAT native BREAK',daemon=False)
        self.thread.start()
        if not self.ready.wait(self.START_TIMEOUT):
            self.fail(TimeoutError('Native BREAK hold did not start.'))
        try:self.check()
        except BaseException:
            self.stop(check=False)
            raise

    def _deadline(self,now=None):
        with self.lock:last=self.last_sent
        if now is None:now=self.clock()
        if now-(self.started if last is None else last)>self.MAX_GAP:
            raise TimeoutError('Native BREAK start delayed by more than 200 ms.' if last is None else
                               'Native BREAK assertion interval exceeded 200 ms.')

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
                # Stop may race a new assertion. A truncated last LOW can
                # produce UART framing error without reaching PARK's BREAK
                # threshold, so the following SELECT would be discarded.
                # Finish that pulse before releasing the line to normal I/O.
                if self.error is None and not self.cancel.is_set() and self.last_sent is not None:
                    self.cancel.wait(max(0,self.MIN_LOW-(self.clock()-self.last_sent)))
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
                self.fail(TimeoutError('Native BREAK worker did not stop in time.'))
                self.cancel_io(thread.native_id)
                thread.join(self.JOIN_TIMEOUT)
            if thread.is_alive():
                raise RuntimeError('COM driver did not finish cancelled native BREAK; release unconfirmed.')
            self.thread=None
            # A suspended caller can resume after a successful join. Keep the
            # final assertion deadline even after held/stopping changed.
            if self.last_sent is not None and self.clock()-self.last_sent>self.MAX_GAP:
                self.fail(TimeoutError('Native BREAK release delayed by more than 200 ms after the last assertion.'))
        else:
            self.restored=False
            started=self.clock()
            try:
                self.clear_break()
                self.restored=True
                if self.clock()-started>self.MAX_GAP:
                    raise TimeoutError('Native BREAK release exceeded 200 ms.')
            except BaseException as error:self.fail(error)
        if check:self.check()
