"""A queue of conversions, saved to disk so it survives a restart.

Each job keeps a copy of the settings it was added with, so the same book can be queued
with different voices. The queue is run by one background thread (JobQueue.run) while the
GUI reads it; every access goes through the lock.
"""

import json
import threading
import time
import traceback
import uuid
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

from .model import Stopped
from .settings import TtsSettings

QUEUED, RUNNING, DONE, FAILED = "queued", "running", "done", "failed"


@dataclass
class Job:
    source: str                   # .txt/.md file or book folder
    out_dir: str
    settings: dict                # TtsSettings as a dict
    mode: str = "m4b"
    bitrate: str = "128k"
    into_folder: bool = False
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    status: str = QUEUED
    progress: float = 0.0         # 0..1
    message: str = ""
    outputs: list[str] = field(default_factory=list)
    added: float = field(default_factory=time.time)
    started: float | None = None
    finished: float | None = None

    @property
    def name(self) -> str:
        return Path(self.source).name

    def tts_settings(self) -> TtsSettings:
        known = {f.name for f in fields(TtsSettings)}
        s = {k: v for k, v in self.settings.items() if k in known}
        if "dictionaries" not in s and self.settings.get("dictionary"):  # queued before multiple
            s["dictionaries"] = [self.settings["dictionary"]]
        return TtsSettings(**s)

    @classmethod
    def from_dict(cls, d: dict) -> "Job":
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in d.items() if k in known})


class JobQueue:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.lock = threading.RLock()
        self.jobs: list[Job] = []
        self.load()

    # ── Persistence ──────────────────────────────────────────────────────────

    def load(self):
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = []
        jobs = [Job.from_dict(d) for d in data]
        for job in jobs:
            if job.status == RUNNING:  # the program closed mid-job; finished chapters are cached
                job.status, job.message = QUEUED, "Interrupted – resumes from the last finished chapter"
        with self.lock:
            self.jobs = jobs

    def save(self):
        with self.lock:
            data = [asdict(j) for j in self.jobs]
        try:
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
            tmp.replace(self.path)
        except OSError as e:
            print(f"Couldn't save the queue: {e}")

    # ── Editing ──────────────────────────────────────────────────────────────

    def snapshot(self) -> list[Job]:
        """Copies of the jobs, safe to read while the queue runs."""
        with self.lock:
            return [Job.from_dict(asdict(j)) for j in self.jobs]

    def get(self, job_id: str) -> Job | None:
        with self.lock:
            return next((j for j in self.jobs if j.id == job_id), None)

    def add(self, job: Job) -> bool:
        """Add a job, unless the same conversion is already waiting or running."""
        with self.lock:
            for j in self.jobs:
                if j.status in (QUEUED, RUNNING) and (j.source, j.out_dir, j.mode, j.settings) == \
                        (job.source, job.out_dir, job.mode, job.settings):
                    return False
            self.jobs.append(job)
        self.save()
        return True

    def remove(self, job_id: str) -> bool:
        """Remove a job (not the running one)."""
        with self.lock:
            job = self.get(job_id)
            if job is None or job.status == RUNNING:
                return False
            self.jobs.remove(job)
        self.save()
        return True

    def move(self, job_id: str, delta: int):
        with self.lock:
            job = self.get(job_id)
            if job is None:
                return
            i = self.jobs.index(job)
            j = max(0, min(len(self.jobs) - 1, i + delta))
            self.jobs.insert(j, self.jobs.pop(i))
        self.save()

    def retry(self, job_id: str):
        with self.lock:
            job = self.get(job_id)
            if job is None or job.status == RUNNING:
                return
            job.status, job.progress, job.message, job.outputs = QUEUED, 0.0, "", []
            job.started = job.finished = None
        self.save()

    def clear_finished(self):
        with self.lock:
            self.jobs = [j for j in self.jobs if j.status not in (DONE, FAILED)]
        self.save()

    def pending(self) -> int:
        with self.lock:
            return sum(j.status == QUEUED for j in self.jobs)

    # ── Running ──────────────────────────────────────────────────────────────

    def _claim_next(self) -> Job | None:
        with self.lock:
            job = next((j for j in self.jobs if j.status == QUEUED), None)
            if job is not None:
                job.status, job.progress, job.message = RUNNING, 0.0, "Starting…"
                job.started, job.finished = time.time(), None
        if job is not None:
            self.save()
        return job

    def _set(self, job: Job, **changes):
        with self.lock:
            for k, v in changes.items():
                setattr(job, k, v)

    def run(self, stop_event: threading.Event | None = None):
        """Convert queued jobs, top to bottom, until none are left or stop_event is set.

        Jobs added while it runs are picked up too.
        """
        from .epub2tts_kokoro import ensure_punkt
        from .render import render_book
        from .sources import load_book
        ensure_punkt()
        count = 0
        while not (stop_event is not None and stop_event.is_set()):
            job = self._claim_next()
            if job is None:
                break
            count += 1
            print(f"\n=== {job.name} ===")
            t = time.time()

            def progress(fraction, job=job):
                self._set(job, progress=fraction,
                          message="Encoding…" if fraction >= 1 else f"{fraction:.0%}")
            try:
                outputs = render_book(load_book(Path(job.source)), job.tts_settings(), Path(job.out_dir),
                                      job.mode, job.bitrate, stop_event, job.into_folder, progress)
            except Stopped:
                self._set(job, status=QUEUED,
                          message="Stopped – resumes from the last finished chapter")
                print("Stopped. Finished chapters are kept – start the queue again to resume.")
            except Exception as e:
                self._set(job, status=FAILED, message=str(e).strip().splitlines()[-1] if str(e).strip() else
                          type(e).__name__, finished=time.time())
                print(f"[ERROR] {job.name}: {e}")
                if not isinstance(e, (ValueError, FileNotFoundError, RuntimeError)):
                    print(traceback.format_exc())
            else:
                minutes = (time.time() - t) / 60
                self._set(job, status=DONE, progress=1.0, outputs=[str(o) for o in outputs],
                          message=f"Done in {minutes:.1f} min", finished=time.time())
                print(f"Done in {minutes:.1f} min")
            self.save()
        return count
