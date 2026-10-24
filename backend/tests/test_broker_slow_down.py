"""EMQX answers 429 when logins are created too fast (bulk import). That answer
means nothing was done, so the call waits and sends again."""
import httpx
import pytest

from app.core import broker


def fake_emqx(answers: list[int]):
    seen: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request.method)
        return httpx.Response(answers.pop(0) if answers else 201)

    return httpx.Client(base_url="https://emqx.test", transport=httpx.MockTransport(handle)), seen


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    waits: list[float] = []
    monkeypatch.setattr(broker.time, "sleep", waits.append)
    return waits


def test_a_slow_down_answer_is_waited_out(no_waiting):
    client, seen = fake_emqx([429, 429, 201])

    broker.create_device_login("device-1", "secret", client=client)

    assert seen == ["POST", "POST", "POST"]
    assert len(no_waiting) == 2


def test_it_gives_up_after_a_limit(no_waiting):
    client, seen = fake_emqx([429] * 50)

    with pytest.raises(broker.BrokerError):
        broker.create_device_login("device-1", "secret", client=client)

    assert len(seen) == broker.SLOW_DOWN_RETRIES


def test_a_real_refusal_is_not_retried(no_waiting):
    client, seen = fake_emqx([400])

    with pytest.raises(broker.BrokerError):
        broker.create_device_login("device-1", "secret", client=client)

    assert seen == ["POST"]
    assert no_waiting == []
