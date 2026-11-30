import asyncio
import tempfile
import unittest
from pathlib import Path
from threading import Event
from unittest.mock import patch

from dove import Dove, Job
from dove.cli import create_project
from dove.databases import Databases


class DoveTests(unittest.TestCase):
    def test_immediate_execution_and_retries(self):
        app = Dove()
        class Flaky(Job):
            max_retries = 2
            def __init__(self, failures):
                self.failures = failures
                self.calls = 0
            def run(self):
                self.calls += 1
                if self.calls <= self.failures:
                    raise ValueError('bad job')
                return self.databases
        job = Flaky(2)
        self.assertEqual(job.name, 'Flaky')
        self.assertIs(app.run(job), app.databases)
        self.assertEqual(job.calls, 3)
        job = Flaky(3)
        with self.assertRaisesRegex(ValueError, 'bad job'):
            app.run(job)
        self.assertEqual(job.calls, 3)

    def test_fifo_status_and_failure(self):
        app = Dove()
        started, release = Event(), Event()
        order = []
        class Example(Job):
            def __init__(self, number):
                self.number = number
            def run(self):
                order.append(self.number)
                if self.number == 1:
                    started.set()
                    release.wait(3)
                if self.number == 3:
                    raise ValueError('bad job')
                return self.number
        records = [app.submit(Example(i)) for i in (1, 2, 3)]
        self.assertTrue(all(r['status'] == 'queued' for r in records))
        app._worker.start()
        try:
            self.assertTrue(started.wait(3))
            self.assertEqual(app.status(records[0]['id'])['status'], 'running')
            self.assertEqual(app.status(records[1]['id'])['status'], 'queued')
            release.set()
            app._queue.join()
            self.assertEqual(order, [1, 2, 3])
            self.assertEqual(app.status(records[1]['id'])['result'], 2)
            self.assertEqual(app.status(records[1]['id'])['status'], 'completed')
            self.assertEqual(app.status(records[2]['id'])['status'], 'failed')
            self.assertIn('bad job', app.status(records[2]['id'])['error'])
            self.assertIsNone(app.status('unknown'))
        finally:
            release.set()
            app._worker.stop()

    def test_queued_retries(self):
        app = Dove()
        class Flaky(Job):
            max_retries = 1
            def __init__(self):
                self.calls = 0
            def run(self):
                self.calls += 1
                if self.calls == 1:
                    raise RuntimeError("try again")
                return "ok"
        job = Flaky()
        app._worker.start()
        try:
            record = app.submit(job)
            app._queue.join()
            self.assertEqual(job.calls, 2)
            self.assertEqual(app.status(record['id'])['result'], 'ok')
            self.assertEqual(app.status(record['id'])['status'], 'completed')
        finally:
            app._worker.stop()

    def test_mongodb_disabled_and_client_reuse(self):
        async def run():
            app = Dove()
            app.config = {'mongodb': {'enabled': False}}
            with patch('dove.databases.registry.create_client') as create:
                async with app.api.router.lifespan_context(app.api):
                    create.assert_not_called()
        asyncio.run(run())
        with patch('dove.databases.registry.create_client') as create:
            registry = Databases()
            registry.register_mongodb('one', 'mongodb://example', 'one')
            registry.register_mongodb('two', 'mongodb://example', 'two')
            create.assert_called_once_with('mongodb://example')
            registry.close()
            create.return_value.close.assert_called_once()

    def test_project_creation_and_no_overwrite(self):
        expected = {'app.py', 'dove.toml', 'README.md', 'interfaces/__init__.py',
                    'interfaces/api/__init__.py', 'interfaces/api/main.py',
                    'interfaces/connectors/__init__.py', 'execution/__init__.py',
                    'execution/jobs/__init__.py', 'execution/jobs/example.py',
                    'execution/services/__init__.py', 'execution/schedules/__init__.py',
                    '.gitignore'}
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / 'demo_backend'
            create_project(target)
            files = [p for p in target.rglob('*') if p.is_file()]
            self.assertEqual({str(p.relative_to(target)) for p in files}, expected)
            directories = {str(p.relative_to(target)) for p in target.rglob('*') if p.is_dir()}
            self.assertEqual(directories, {'interfaces', 'interfaces/api', 'interfaces/connectors',
                                           'execution', 'execution/jobs', 'execution/services',
                                           'execution/schedules', 'databases', 'databases/database'})
            self.assertTrue((target / 'databases' / 'database').is_dir())
            self.assertFalse((target / 'databases' / '__init__.py').exists())
            self.assertEqual(list((target / 'databases' / 'database').iterdir()), [])
            self.assertIn('/databases/database/', (target / '.gitignore').read_text().splitlines())
            self.assertIn('/.dove/', (target / '.gitignore').read_text().splitlines())
            for path in files:
                content = (str(path.relative_to(target)) + path.read_text()).lower()
                for forbidden in ('instagram', 'spotify', 'poloniex', 'mosaem', 'novel', 'topic_page', 'bidirectional'):
                    self.assertNotIn(forbidden, content)
            with self.assertRaises(ValueError):
                create_project(target)

if __name__ == '__main__':
    unittest.main()
