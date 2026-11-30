"""Schedule definitions and the server's background scheduling runtime."""
import logging
import math
from datetime import datetime, timedelta, timezone as utc_timezone
from threading import Event, Thread
from uuid import uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from .execution import Job

UTC = utc_timezone.utc
log = logging.getLogger("dove.scheduler")


def _utc(value):
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _field(text, low, high, sunday=False):
    values = set()
    for part in text.split(","):
        base, sep, step_text = part.partition("/")
        if sep and (not step_text.isdigit() or int(step_text) < 1):
            raise ValueError("invalid cron step")
        step = int(step_text) if sep else 1
        if base == "*":
            start, end = low, high
        elif "-" in base:
            pieces = base.split("-")
            if len(pieces) != 2 or not all(p.isdigit() for p in pieces):
                raise ValueError("invalid cron range")
            start, end = map(int, pieces)
        elif base.isdigit() and not sep:
            start = end = int(base)
        else:
            raise ValueError("invalid cron field")
        if start < low or end > high or start > end:
            raise ValueError("cron value out of range")
        values.update(range(start, end + 1, step))
    if sunday and 7 in values:
        values.add(0)
    return values


class Schedule:
    def __init__(self, *, name, job_factory, every=None, cron=None, timezone="UTC", run_on_start=False):
        if not isinstance(name, str) or not name.strip():
            raise ValueError("Schedule name must be a non-empty string")
        if not callable(job_factory):
            raise ValueError(f"Schedule {name}: job_factory must be callable")
        if (every is None) == (cron is None):
            raise ValueError(f"Schedule {name}: exactly one of every or cron is required")
        if every is not None and (not isinstance(every, timedelta) or every <= timedelta(0)):
            raise ValueError(f"Schedule {name}: every must be a positive timedelta")
        if not isinstance(run_on_start, bool):
            raise ValueError(f"Schedule {name}: run_on_start must be a boolean")
        try:
            self.zone = ZoneInfo(timezone)
        except (ZoneInfoNotFoundError, ValueError, TypeError) as error:
            raise ValueError(f"Schedule {name}: invalid IANA timezone {timezone!r}") from error
        self.fields = None
        if cron is not None:
            try:
                parts = cron.split()
                if len(parts) != 5:
                    raise ValueError("expected five fields")
                self.fields = [_field(p, *bounds) for p, bounds in zip(parts, [(0, 59), (0, 23), (1, 31), (1, 12), (0, 7, True)])]
                self.day_any, self.weekday_any = parts[2] == "*", parts[4] == "*"
                # Reject dates that can never occur, rather than failing in the runtime.
                if not any(datetime(y, m, d).day in self.fields[2] for y in (2024, 2025) for m in self.fields[3] for d in range(1, 29) if d in self.fields[2]) and not any(m in (1, 3, 5, 7, 8, 10, 12) and 31 in self.fields[2] or m != 2 and 30 in self.fields[2] or m == 2 and 29 in self.fields[2] for m in self.fields[3]):
                    if self.weekday_any:
                        raise ValueError("impossible calendar date")
            except (AttributeError, ValueError) as error:
                raise ValueError(f"Schedule {name}: invalid cron expression {cron!r}: {error}") from error
        self.name, self.job_factory, self.every, self.cron = name, job_factory, every, cron
        self.timezone, self.run_on_start = timezone, run_on_start

    def next_after(self, moment):
        moment = _utc(moment)
        if self.every:
            return moment + self.every
        candidate = moment.replace(second=0, microsecond=0) + timedelta(minutes=1)
        # Iterate UTC, preserving both occurrences of a repeated local minute at DST end.
        for _ in range(60 * 24 * 366 * 8):
            local = candidate.astimezone(self.zone)
            minute, hour, day, month, weekday = self.fields
            dom = local.day in day
            dow = (local.weekday() + 1) % 7 in weekday
            day_match = (dom and dow) if self.day_any or self.weekday_any else (dom or dow)
            if local.minute in minute and local.hour in hour and local.month in month and day_match:
                return candidate
            candidate += timedelta(minutes=1)
        raise ValueError(f"Schedule {self.name}: no cron occurrence within eight years")

    def advance(self, scheduled, now):
        if self.every:
            count = math.floor((now - scheduled) / self.every) + 1
            return scheduled + count * self.every
        return self.next_after(now)


def validate_schedules(schedules):
    names = set()
    for schedule in schedules:
        if schedule.name in names:
            raise ValueError(f"Duplicate schedule name: {schedule.name}")
        names.add(schedule.name)
    return schedules


