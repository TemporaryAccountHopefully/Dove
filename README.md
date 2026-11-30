# Dove

Dove connects FastAPI interfaces to jobs using an internal FIFO queue. Install
the package, run `dove create my_project`, then `cd my_project` and `dove serve`.
See the generated README and `/docs` for the example API.

Generated projects enable managed MongoDB by default. Install MongoDB Server
separately; Dove starts `mongod` or reuses a server already listening, and
stops only its own process. Configure the dbpath, host, port, and timeout in
`dove.toml`. Set `managed = false` and supply a URI for an external server, or
use `dove serve --no-mongo` to run without MongoDB. Dove owns and reuses the
clients made available to jobs. Logs go to `.dove/mongod.log` in the project.

If MongoDB rejects a removable or exFAT filesystem, set `mongodb.dbpath` to an
absolute path on a native Linux filesystem. The in-memory queue and job records
are lost on restart. Automatic development reload is not currently supported.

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
