"""Command line entry point."""
import argparse
import importlib
from importlib import resources
import pkgutil
from pathlib import Path
import shutil
import sys
import tomllib


def create_project(name):
    destination = Path(name)
    if destination.exists() and (not destination.is_dir() or any(destination.iterdir())):
        raise ValueError(f"Destination is not an empty directory: {destination}")
    destination.mkdir(parents=True, exist_ok=True)
    template = resources.files("dove.template")

    def copy(source, target):
        for item in source.iterdir():
            if item.name == "__pycache__" or item.name.endswith((".pyc", ".pyo")):
                continue
            if source == template and item.name == "__init__.py":
                continue
            output = target / item.name
            if item.is_dir():
                output.mkdir(exist_ok=True)
                copy(item, output)
            else:
                with item.open("rb") as src, output.open("wb") as dst:
                    shutil.copyfileobj(src, dst)
    copy(template, destination)
    (destination / "databases" / "database").mkdir(parents=True, exist_ok=True)
    return destination


def _import_module(name):
    try:
        return importlib.import_module(name)
    except Exception as error:
        raise RuntimeError(f"Failed to import module {name}: {error}") from error


def discover_schedules(package):
    from .scheduler import Schedule, validate_schedules
    schedules = []
    seen = set()
    def visit(module):
        for value in vars(module).values():
            if isinstance(value, Schedule) and id(value) not in seen:
                schedules.append(value)
                seen.add(id(value))
        for info in pkgutil.iter_modules(module.__path__, module.__name__ + ".") if hasattr(module, "__path__") else ():
            visit(_import_module(info.name))
    visit(package)
    return validate_schedules(schedules)


def serve(host=None, port=None, no_mongo=False, no_scheduler=False):
    project = Path.cwd()
    if not (project / "app.py").is_file() or not (project / "dove.toml").is_file():
        raise ValueError("Run dove serve from a project containing app.py and dove.toml")
    sys.path.insert(0, str(project))
    with (project / "dove.toml").open("rb") as source:
        config = tomllib.load(source)
    if no_mongo:
        config.setdefault("mongodb", {})["enabled"] = False
    if no_scheduler:
        config.setdefault("scheduler", {})["enabled"] = False
    application = _import_module("app").app
    application.config = config
    from .databases.process import MongoProcess
    mongo = MongoProcess(project, config.get("mongodb", {}))
    try:
        mongo.start()
        for package_name in ("interfaces.api", "execution.jobs"):
            package = _import_module(package_name)
            def discover(package):
                for info in pkgutil.iter_modules(package.__path__, package.__name__ + "."):
                    module = _import_module(info.name)
                    if info.ispkg:
                        discover(module)
            discover(package)
        application.schedules = discover_schedules(_import_module("execution.schedules"))
        print(f"Discovered {len(application.schedules)} schedules: {', '.join(s.name for s in application.schedules) or '(none)'}", flush=True)
        application.start()
        server = config.get("server", {})
        server_host = host if host is not None else server.get("host", "127.0.0.1")
        server_port = port if port is not None else server.get("port", 8000)
        print(f"Starting FastAPI at http://{server_host}:{server_port}", flush=True)
        import uvicorn
        uvicorn.run(application.api, host=server_host, port=server_port)
    finally:
        try:
            application.stop()
        finally:
            mongo.stop()


def main(argv=None):
    parser = argparse.ArgumentParser(prog="dove", description="Build and run Dove projects.")
    commands = parser.add_subparsers(dest="command")
    create = commands.add_parser("create", help="Create a project")
    create.add_argument("project_name")
    run = commands.add_parser("serve", help="Run a project")
    run.add_argument("--host")
    run.add_argument("--port", type=int)
    run.add_argument("--no-mongo", action="store_true", help="Disable MongoDB for this run")
    run.add_argument("--no-scheduler", action="store_true", help="Disable the scheduler for this run")
    args = parser.parse_args(argv)
    try:
        if args.command == "create":
            destination = create_project(args.project_name)
            print(f"Created project at {destination}\n\nNext:\n  cd {destination}\n  dove serve")
        elif args.command == "serve":
            serve(args.host, args.port, args.no_mongo, no_scheduler=True) if args.no_scheduler else serve(args.host, args.port, args.no_mongo)
        else:
            parser.print_help()
    except (ValueError, OSError, RuntimeError) as error:
        parser.exit(1, f"dove: {error}\n")
