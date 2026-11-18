"""Bounded pairs of 600-baud zeros for initial entry and BREAK hold.

The owner must exclude normal COM traffic until stop() has joined this worker.
Each byte at 600/8N1 gives 15 ms LOW. Exactly one pair is submitted, drained
and paced before the next pair. Timed pacing cannot measure a bridge's pin.
"""
import threading
import time


class SlowZeroHold:
    BAUD = 600
    BURST_BYTES = 2
    PERIOD = 20 / 600 + .0005
    MAX_GAP = .200
    SETTLE = .080  # Tail allowance before restoring the protocol baud
    START_TIMEOUT = .600
    JOIN_TIMEOUT = .600

    def __init__(self, baud, set_baud, send_zero, drain, cancel_io, cancel,
                 clock=time.monotonic):
        self.baud=baud; self.set_baud=set_baud; self.send_zero=send_zero
        self.drain=drain; self.cancel_io=cancel_io; self.cancel=cancel; self.clock=clock
        self.thread=None; self.held=False; self.restored=True; self.error=None
        self.last_sent=None; self.started=None
        self.stopping=threading.Event(); self.ready=threading.Event()
        self.lock=threading.Lock()

    def fail(self, error):
        with self.lock:
            if self.error is None:self.error=error
        self.stopping.set()

    def check(self):
        with self.lock:
            error=self.error; last=self.last_sent; held=self.held
        if error is None and held and last is not None and not self.stopping.is_set():
            if self.clock()-last>self.MAX_GAP:
                self.fail(RuntimeError('Slow-zero BREAK interrupted: interval exceeded 200 ms; connection invalid.'))
                error=self.error
        if error is not None:
            raise RuntimeError('Slow-zero BREAK hold failed; connection invalid: '+str(error)) from error

    def start(self):
        self.check()
        if self.thread is not None:
            if not self.held:raise RuntimeError('Slow-zero BREAK already stopped; release the connection.')
            return
        self.stopping.clear(); self.ready.clear(); self.last_sent=None
        self.started=self.clock(); self.held=True; self.restored=False
        self.thread=threading.Thread(target=self.work,name='MAT slow-zero BREAK',daemon=False)
        self.thread.start()
        if not self.ready.wait(self.START_TIMEOUT):
            self.fail(TimeoutError('Slow-zero BREAK did not start.'))
        try:self.check()
        except BaseException:
            self.stop(check=False)
            raise

    def work(self):
        try:
            self.set_baud(self.BAUD)
            if self.clock()-self.started>self.MAX_GAP:
                raise TimeoutError('BREAK start delayed by more than 200 ms.')
            while not self.stopping.is_set() and not self.cancel.is_set():
                self.check()
                started=self.clock()
                self.send_zero()
                self.drain()
                # A driver may acknowledge FlushFileBuffers before physical
                # transmission finishes. Bound submission rate independently.
                remaining=self.PERIOD-(self.clock()-started)
                if remaining>0:time.sleep(remaining)
                completed=self.clock()
                if completed-started>self.MAX_GAP:
                    raise TimeoutError('BREAK zero transmission exceeded 200 ms.')
                with self.lock:previous=self.last_sent
                if previous is None and completed-self.started>self.MAX_GAP:
                    raise TimeoutError('First BREAK zero did not complete within 200 ms.')
                if previous is not None and completed-previous>self.MAX_GAP:
                    raise TimeoutError('BREAK transmission interval exceeded 200 ms.')
                with self.lock:self.last_sent=completed
                self.ready.set()
        except BaseException as error:self.fail(error)
        finally:
            self.ready.set()
            # Cleanup ignores cancellation: finish the final frame before any
            # baud change or subsequent SELECT, even after a partial-write error.
            try:
                time.sleep(self.SETTLE)
                self.drain()
            except BaseException as error:self.fail(error)
            finally:
                try:
                    self.set_baud(self.baud)
                    self.restored=True
                except BaseException as error:self.fail(error)
                self.held=False

    def stop(self, *, check=True):
        thread=self.thread
        if thread is not None:
            # Detect a scheduling lapse before masking it with the stop flag.
            try:self.check()
            except RuntimeError:pass
            self.stopping.set()
            thread.join(self.JOIN_TIMEOUT)
            if thread.is_alive():
                self.fail(TimeoutError('BREAK worker did not stop in time.'))
                self.cancel_io(thread.native_id)
                thread.join(self.JOIN_TIMEOUT)
            if thread.is_alive():
                raise RuntimeError('COM driver did not finish cancelled BREAK; baud restoration unconfirmed.')
            self.thread=None
            # join(timeout) alone is not a deadline: a suspended process can
            # resume after the worker finished and observe a successful join.
            # Keep the last LOW's deadline even after held/stopping changed.
            if self.last_sent is not None and self.clock()-self.last_sent>self.MAX_GAP:
                self.fail(TimeoutError('BREAK release delayed by more than 200 ms after the last zero.'))
        if check:self.check()
