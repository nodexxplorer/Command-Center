from pydantic import BaseModel


class HealthResponse(BaseModel):
    status: str
    service: str
    environment: str


class ReadinessResponse(BaseModel):
    status: str
    database: str
    redis: str
    kill_switch_enabled: bool
    dry_run_mode: bool
