"""Manage the local mongod process, without owning externally started servers."""
from pathlib import Path
import shutil
import subprocess
import time

from pymongo import MongoClient
from pymongo.errors import PyMongoError


def mongo_uri(settings):
    if not settings.get("managed", True) and settings.get("uri"):
        return settings["uri"]
    return f"mongodb://{settings.get('host', '127.0.0.1')}:{settings.get('port', 27017)}"


class MongoProcess:
    def __init__(self, project, settings):
        self.project = Path(project).resolve()
        self.settings = settings
        self.process = None
        self.log = None
        self.log_path = self.project / ".dove" / "mongod.log"

    def _ready(self):
        client = MongoClient(mongo_uri(self.settings), serverSelectionTimeoutMS=500,
                             connectTimeoutMS=500)
        try:
            client.admin.command("ping")
            return True
        except PyMongoError:
            return False
        finally:
            client.close()

    def start(self):
        if not self.settings.get("enabled", False) or not self.settings.get("managed", True):
            return
        uri = mongo_uri(self.settings)
        if self._ready():
            print(f"Using existing MongoDB at {uri}", flush=True)
            return
        executable = shutil.which("mongod")
        if not executable:
            raise RuntimeError("mongod was not found. Install MongoDB Server, configure an external server (managed = false), or disable MongoDB with --no-mongo.")
        dbpath = Path(self.settings.get("dbpath", "databases/database"))
        if not dbpath.is_absolute():
            dbpath = self.project / dbpath
        dbpath.mkdir(parents=True, exist_ok=True)
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self.log = self.log_path.open("w", encoding="utf-8")
        args = [executable, "--dbpath", str(dbpath.resolve()), "--bind_ip",
                str(self.settings.get("host", "127.0.0.1")), "--port",
                str(self.settings.get("port", 27017))]
        print(f"Starting MongoDB at {uri}", flush=True)
        try:
            self.process = subprocess.Popen(args, stdout=self.log, stderr=subprocess.STDOUT)
            deadline = time.monotonic() + float(self.settings.get("startup_timeout", 15))
            while True:
                status = self.process.poll()
                if status is not None:
                    self.log.flush()
                    output = self.log_path.read_text(encoding="utf-8", errors="replace")[-8000:]
                    raise RuntimeError(f"mongod exited with status {status}. Log: {self.log_path}\n{output}\nIf the dbpath or filesystem is unsupported, set mongodb.dbpath to an absolute path on a native Linux filesystem.")
                if self._ready():
                    print("MongoDB ready", flush=True)
                    return
                if time.monotonic() >= deadline:
                    raise RuntimeError(f"MongoDB did not become ready before the startup timeout; see {self.log_path}. If the dbpath or filesystem is unsupported, set mongodb.dbpath to an absolute path on a native Linux filesystem.")
                time.sleep(0.1)
        except BaseException:
            self.stop()
            raise

    def stop(self):
        if self.process is not None:
            process, self.process = self.process, None
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
            else:
                process.wait()
        if self.log is not None:
            self.log.close()
            self.log = None
