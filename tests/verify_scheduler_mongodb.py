"""Run manually: python tests/verify_scheduler_mongodb.py

Starts a private mongod using a temporary dbpath and port 27991; never uses
project configuration or an existing application database.
"""
import subprocess
import tempfile
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from pymongo import MongoClient
from pymongo.errors import PyMongoError
from dove import Dove, Job, Schedule
from dove.scheduler import MongoState, Scheduler

PORT = 27991
URI = f"mongodb://127.0.0.1:{PORT}/?directConnection=true"

class JobOK(Job):
    def run(self):
        return 'ok'

class JobFails(Job):
    def run(self):
        raise ValueError('fixture job failure')

class Clock:
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    def __call__(self):
        return self.now


def start_mongo(dbpath):
    log = open(Path(dbpath) / 'mongod.log', 'ab')
    proc = subprocess.Popen(['mongod', '--dbpath', dbpath, '--port', str(PORT),
                             '--bind_ip', '127.0.0.1', '--nounixsocket'],
                            stdout=log, stderr=subprocess.STDOUT)
    client = MongoClient(URI, serverSelectionTimeoutMS=250)
    try:
        for _ in range(80):
            if proc.poll() is not None:
                raise RuntimeError('mongod exited: ' + (Path(dbpath) / 'mongod.log').read_text()[-3000:])
            try:
                client.admin.command('ping')
                return proc, log, client
            except PyMongoError:
                time.sleep(.1)
        raise RuntimeError('mongod did not start')
    except BaseException:
        client.close()
        proc.terminate()
        proc.wait(timeout=10)
        log.close()
        raise


def stop_mongo(proc, log, client):
    client.close()
    proc.terminate()
    proc.wait(timeout=20)
    log.close()
    assert proc.returncode == 0, f'mongod exited with {proc.returncode}'


def start_app():
    app = Dove()
    app.config = {'mongodb': {'enabled': True, 'managed': False, 'uri': URI, 'database': 'dove_scheduler_verification'},
                  'scheduler': {'enabled': False}}
    app.start()
    return app


def main():
    clock = Clock()
    interval = timedelta(hours=1)
    schedule = Schedule(name='restart-and-claim', job_factory=JobOK, every=interval)
    with tempfile.TemporaryDirectory(prefix='dove-scheduler-mongo-') as dbpath:
        proc, log, client = start_mongo(dbpath)
        try:
            collection = client['dove_scheduler_verification']['dove_schedule_state']
            first_app = start_app()
            first = Scheduler(first_app, [schedule], MongoState(first_app.databases["default"]["dove_schedule_state"]), clock=clock)
            initial = collection.find_one({'name': schedule.name})
            assert initial['next_scheduled_time'].replace(tzinfo=timezone.utc) == clock.now + interval
            first_app.stop()
        finally:
            stop_mongo(proc, log, client)

        proc, log, client = start_mongo(dbpath)
        try:
            collection = client['dove_scheduler_verification']['dove_schedule_state']
            clock.now += timedelta(hours=5)
            apps = [start_app(), start_app()]
            schedulers = [Scheduler(app, [schedule], MongoState(collection), clock=clock) for app in apps]
            barrier = threading.Barrier(2)
            errors = []
            def tick(scheduler):
                try:
                    barrier.wait(timeout=5)
                    scheduler.tick()
                except BaseException as error:
                    errors.append(error)
            threads = [threading.Thread(target=tick, args=(s,)) for s in schedulers]
            for thread in threads: thread.start()
            for thread in threads: thread.join(timeout=10)
            assert not errors and all(not t.is_alive() for t in threads), errors
            assert sum(len(app._records) for app in apps) == 1, 'expected exactly one submission'
            state = collection.find_one({'name': schedule.name})
            assert state['previous_scheduled_time'].replace(tzinfo=timezone.utc) == datetime(2026, 1, 1, 1, tzinfo=timezone.utc)
            assert state['next_scheduled_time'].replace(tzinfo=timezone.utc) == clock.now + interval
            assert state['last_submitted_job_id']
            for app in apps:
                app._queue.join()
            for scheduler in schedulers:
                scheduler.tick()
                scheduler.release()
            assert sum(len(app._records) for app in apps) == 1
            for app in apps: app.stop()
            print('PASS: state survives Dove and MongoDB restarts; missed runs coalesce; concurrent instances submit once')

            failure = Schedule(name='failure', job_factory=JobFails, every=interval, run_on_start=True)
            app = start_app()
            scheduler = Scheduler(app, [failure], MongoState(collection), clock=clock)
            scheduler.tick()
            app._queue.join()
            scheduler.tick()
            scheduler.release()
            app.stop()
            record = collection.find_one({'name': 'failure'})
            assert record['last_error'] == 'ValueError: fixture job failure', record
            assert record['last_submitted_job_id']
        finally:
            stop_mongo(proc, log, client)

        proc, log, client = start_mongo(dbpath)
        try:
            record = client['dove_scheduler_verification']['dove_schedule_state'].find_one({'name': 'failure'})
            assert record['last_error'] == 'ValueError: fixture job failure', record
            print('PASS: final job error survives MongoDB restart')
        finally:
            stop_mongo(proc, log, client)

if __name__ == '__main__':
    main()
