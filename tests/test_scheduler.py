import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Event
from unittest.mock import patch
import importlib
import sys

from dove import Dove, Job, Schedule
from dove.cli import discover_schedules
from dove.scheduler import MemoryState, Scheduler, validate_schedules

UTC = timezone.utc

class SchedulerTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 1, 1, tzinfo=UTC)
        self.app = Dove()
        self.state = MemoryState()
        self.factory_calls = 0

    def job(self):
        self.factory_calls += 1
        class Example(Job):
            max_retries = 1
            def __init__(self): self.calls = 0
            def run(self):
                self.calls += 1
                if self.calls == 1: raise ValueError('retry')
                return self.databases
        return Example()

    def schedule(self, **kwargs):
        return Schedule(name='test', job_factory=self.job, every=timedelta(hours=1), **kwargs)

    def runtime(self, schedule, state=None):
        return Scheduler(self.app, [schedule], state or self.state, clock=lambda: self.now)

    def test_validation_and_interval(self):
        with self.assertRaisesRegex(ValueError, 'exactly one'):
            Schedule(name='x', job_factory=self.job)
        with self.assertRaisesRegex(ValueError, 'Duplicate'):
            validate_schedules([self.schedule(), self.schedule()])
        with self.assertRaisesRegex(ValueError, 'timezone'):
            Schedule(name='x', job_factory=self.job, cron='0 4 * * *', timezone='no/such')
        self.assertEqual(self.schedule().next_after(self.now), self.now + timedelta(hours=1))

    def test_cron_timezone_and_dst(self):
        schedule = Schedule(name='x', job_factory=self.job, cron='0 4 * * *', timezone='America/Los_Angeles')
        self.assertEqual(schedule.next_after(self.now), datetime(2026, 1, 1, 12, tzinfo=UTC))
        self.assertEqual(schedule.next_after(datetime(2026, 7, 1, tzinfo=UTC)), datetime(2026, 7, 1, 11, tzinfo=UTC))
        with self.assertRaisesRegex(ValueError, 'cron'):
            Schedule(name='x', job_factory=self.job, cron='99 * * * *')

    def test_queue_retry_context_overlap_and_coalescing(self):
        scheduler = self.runtime(self.schedule())
        self.now += timedelta(hours=5)
        scheduler.tick()
        self.assertEqual(self.factory_calls, 1)
        self.assertEqual(self.state.records['test']['next_scheduled_time'], self.now + timedelta(hours=1))
        self.now += timedelta(hours=3)
        scheduler.tick()
        self.assertEqual(self.factory_calls, 1)
        self.app._worker.start()
        self.app._queue.join()
        record = self.app.status(self.state.records['test']['last_submitted_job_id'])
        self.assertEqual(record['status'], 'completed')
        self.assertIs(record['result'], self.app.databases)
        scheduler.tick()
        self.assertEqual(self.factory_calls, 2)
        self.app._worker.stop()
        scheduler.release()

    def test_state_restart_and_claim(self):
        schedule = self.schedule()
        first = self.runtime(schedule)
        self.now += timedelta(hours=1)
        second = self.runtime(schedule)
        first.tick()
        second.tick()
        self.assertEqual(self.factory_calls, 1)
        self.assertEqual(self.state.records['test']['next_scheduled_time'], self.now + timedelta(hours=1))
        first.release()
        third = self.runtime(schedule)
        third.tick()
        self.assertEqual(self.factory_calls, 1)

    def test_bad_factory_isolated(self):
        def bad(): raise RuntimeError('broken')
        good = self.schedule(run_on_start=True)
        bad_schedule = Schedule(name='bad', job_factory=bad, every=timedelta(hours=1), run_on_start=True)
        scheduler = Scheduler(self.app, [bad_schedule, good], self.state, clock=lambda: self.now)
        with self.assertLogs('dove.scheduler', level='ERROR'):
            scheduler.tick()
        self.assertIn('broken', self.state.records['bad']['last_error'])
        self.assertEqual(self.factory_calls, 1)

    def test_discovery(self):
        with tempfile.TemporaryDirectory() as tmp:
            package = Path(tmp) / 'fixture_schedules'
            package.mkdir()
            (package / '__init__.py').write_text('')
            (package / 'one.py').write_text('from dove import Schedule\nfrom datetime import timedelta\nschedule = Schedule(name="found", job_factory=lambda: None, every=timedelta(seconds=1))\n')
            sys.path.insert(0, tmp)
            try:
                self.assertEqual([s.name for s in discover_schedules(importlib.import_module('fixture_schedules'))], ['found'])
            finally:
                sys.path.remove(tmp)
                for name in list(sys.modules):
                    if name.startswith('fixture_schedules'): del sys.modules[name]

    def test_disabled_and_shutdown(self):
        self.app.config = {'scheduler': {'enabled': False}}
        self.app.schedules = [self.schedule(run_on_start=True)]
        self.app.start()
        self.assertIsNone(self.app._scheduler)
        self.app.stop()
        self.app.config = {}
        self.app.start()
        scheduler = self.app._scheduler
        self.app.stop()
        self.assertIsNone(scheduler.thread)

if __name__ == '__main__': unittest.main()
