import pytest
from fastapi.testclient import TestClient

from mock_erp.app import create_app
from mock_erp.chaos import ChaosConfig

PATH = "/purchase-orders/PO-1"


class FakeSleep:
    def __init__(self):
        self.calls = []

    async def __call__(self, seconds):
        self.calls.append(seconds)


def statuses(data_path, chaos, count=40):
    client = TestClient(create_app(data_path, chaos, sleep=FakeSleep()))
    return [client.get(PATH).status_code for _ in range(count)]


def test_total_failure_still_answers_health_checks(data_path):
    client = TestClient(create_app(data_path, ChaosConfig(error_rate=1), sleep=FakeSleep()))
    for path in (PATH, "/suppliers?name=x", "/emails/EML-1", "/suppliers/SUP-01/emails?q=a"):
        response = client.get(path)
        assert response.status_code == 503
        assert response.headers["Retry-After"] == "1"
    assert client.get("/health").status_code == 200


def test_same_seed_repeats_the_same_failures(data_path):
    chaos = ChaosConfig(error_rate=0.5, seed=7)
    first = statuses(data_path, chaos)
    assert set(first) == {200, 503}
    assert statuses(data_path, chaos) == first
    assert statuses(data_path, ChaosConfig(error_rate=0.5, seed=8)) != first


def test_latency_stays_inside_the_range(data_path):
    sleep = FakeSleep()
    chaos = ChaosConfig(min_latency_ms=100, max_latency_ms=800)
    client = TestClient(create_app(data_path, chaos, sleep=sleep))
    for _ in range(20):
        client.get(PATH)
    client.get("/health")
    assert len(sleep.calls) == 20
    assert all(0.1 <= seconds <= 0.8 for seconds in sleep.calls)
    assert len(set(sleep.calls)) > 1


@pytest.mark.parametrize(
    "values",
    [
        {"error_rate": -0.1},
        {"error_rate": 1.1},
        {"error_rate": float("nan")},
        {"min_latency_ms": -1},
        {"min_latency_ms": 5, "max_latency_ms": 1},
    ],
)
def test_invalid_settings_are_refused(values):
    with pytest.raises(ValueError):
        ChaosConfig(**values)


def test_settings_come_from_the_environment():
    env = {
        "ERP_MIN_LATENCY_MS": "10",
        "ERP_MAX_LATENCY_MS": "20",
        "ERP_ERROR_RATE": "0.05",
        "ERP_CHAOS_SEED": "3",
    }
    assert ChaosConfig.from_env(env) == ChaosConfig(10, 20, 0.05, 3)
    assert ChaosConfig.from_env({}) == ChaosConfig()
