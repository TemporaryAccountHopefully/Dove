# Dove project

Run `dove serve`, then POST JSON such as `{"message":"hello"}` to `/example`.
Use the returned `id` with `GET /example/{id}` to see the job status and result.
Visit `/health` or `/docs` for health and interactive documentation.

Dove starts a local `mongod` installed on your system, or reuses a server
already responding at the configured host and port. Install MongoDB Server
separately. Dove only stops the process it started. Logs are in `.dove/mongod.log`.
The dbpath is relative to this project unless an absolute path is configured.
Some filesystems, including removable or exFAT drives, may not support MongoDB;
set `mongodb.dbpath` to an absolute path on a native Linux filesystem if needed.
Set `managed = false` and `uri` for an external server, or use `dove serve
--no-mongo` (or set `enabled = false`) to run without MongoDB. The server does
not currently support automatic development reload.

Jobs live in `execution/jobs`, endpoints in `interfaces/api`, and third-party
clients in `interfaces/connectors`. Jobs can use `self.database("default")`
or `self.collection("default", "items")`; Dove owns and reuses the clients.
For immediate execution use `result = app.run(ExampleJob("hello"))`.
Use `app.submit(job)` for background work. The queue and job records are in
memory and are lost on process restart. Schedules can create and submit jobs.

## Schedules

Put schedule modules in `execution/schedules`. A schedule is a trigger that
creates an ordinary queued job; importing a module should not execute jobs.
For example, using your own job and input types:

```python
from datetime import timedelta
from dove import Schedule
from execution.jobs.refresh_topics import RefreshTopicsInput, RefreshTopicsJob

def create_job():
    return RefreshTopicsJob(RefreshTopicsInput())

schedule = Schedule(name="refresh-topics", job_factory=create_job,
                    every=timedelta(hours=1))
```

Use `cron="0 4 * * *", timezone="America/Los_Angeles"` instead of `every`
for a five-field cron schedule. IANA time zones default to UTC. Names must be
unique and factories must return jobs. `run_on_start` defaults to false.
Scheduled jobs use the same queue, context, retries and status as other jobs;
a schedule does not overlap itself and missed runs coalesce into one. MongoDB
persists schedule state and coordinates server processes with leases. Without
MongoDB, state is lost on restart and multi-process duplicate protection is
unavailable. The queue itself is always in memory; jobs should tolerate retries
and duplicates. Disable scheduling with `dove serve --no-scheduler` or
`[scheduler] enabled = false` in `dove.toml`.
