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
