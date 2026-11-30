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
