# Dove

> Build Python backends from reusable jobs.

Dove is an early-stage, component-style backend framework for Python. Its goal is to make backend code as easy to locate, reuse, and generate as React components are on the frontend.

An API route or another application trigger chooses a **job**. The job owns the business logic. Dove supplies the runtime around it: FastAPI, immediate or queued execution, a worker, retry handling, reusable database clients, and optional managed MongoDB.

## The core idea

A job is not the trigger and it is not the worker. It is a reusable unit of backend behavior:

```text
API request ──> FastAPI route ──> Job ──> app.run(job) ──> result
                                      └─> app.submit(job) ──> FIFO queue ──> worker

Job ──> services / third-party connectors / MongoDB
```

This separation keeps each concern easy to find:

| Location | Purpose |
| --- | --- |
| `interfaces/api/` | FastAPI routes. Validate input and start jobs. |
| `interfaces/connectors/` | Clients or wrappers for third-party APIs that jobs use. |
| `execution/jobs/` | Reusable backend components containing business logic. |
| `execution/services/` | Optional shared helpers used by multiple jobs. |
| `execution/schedules/` | Scheduled job trigger definitions, discovered at startup. |
| `databases/database/` | Local MongoDB data files for managed MongoDB. This is not a Python package. |

The aim is not to hide Python or FastAPI. Dove gives a backend a predictable map so a developer—or an AI coding assistant—can add one job without scattering logic throughout the project.

## Requirements

- Python 3.11 or newer
- `pipx` for installing the CLI
- MongoDB Server (`mongod`) only when using managed MongoDB

Dove does not install MongoDB and does not require Docker or Kubernetes.

## Install from this repository

```bash
pipx install git+https://github.com/TemporaryAccountHopefully/Dove.git
dove --help
```

For local framework development:

```bash
git clone https://github.com/TemporaryAccountHopefully/Dove.git
cd Dove
pipx install --force .
```

## The two-command workflow

Create a backend:

```bash
dove create my_backend
cd my_backend
```

Start it:

```bash
dove serve
```

`dove create` copies Dove's packaged project template into a new directory. `dove serve` loads `dove.toml`, starts or reuses MongoDB when enabled, starts the in-memory worker, discovers the project's API/job/schedule modules, and runs FastAPI with Uvicorn.

Once running, open:

- API documentation: <http://127.0.0.1:8000/docs>
- Health endpoint: <http://127.0.0.1:8000/health>

Useful serve options:

```bash
dove serve --host 0.0.0.0 --port 8080
dove serve --no-mongo
```

## Generated project

```text
my_backend/
├── app.py
├── dove.toml
├── interfaces/
│   ├── api/
│   │   └── main.py
│   └── connectors/
├── execution/
│   ├── jobs/
│   │   └── example.py
│   ├── services/
│   └── schedules/
└── databases/
    └── database/
```

`app.py` creates the shared Dove application object. Queue and worker implementations stay inside the installed framework; generated applications only contain the code specific to that backend.

## Create a job

Jobs are ordinary Python classes that extend `Job` and implement `run()`.

```python
# execution/jobs/add_numbers.py
from pydantic import BaseModel

from dove import Job


class AddNumbersInput(BaseModel):
    a: float
    b: float


class AddNumbersJob(Job):
    def __init__(self, inputs: AddNumbersInput):
        self.inputs = inputs

    def run(self):
        return {"total": self.inputs.a + self.inputs.b}
```

The input model lives beside the job, so the job remains a self-contained backend component.

## Use the job from FastAPI

Keep the route thin: import the job, accept its input, and choose how it should run.

```python
# interfaces/api/main.py
from app import app
from execution.jobs.add_numbers import AddNumbersInput, AddNumbersJob


@app.api.post("/add")
def add(inputs: AddNumbersInput):
    return app.run(AddNumbersJob(inputs))
```

### Immediate versus queued execution

| Method | Use it when | Returns |
| --- | --- | --- |
| `app.run(job)` | The caller should wait for short work to finish. | The job result. |
| `app.submit(job)` | Work is slower, retryable, or should run in the background. | A record containing the job ID and `queued` status. |

