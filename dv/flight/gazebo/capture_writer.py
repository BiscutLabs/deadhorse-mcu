"""Write live capture records in order without making the sensor loop wait for storage."""
import queue
import threading


class CaptureWriter:
    def __init__(self, path, binary=False):
        self.path = path
        self.binary = binary
        self.pending = queue.Queue(maxsize=16384)
        self.error = None

    def __enter__(self):
        self.file = self.path.open("xb" if self.binary else "x", buffering=1024*1024)
        self.worker = threading.Thread(target=self._run, name=self.path.name + "-writer", daemon=True)
        self.worker.start()
        return self

    def _run(self):
        while True:
            record = self.pending.get()
            try:
                if record is None:
                    return
                if self.error is None:
                    self.file.write(record)
            except Exception as exc:
                self.error = exc
            finally:
                self.pending.task_done()

    def write(self, record):
        if self.error is not None:
            raise self.error
        try:
            self.pending.put_nowait(record)
        except queue.Full as exc:
            raise IOError(f"capture writer could not keep up: {self.path.name}") from exc

    def flush(self):
        self.pending.join()
        if self.error is not None:
            raise self.error
        self.file.flush()

    def __exit__(self, *unused):
        self.pending.put(None)
        self.worker.join()
        try:
            self.flush()
        finally:
            self.file.close()
