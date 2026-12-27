"""Best-effort Linux change hints. Absence of an event never proves freshness."""
import os
import sys


class SourceEvents:
    """One non-blocking descriptor per auto-synced project; polling stays enabled."""

    def __init__(self):
        self.fd = -1
        self.count = 0
        if not sys.platform.startswith('linux'):
            return
        try:
            import ctypes
            libc = ctypes.CDLL(None)
            self._watch = libc.inotify_add_watch
            self._watch.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_uint32]
            self.fd = libc.inotify_init1(os.O_NONBLOCK | os.O_CLOEXEC)
        except (AttributeError, OSError, ImportError):
            pass

    def add(self, directory):
        if self.fd < 0:
            return
        # ATTRIB, CLOSE_WRITE, moves, create/delete, move/delete self.
        # ONLYDIR + DONT_FOLLOW keep a racing symlink out of the watch set.
        if self.count >= 16384 or self._watch(self.fd, os.fsencode(directory), 0x03000FCC) < 0:
            self.close()
            return
        self.count += 1

    def changed(self):
        if self.fd < 0:
            return False
        try:
            os.read(self.fd, 65536)
        except BlockingIOError:
            return False
        except OSError:
            self.close()
        # A write, an unmount and a queue overflow all demand the same rescan.
        return True

    def close(self):
        if self.fd >= 0:
            os.close(self.fd)
            self.fd = -1