Queued example:

```python
@app.api.post("/add/queued", status_code=202)
def add_queued(inputs: AddNumbersInput):
    return app.submit(AddNumbersJob(inputs))


@app.api.get("/jobs/{job_id}")
def job_status(job_id: str):
    return app.status(job_id)
```

`app.submit()` places the job in Dove's FIFO queue. The worker removes it, injects the shared application context, calls `job.run()`, applies the job's retry setting, and updates its status and result.

## Use MongoDB from a job

Dove creates and reuses database clients instead of making every job reconnect. A job can access a configured database or collection through the base class:

```python
from dove import Job


class SaveUserJob(Job):
    def __init__(self, user: dict):
        self.user = user

    def run(self):
        users = self.collection("default", "users")
        result = users.insert_one(self.user)
        return {"id": str(result.inserted_id)}
```

The generated `dove.toml` enables a locally managed MongoDB server by default:

```toml
[server]
host = "127.0.0.1"
port = 8000

[mongodb]
enabled = true
managed = true
dbpath = "databases/database"
host = "127.0.0.1"
port = 27017
startup_timeout = 15
database = "dove"
```

With `managed = true`, `dove serve` starts `mongod` or reuses a server already listening at the configured address. Dove stops only the MongoDB process it started.

For an external MongoDB server, set `managed = false` and provide `uri`. To disable MongoDB for one run, use `dove serve --no-mongo`.

If MongoDB rejects a removable or exFAT filesystem, set `dbpath` to an absolute directory on a native Linux filesystem.

## Current MVP limits

- One in-memory FIFO queue and one worker
- Queued work and job records are lost when the process restarts
- Automatic development reload is not currently supported
- MongoDB must be installed separately when managed mode is enabled

These constraints keep the first version understandable. Persistent queues, multiple worker types, and production deployment support can be added without changing the central job model.

## Scheduled jobs

Place schedule definitions in `execution/schedules/`. Dove imports these modules
at startup; keep job execution out of module-level code. For example:

```python
from datetime import timedelta
from dove import Schedule
from execution.jobs.refresh_topics import RefreshTopicsInput, RefreshTopicsJob

def create_job():
    return RefreshTopicsJob(RefreshTopicsInput())

schedule = Schedule(name="refresh-topics", job_factory=create_job,
                    every=timedelta(hours=1))
```

Alternatively specify `cron="0 4 * * *", timezone="America/Los_Angeles"`
without `every`. Cron uses five numeric fields (minute, hour, day of month,
month, weekday), lists, ranges, and steps; Sunday is 0 or 7. Day of month and
day of week follow the usual cron OR rule when both are restricted. Time zones
are IANA names and default to UTC. Times are stored in UTC, and local daylight
saving transitions are respected. `run_on_start=True` schedules an immediate
first run for a new schedule; the default is false. Names must be unique.
Factories must return a Dove `Job` and should be quick and free of side effects.

The scheduler submits ordinary jobs to the existing in-memory queue, so worker
context, retries and status work as for any submitted job. A schedule waits for
its previous job to finish before submitting another. Missed occurrences are
coalesced into one, with the next time advanced past the current time. A factory
failure is recorded and logged without stopping other schedules. The scheduler
runs in the server process and stops with it. Set `[scheduler] enabled = false`
or use `dove serve --no-scheduler` to disable it; `poll_interval_seconds`
defaults to 1.

With MongoDB enabled, `dove_schedule_state` in the default database stores timing,
errors, last job ID, pause flag, and a renewable lease for coordination among
servers. Without MongoDB, schedule state is lost on restart and multiple servers
can submit duplicates. The queue and job records are always in memory. A crash
can lose a queued job, and a process paused beyond its lease can overlap another
server; leases cannot provide exactly-once execution. Jobs should tolerate
retries and occasional duplicates. MongoDB must be shared by servers that
coordinate the same schedules.

## Run the tests

```bash
python3 -m unittest discover -s tests -v
```
