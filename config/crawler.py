from dataclasses import dataclass


DEFAULT_USER_AGENT = "DevelopersEyeBot"


"""
batch size      = how many jobs can a worker claim in one database query. LIMITED BY HOW MANY SLOTS ARE FREE. def = 5
concurrency     = how many jobs a worker can run at a time. def = 2. means the worker will claim only only 2 jobs at a time even though that batch size is 5 
lease_seconds   = If a job is claimed worker reserve it for default 5 min. If it crash , can be recovered after lease expire 
job_timeout_sec = The worker's job deadline. def = 4 min. if times out worker tried to record failure and schedule a retry
  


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