class MemoryState:
    def __init__(self):
        self.records = {}

    def initialize(self, name, next_time, now):
        self.records.setdefault(name, dict(name=name, previous_scheduled_time=None, next_scheduled_time=next_time, last_submitted_job_id=None, last_error=None, paused=False, lease_owner=None, lease_expiration=None, updated_at=now))

    def claim(self, name, owner, now, expiry):
        record = self.records[name]
        if record['paused'] or _utc(record['next_scheduled_time']) > now or (record['lease_owner'] and record['lease_expiration'] > now):
            return None
        record.update(lease_owner=owner, lease_expiration=expiry, updated_at=now)
        return dict(record)

    def update(self, name, owner, values):
        record = self.records[name]
        if record['lease_owner'] != owner:
            return False
        record.update(values)
        return True


class MongoState:
    def __init__(self, collection):
        self.collection = collection
        collection.create_index("name", unique=True)

    def initialize(self, name, next_time, now):
        try:
            self.collection.update_one({"name": name}, {"$setOnInsert": dict(name=name, previous_scheduled_time=None, next_scheduled_time=next_time, last_submitted_job_id=None, last_error=None, paused=False, lease_owner=None, lease_expiration=None, updated_at=now)}, upsert=True)
        except DuplicateKeyError:
            pass

    def claim(self, name, owner, now, expiry):
        return self.collection.find_one_and_update({"name": name, "paused": False, "next_scheduled_time": {"$lte": now}, "$or": [{"lease_owner": None}, {"lease_expiration": {"$lte": now}}]}, {"$set": {"lease_owner": owner, "lease_expiration": expiry, "updated_at": now}}, return_document=ReturnDocument.AFTER)

    def update(self, name, owner, values):
        return bool(self.collection.update_one({"name": name, "lease_owner": owner}, {"$set": values}).matched_count)


class Scheduler:
    def __init__(self, app, schedules, state=None, poll_interval=1, clock=None):
        if isinstance(poll_interval, bool) or not isinstance(poll_interval, (int, float)) or not math.isfinite(poll_interval) or poll_interval <= 0:
            raise ValueError("scheduler.poll_interval_seconds must be a positive number")
        self.app, self.schedules = app, validate_schedules(schedules)
        self.state = state if state is not None else MemoryState()
        self.poll_interval, self.clock = poll_interval, clock or (lambda: datetime.now(UTC))
        self.owner = uuid4().hex
        self.lease_duration = timedelta(seconds=max(30, poll_interval * 3))
        self.active = {}
        self.stop_event = Event()
        self.thread = None
        now = _utc(self.clock())
        for schedule in schedules:
            self.state.initialize(schedule.name, now if schedule.run_on_start else schedule.next_after(now), now)

    def tick(self):
        now = _utc(self.clock())
        for schedule in self.schedules:
            try:
                self._tick_schedule(schedule, now)
            except Exception:
                log.exception("Schedule %s failed", schedule.name)

    def _tick_schedule(self, schedule, now):
        name = schedule.name
        if name in self.active:
            status = self.app.status(self.active[name])
            if status and status['status'] in ('queued', 'running'):
                if not self.state.update(name, self.owner, {'lease_expiration': now + self.lease_duration, 'updated_at': now}):
                    log.error("Schedule %s lost its lease while a job was active", name)
                    del self.active[name]
                return
            finished = {'lease_owner': None, 'lease_expiration': None, 'updated_at': now}
            if status and status['status'] == 'failed':
                finished['last_error'] = status.get('error')
            self.state.update(name, self.owner, finished)
            del self.active[name]
        record = self.state.claim(name, self.owner, now, now + self.lease_duration)
        if not record:
            return
        scheduled = _utc(record['next_scheduled_time'])
        values = {'previous_scheduled_time': scheduled, 'next_scheduled_time': schedule.advance(scheduled, now), 'updated_at': now, 'last_error': None}
        try:
            job = schedule.job_factory()
            if not isinstance(job, Job):
                raise TypeError("job_factory must return a Dove Job")
            result = self.app.submit(job)
            values['last_submitted_job_id'] = result['id']
            self.active[name] = result['id']
        except Exception as error:
            values.update(last_error=f"{type(error).__name__}: {error}", lease_owner=None, lease_expiration=None)
            log.exception("Schedule %s could not submit a job", name)
        self.state.update(name, self.owner, values)

    def start(self):
        if self.thread is not None:
            raise RuntimeError("Scheduler is already running")
        self.stop_event.clear()
        def run():
            while not self.stop_event.is_set():
                self.tick()
                self.stop_event.wait(self.poll_interval)
        self.thread = Thread(target=run, name="dove-scheduler", daemon=True)
        self.thread.start()

    def stop(self):
        if self.thread is not None:
            self.stop_event.set()
            self.thread.join()
            self.thread = None
        # Worker is drained by Dove before leases are released.

    def release(self):
        now = _utc(self.clock())
        for name in list(self.active):
            self.state.update(name, self.owner, {'lease_owner': None, 'lease_expiration': None, 'updated_at': now})
        self.active.clear()
