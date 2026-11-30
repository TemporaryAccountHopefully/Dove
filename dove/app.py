"""Application, job records, and process lifecycle."""
from contextlib import asynccontextmanager
from queue import Queue
from threading import Lock
from uuid import uuid4

from fastapi import FastAPI
from .databases import Databases
from .databases.process import mongo_uri
from .execution.worker import Worker, execute


class Dove:
    def __init__(self):
        self.databases = Databases()
        self._queue = Queue()
        self._records = {}
        self._lock = Lock()
        self._worker = Worker(self._queue, self.databases, self._update)
        self.config = {}
        self.schedules = []
        self._scheduler = None

        self._started = False

        @asynccontextmanager
        async def lifespan(api):
            owned = not self._started
            if owned:
                self.start()
            try:
                yield
            finally:
                if owned:
                    self.stop()

        self.api = FastAPI(lifespan=lifespan)

    def start(self):
        if self._started:
            return
        mongodb = self.config.get("mongodb", {})
        self.databases.enabled = mongodb.get("enabled", False)
        try:
            if self.databases.enabled:
                self.databases.register_mongodb("default", mongo_uri(mongodb), mongodb.get("database", "dove"))
                for name, settings in self.config.get("databases", {}).items():
                    self.databases.register_mongodb(name, settings["uri"], settings["database"])
            print("Starting Dove worker", flush=True)
            self._worker.start()
            scheduler_config = self.config.get("scheduler", {})
            if scheduler_config.get("enabled", True):
                from .scheduler import Scheduler, MongoState
                state = MongoState(self.databases["default"]["dove_schedule_state"]) if self.databases.enabled and self.schedules else None
                self._scheduler = Scheduler(self, self.schedules, state, scheduler_config.get("poll_interval_seconds", 1))
                self._scheduler.start()
            self._started = True
        except BaseException:
            self._worker.stop()
            self.databases.close()
            raise

    def stop(self):
        try:
            if self._scheduler is not None:
                self._scheduler.stop()
            self._worker.stop()
            if self._scheduler is not None:
                self._scheduler.release()
                self._scheduler = None
        finally:
            self.databases.close()
            self._started = False

    def _update(self, job_id, **values):
        with self._lock:
            self._records[job_id].update(values)

    def run(self, job):
        """Execute a job immediately, independently of the background queue."""
        return execute(job, self.databases)

    def submit(self, job):
        job_id = uuid4().hex
        record = {"id": job_id, "status": "queued", "result": None, "error": None}
        with self._lock:
            self._records[job_id] = record
        response = dict(record)
        self._queue.put((job_id, job))
        return response

    def status(self, job_id):
        with self._lock:
            record = self._records.get(job_id)
            return dict(record) if record is not None else None
