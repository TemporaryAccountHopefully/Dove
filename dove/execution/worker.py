"""Generic execution and the single internal FIFO worker."""
from threading import Thread


def execute(job, databases):
    """Inject context and run a job, retrying failures when requested."""
    job.context = {"databases": databases}
    if not isinstance(job.max_retries, int) or job.max_retries < 0:
        raise ValueError("max_retries must be a non-negative integer")
    for attempt in range(job.max_retries + 1):
        try:
            return job.run()
        except Exception:
            if attempt == job.max_retries:
                raise


class Worker:
    def __init__(self, queue, databases, update):
        self.queue = queue
        self.databases = databases
        self.update = update
        self.thread = None

    def start(self):
        if self.thread is not None:
            raise RuntimeError("Worker is already running")
        self.thread = Thread(target=self._work, name="dove-worker", daemon=True)
        self.thread.start()

    def _work(self):
        while True:
            item = self.queue.get()
            try:
                if item is None:
                    return
                job_id, job = item
                self.update(job_id, status="running")
                try:
                    result = execute(job, self.databases)
                    self.update(job_id, status="completed", result=result)
                except Exception as error:
                    self.update(job_id, status="failed", error=f"{type(error).__name__}: {error}")
            finally:
                self.queue.task_done()

    def stop(self):
        if self.thread is not None:
            self.queue.put(None)
            self.thread.join()
            self.thread = None
