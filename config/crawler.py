from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from types import MappingProxyType


DEFAULT_USER_AGENT = "DevelopersEyeBot"

# Raw responses go here, next to the config package, whatever the working directory is.
WARC_DIRECTORY = Path(__file__).resolve().parents[1] / "data" / "warc"
# A worker starts a new WARC file once its current one has reached this size.
WARC_MAX_FILE_BYTES = 1_000_000_000

# A 304 is trusted until the last full download is this old (ADR-0059).
FULL_DOWNLOAD_PERIOD = timedelta(days=15)

# `drishti raw clean` may delete an original this long after a newer one replaced it (ADR-0060).
REPLACED_ORIGINAL_PERIOD = timedelta(days=30)


"""
batch size      = how many jobs can a worker claim in one database query. LIMITED BY HOW MANY SLOTS ARE FREE. def = 5
concurrency     = how many jobs a worker can run at a time. def = 2. means the worker will claim only only 2 jobs at a time even though that batch size is 5 
lease_seconds   = If a job is claimed worker reserve it for default 5 min. If it crash , can be recovered after lease expire 
job_timeout_sec = The worker's job deadline. def = 4 min. if times out worker tried to record failure and schedule a retry
poll_seconds    = the interval between waiting to claim a new job when all jobs are already occupied. 
source_id       = crawl specific source 
forever         = should work indifinately 




prehistoric tests ;

batch size :    1/5/20/40  -> 4.7/37.9/40.2(peak)/37.0    
    | 20+ batch size was giving the best crawl rate. however we will be doing it by **concurrency / 2 and never below 5**
concurrency :    3.2 / 40 -> 2/40 (peak)
    | for best performance we use 40 and batch size 20 
poll_seconds :  1.0/0.2 -> 37.4/37.4 
    | low effect, use based on rate limited mode


for now 2 workers with this config is best 

DB_POOL_SIZE=5 DB_MAX_OVERFLOW=5 \
python -m crawler.worker.runner --forever \
  --concurrency 40 --batch-size 20 --poll-seconds 1.0 \
  --min-interval-seconds 2 --lease-seconds 300 --job-timeout-seconds 240


"""

@dataclass(frozen=True, slots=True)
class RunnerConfig:
    batch_size: int = 5
    concurrency: int = 2
    lease_seconds: int = 300
    job_timeout_seconds: int = 240
    poll_seconds: float = 1.0
    source_id: int | None = None
    forever: bool = False

    def __post_init__(self) -> None:
        if self.batch_size < 1:
            raise ValueError("batch_size must be >= 1")
        if self.concurrency < 1:
            raise ValueError("concurrency must be >= 1")
        if self.lease_seconds < 30:
            raise ValueError("lease_seconds must be >= 30")
        if self.job_timeout_seconds <= 0:
            raise ValueError("job_timeout_seconds must be positive")
        if self.job_timeout_seconds > self.lease_seconds - 15:
            raise ValueError(
                "job_timeout_seconds must leave at least 15 seconds "
                "before lease expiration for finalization"
            )
        if self.poll_seconds <= 0:
            raise ValueError("poll_seconds must be positive")
        if self.source_id is not None and self.source_id <= 0:
            raise ValueError("source_id must be positive")


"""
Run modes: named presets for the crawler runner (python -m crawler.worker.runner --balanced).
Source of the numbers: config/docs/recommended_settings.md. Edit both together when the benchmarks change.

workers              = runner processes to start; None means cores - MAX_MODE_SPARE_CORES (never below 1)
min_interval_seconds = per-host politeness gap (--min-interval-seconds)
db_pool_size / db_max_overflow = Postgres connections per worker (DB_POOL_SIZE / DB_MAX_OVERFLOW)

Every mode keeps RunnerConfig's lease_seconds (300) and job_timeout_seconds (240).
Precedence: explicit flag > mode value > RunnerConfig default.
"""

# Leave one core for Postgres and one for the indexer.
MAX_MODE_SPARE_CORES = 2
# Focused mode should run one slot per host in scope. Until the runner counts the
# hosts at startup, it assumes a handful.
FOCUSED_MODE_HOSTS = 5


@dataclass(frozen=True, slots=True)
class RunMode:
    workers: int | None
    concurrency: int
    batch_size: int
    min_interval_seconds: float
    poll_seconds: float
    db_pool_size: int
    db_max_overflow: int


RUN_MODES: MappingProxyType[str, RunMode] = MappingProxyType({
    # Default for normal crawls and the 10M/week run. Measured 45 pages/s.
    "balanced": RunMode(workers=2, concurrency=40, batch_size=20, min_interval_seconds=2.0,
                        poll_seconds=1.0, db_pool_size=5, db_max_overflow=5),
    # 2 cores, 4 GB. About 15 pages/s on real pages.
    "low-end": RunMode(workers=1, concurrency=20, batch_size=10, min_interval_seconds=2.0,
                       poll_seconds=1.0, db_pool_size=3, db_max_overflow=2),
    # Sites answering 429/403/challenges. The doc allows 1-2 workers; more hosts help, more workers don't.
    "polite": RunMode(workers=1, concurrency=30, batch_size=10, min_interval_seconds=5.0,
                      poll_seconds=0.5, db_pool_size=5, db_max_overflow=5),
    # Typical response 1-2 s: pages/s is about concurrency / (latency + 0.15 s).
    "slow-sites": RunMode(workers=2, concurrency=60, batch_size=30, min_interval_seconds=2.0,
                          poll_seconds=1.0, db_pool_size=5, db_max_overflow=5),
    # One large site or a handful of hosts: one slot per host, batch min(5, hosts).
    "focused": RunMode(workers=1, concurrency=FOCUSED_MODE_HOSTS, batch_size=min(5, FOCUSED_MODE_HOSTS),
                       min_interval_seconds=2.0, poll_seconds=0.5, db_pool_size=2, db_max_overflow=2),
    # 8+ cores and 300+ busy hosts. Needs max_connections >= workers x 10 + 20.
    "max": RunMode(workers=None, concurrency=40, batch_size=20, min_interval_seconds=2.0,
                   poll_seconds=1.0, db_pool_size=5, db_max_overflow=5),
    # Today's CLI defaults: slow enough to read the logs.
    "dev": RunMode(workers=1, concurrency=2, batch_size=5, min_interval_seconds=2.0,
                   poll_seconds=1.0, db_pool_size=2, db_max_overflow=2),
})
