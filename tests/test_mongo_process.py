import asyncio
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from dove import Dove, Job
from dove.cli import main, serve
from dove.databases.process import MongoProcess


class MongoProcessTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.settings = {'enabled': True, 'managed': True, 'host': '127.0.0.1', 'port': 27019, 'dbpath': 'db/data', 'startup_timeout': 1}

    def test_disabled_and_external_do_not_probe_or_start(self):
        for settings in ({'enabled': False}, {'enabled': True, 'managed': False}):
            runtime = MongoProcess(self.root, settings)
            with patch.object(runtime, '_ready') as ready, patch('dove.databases.process.subprocess.Popen') as popen:
                runtime.start()
                runtime.stop()
                ready.assert_not_called()
                popen.assert_not_called()

    def test_existing_server_is_reused_and_not_stopped(self):
        runtime = MongoProcess(self.root, self.settings)
        with patch.object(runtime, '_ready', return_value=True), patch('dove.databases.process.subprocess.Popen') as popen:
            runtime.start()
            runtime.stop()
            popen.assert_not_called()

    def test_start_resolves_path_and_stops_exact_child(self):
        runtime = MongoProcess(self.root, self.settings)
        child = MagicMock()
        child.poll.return_value = None
        with patch.object(runtime, '_ready', side_effect=[False, True]), patch('dove.databases.process.shutil.which', return_value='/usr/bin/mongod'), patch('dove.databases.process.subprocess.Popen', return_value=child) as popen:
            runtime.start()
            self.assertTrue((self.root / 'db/data').is_dir())
            self.assertEqual(popen.call_args.args[0], ['/usr/bin/mongod', '--dbpath', str(self.root / 'db/data'), '--bind_ip', '127.0.0.1', '--port', '27019'])
            runtime.stop()
            child.terminate.assert_called_once()
            child.wait.assert_called_once_with(timeout=5)

    def test_forced_termination_only_for_child(self):
        runtime = MongoProcess(self.root, self.settings)
        child = MagicMock()
        child.poll.return_value = None
        child.wait.side_effect = [subprocess.TimeoutExpired('mongod', 5), 0]
        runtime.process = child
        runtime.stop()
        child.terminate.assert_called_once()
        child.kill.assert_called_once()

    def test_missing_executable_actionable(self):
        runtime = MongoProcess(self.root, self.settings)
        with patch.object(runtime, '_ready', return_value=False), patch('dove.databases.process.shutil.which', return_value=None):
            with self.assertRaisesRegex(RuntimeError, 'Install MongoDB Server'):
                runtime.start()

    def test_exit_reports_log_and_filesystem_advice(self):
        runtime = MongoProcess(self.root, self.settings)
        child = MagicMock()
        child.poll.return_value = 42
        def launch(*args, **kwargs):
            kwargs['stdout'].write('dbpath locking error')
            kwargs['stdout'].flush()
            return child
        with patch.object(runtime, '_ready', return_value=False), patch('dove.databases.process.shutil.which', return_value='mongod'), patch('dove.databases.process.subprocess.Popen', side_effect=launch):
            with self.assertRaisesRegex(RuntimeError, '(?s)status 42.*dbpath locking error.*native Linux'):
                runtime.start()
            child.wait.assert_called_once()
            child.terminate.assert_not_called()

    def test_timeout_stops_child(self):
        runtime = MongoProcess(self.root, self.settings)
        child = MagicMock()
        child.poll.return_value = None
        with patch.object(runtime, '_ready', return_value=False), patch('dove.databases.process.shutil.which', return_value='mongod'), patch('dove.databases.process.subprocess.Popen', return_value=child), patch('dove.databases.process.time.monotonic', side_effect=[0, 2]):
            with self.assertRaisesRegex(RuntimeError, 'startup timeout'):
                runtime.start()
            child.terminate.assert_called_once()

    def test_external_connects_and_disabled_explains(self):
        async def check():
            app = Dove()
            app.config = {'mongodb': {'enabled': True, 'managed': False, 'uri': 'mongodb://external', 'database': 'test'}}
            with patch.object(app.databases, 'register_mongodb') as register, patch('dove.databases.process.subprocess.Popen') as popen:
                async with app.api.router.lifespan_context(app.api):
                    register.assert_called_once_with('default', 'mongodb://external', 'test')
                popen.assert_not_called()
            app.config = {'mongodb': {'enabled': False}}
            class Example(Job):
                def run(self):
                    return self.database('default')
            async with app.api.router.lifespan_context(app.api):
                with self.assertRaisesRegex(RuntimeError, 'MongoDB is disabled'):
                    app.run(Example())
        asyncio.run(check())

    def test_no_mongo_flag_and_no_reload(self):
        with patch('dove.cli.serve') as run:
            main(['serve', '--no-mongo', '--port', '1234'])
            run.assert_called_once_with(None, 1234, True)
        (self.root / 'app.py').touch()
        (self.root / 'dove.toml').write_text('[mongodb]\nenabled = true\n')
        app = Dove()
        package = MagicMock()
        package.__path__ = []
        package.__name__ = "example"
        def load(name):
            return MagicMock(app=app) if name == 'app' else package
        with patch('dove.cli.Path.cwd', return_value=self.root), patch('dove.cli._import_module', side_effect=load), patch('dove.cli.pkgutil.iter_modules', return_value=[]), patch('dove.databases.process.MongoProcess.start') as start, patch('uvicorn.run') as run:
            serve(no_mongo=True)
            self.assertFalse(app.config['mongodb']['enabled'])
            start.assert_called_once()
            self.assertNotIn('reload', run.call_args.kwargs)


if __name__ == '__main__':
    unittest.main()
