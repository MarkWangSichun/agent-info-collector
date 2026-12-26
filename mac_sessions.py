"""Watch open Codex logs on macOS without waiting for the writer to close."""
import os
import resource
import select
import stat


class MacSessions:
    def __init__(self, root):
        self.queue = select.kqueue()
        self.files = {}
        self.paths = {}
        try:
            self.add(root)
        except BaseException:
            self.close()
            raise

    def add(self, path):
        if path in self.paths:
            return set()
        try:
            mode = path.lstat().st_mode
            directory = stat.S_ISDIR(mode)
            if not directory and (not stat.S_ISREG(mode) or path.suffix != ".jsonl"):
                return set()
            soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
            if len(self.files) + 32 >= soft:
                resource.setrlimit(resource.RLIMIT_NOFILE, (min(hard, soft + 1024), hard))
            fd = os.open(path, os.O_EVTONLY | os.O_NOFOLLOW)
        except FileNotFoundError:
            return set()
        self.files[fd] = (path, directory)
        self.paths[path] = fd
        event = select.kevent(fd, filter=select.KQ_FILTER_VNODE,
                              flags=select.KQ_EV_ADD | select.KQ_EV_CLEAR,
                              fflags=select.KQ_NOTE_WRITE | select.KQ_NOTE_EXTEND |
                              select.KQ_NOTE_DELETE | select.KQ_NOTE_RENAME)
        self.queue.control([event], 0)
        return self.discover(path) if directory else {path}

    def discover(self, folder):
        added = set()
        try:
            for path in folder.iterdir():
                added.update(self.add(path))
        except FileNotFoundError:
            pass
        return added

    def read(self, timeout):
        changed, folders = set(), set()
        for event in self.queue.control(None, max(1, len(self.files)), timeout):
            path, directory = self.files[event.ident]
            if event.fflags & (select.KQ_NOTE_DELETE | select.KQ_NOTE_RENAME):
                del self.files[event.ident]
                os.close(self.paths.pop(path))
                folders.add(path.parent)
            elif directory:
                folders.add(path)
            else:
                changed.add(path)
        for folder in folders:
            if folder in self.paths:
                changed.update(self.discover(folder))
        return changed

    def wait(self, timeout, batch_seconds=1):
        import time
        changed = self.read(timeout)
        if changed:
            time.sleep(batch_seconds)
            changed.update(self.read(0))
        return changed

    def close(self):
        self.queue.close()
        for fd in self.files:
            os.close(fd)
