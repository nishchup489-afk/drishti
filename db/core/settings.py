"""PostgreSQL settings shared by workers and migrations."""

from pydantic_settings import BaseSettings, SettingsConfigDict


"""
database_url = your database url 
debug = true , more logs 



db_pool_size = number of db connection managed by sqlalchemy in one connection pool 
db_max_overflow = number of temporary db connection that can be created when all persistent conn are oqupied 
db_pool_timeout_seconds = workers deadline to setup a db connection 
db_pool_recycle_seconds = replaces db connection that are older than 1800 seconds

"""

class DatabaseSettings(BaseSettings):
    database_url: str = "postgresql+asyncpg://127.0.0.1/drishti"
    debug: bool = False
    db_pool_size: int = 2
    db_max_overflow: int = 2
    db_pool_timeout_seconds: float = 30
    db_pool_recycle_seconds: int = 1800

    model_config = SettingsConfigDict(
        env_file=(".env", "config/.env"),
        env_file_encoding="utf-8",
        extra="ignore",
        hide_input_in_errors=True,
    )
