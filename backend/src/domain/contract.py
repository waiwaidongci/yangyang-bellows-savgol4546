"""Input contract for 手风琴维修风箱保压复测."""
from pydantic import BaseModel, ConfigDict, Field


SLUG = 'yangyang-bellows-savgol'
TITLE = '手风琴维修风箱保压复测'
METHOD = 'Savitzky–Golay 局部多项式滤波'
TEAM = '合簧乐器修护铺的三人手风琴检修台'
WORKFLOW = '每台手风琴封住音路后测一段低压台架保压曲线，旧表按单点落差派复测容易被轻触噪声打断，复测人员也无法从整段截图定位起止秒。'
DOWNSTREAM = '交接平滑压力、下降率和连续可疑区段，按当班复测台架名额排序安排。'
RESOURCE = 'bellows-pressure-samples'
SAMPLE_FILE = 'bellows-quiet-bench-06.json'
MIN_ROWS = 35


class Observation(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False, strict=True)
    id: str = Field(min_length=1, max_length=48, pattern=r"^[A-Za-z0-9._-]+$")
    bench: str = Field(min_length=1, max_length=32, pattern=r"^[A-Za-z0-9._-]+$")
    instrument: str = Field(min_length=1, max_length=32, pattern=r"^[A-Za-z0-9._-]+$")
    trace: str = Field(min_length=1, max_length=32, pattern=r"^[A-Za-z0-9._-]+$")
    second: int = Field(ge=0, le=120)
    pressure_pa: float = Field(ge=100, le=2000)
    reference_pa: float = Field(ge=100, le=2000)


class Parameters(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, strict=True)
    half_window: int = Field(2, ge=2, le=4)


def normalize(rows):
    identifiers = {row["id"] for row in rows}
    if len(identifiers) != len(rows):
        raise ValueError("Observation IDs must be unique within a batch.")
    return rows
