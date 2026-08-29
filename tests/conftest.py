import pytest

from agentrr.journal import RunStore

GOAL = "Customer 4471 requests a refund for order A-119"
LATE_GOAL = "Customer 8802 requests a refund for order D-330"     # 61 days -> escalate
TRANSIT_GOAL = "Customer 1200 requests a refund for order B-204"  # in transit -> escalate
BIG_GOAL = "Customer 5150 requests a refund for order C-771"      # over limit -> escalate


@pytest.fixture
def store(tmp_path):
    return RunStore(tmp_path / "runs")
