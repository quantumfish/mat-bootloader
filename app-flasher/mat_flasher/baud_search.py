"""Read-only rate search; no SELECT or memory command at unresponsive rates."""
from .engine import presence,DiscoveryReplyError
from .transport import BaudProbeNoise


def detect_baud(io,candidates,progress=lambda *args:None):
    """Return a candidate, not a confirmed rate. Caller must match the boot.

    Short range queries only, always separated by a fresh BREAK. Noise rejects
    a candidate; cancellation, unplug, overflow and driver failures propagate.
    """
    for index,baud in enumerate(candidates):
        io.check_cancel();io.set_break(True)
        io.set_probe_baud(baud)
        progress(f'UART {baud} baud',index+1,len(candidates))
        try:
            if presence(io) and presence(io):return baud
        except (DiscoveryReplyError,BaudProbeNoise):
            pass
        finally:
            io.set_break(True)
    return None
