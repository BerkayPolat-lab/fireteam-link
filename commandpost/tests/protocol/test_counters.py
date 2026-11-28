"""Counter and event ID reservation with a power cut at every step (decisions 0008, 0011)."""

from collections.abc import Callable

import pytest

from fireteam_link.protocol.constants import COUNTER_BLOCK, EVENT_ID_BLOCK
from fireteam_link.protocol.counters import (
    COUNTER_MAX,
    CounterExhausted,
    EventIds,
    FakeNvs,
    PowerCut,
    UplinkCounter,
    advance_event_id,
)

PACKETS_PER_BOOT = 3 * COUNTER_BLOCK + 17  # crosses several blocks and background refills


def _boot_and_send(nvs: FakeNvs, key_ver: int, used: list[int], packets: int) -> None:
    """One boot: init, then send `packets` packets, refilling in the background when asked."""
    counter = UplinkCounter(nvs, key_ver)
    counter.init()
    for _ in range(packets):
        used.append(counter.take())  # on air: the value is spent from here on
        if counter.refill_requested:
            counter.reserve_block()


def _run_with_cut(cut_at: int | None, script: Callable[[FakeNvs, list[int]], None]) -> list[int]:
    nvs = FakeNvs(cut_at_step=cut_at)
    used: list[int] = []
    try:
        script(nvs, used)
    except PowerCut:
        nvs.reboot()
        script(nvs, used)  # power is back: the same work again from a fresh boot
    return used


def _count_steps(script: Callable[[FakeNvs, list[int]], None]) -> int:
    nvs = FakeNvs()
    script(nvs, [])
    return nvs.steps


@pytest.mark.phase1
@pytest.mark.req("P1-R08")
@pytest.mark.decision("0008")
def test_power_cut_at_every_step_never_reuses_a_counter() -> None:
    def script(nvs: FakeNvs, used: list[int]) -> None:
        _boot_and_send(nvs, 1, used, PACKETS_PER_BOOT)
        _boot_and_send(nvs, 1, used, PACKETS_PER_BOOT)  # a clean restart in between

    total = _count_steps(script)
    assert total > 10
    for cut in range(1, total + 1):
        used = _run_with_cut(cut, script)
        assert len(used) == len(set(used)), f"counter reused with a cut at step {cut}"
        assert 0 not in used


@pytest.mark.phase1
@pytest.mark.req("P1-R08")
@pytest.mark.decision("0008")
def test_power_cut_during_key_change_never_reuses_under_the_new_key() -> None:
    def script(nvs: FakeNvs, used: list[int]) -> None:
        _boot_and_send(nvs, 2, used, 40)

    for cut in range(1, _count_steps(script) + 1):
        nvs = FakeNvs()
        _boot_and_send(nvs, 1, [], 300)  # old key in use before re-provisioning
        nvs.cut_at_step = nvs.steps + cut
        used: list[int] = []
        try:
            script(nvs, used)
        except PowerCut:
            nvs.reboot()
            script(nvs, used)
        assert len(used) == len(set(used))
        assert min(used) == 1  # a new key_ver starts a fresh nonce space at 1


@pytest.mark.phase1
@pytest.mark.req("P1-R08")
@pytest.mark.decision("0008")
def test_restart_skips_the_rest_of_the_block() -> None:
    nvs = FakeNvs()
    used: list[int] = []
    _boot_and_send(nvs, 1, used, 5)
    _boot_and_send(nvs, 1, used, 1)
    assert used == [1, 2, 3, 4, 5, 1 + COUNTER_BLOCK]


@pytest.mark.phase1
@pytest.mark.req("P1-R08")
@pytest.mark.decision("0008")
def test_flash_writes_once_per_block() -> None:
    nvs = FakeNvs()
    _boot_and_send(nvs, 1, [], 10 * COUNTER_BLOCK)
    commits = nvs.steps // 2  # one set and one commit per reservation
    assert commits <= 12  # boot reservation plus about one per 256 packets


@pytest.mark.phase1
@pytest.mark.req("P1-R08")
@pytest.mark.decision("0008")
def test_counter_never_wraps() -> None:
    nvs = FakeNvs(durable={"key_ver": 1, "up_mark": COUNTER_MAX - 2})
    counter = UplinkCounter(nvs, 1)
    counter.init()
    assert [counter.take() for _ in range(3)] == [COUNTER_MAX - 2, COUNTER_MAX - 1, COUNTER_MAX]
    with pytest.raises(CounterExhausted):
        counter.take()


@pytest.mark.phase1
@pytest.mark.req("P1-R11")
@pytest.mark.decision("0011")
def test_event_ids_never_repeat_under_power_cuts() -> None:
    def script(nvs: FakeNvs, used: list[int]) -> None:
        for _ in range(3):
            ids = EventIds(nvs, 1)
            ids.init()
            for _ in range(2 * EVENT_ID_BLOCK + 3):
                used.append(ids.take())
                if ids.refill_requested:
                    ids.reserve_block()

    for cut in range(1, _count_steps(script) + 1):
        used = _run_with_cut(cut, script)
        assert len(used) == len(set(used)), f"event ID reused with a cut at step {cut}"


@pytest.mark.phase1
@pytest.mark.req("P1-R11")
@pytest.mark.decision("0011")
def test_event_id_take_never_waits_for_flash_even_when_storage_fails() -> None:
    nvs = FakeNvs()
    ids = EventIds(nvs, 1)
    ids.init()
    steps_before = nvs.steps
    taken = [ids.take() for _ in range(EVENT_ID_BLOCK + 5)]  # past the reserved block
    assert nvs.steps == steps_before  # take() itself never touched storage
    assert taken == list(range(1, EVENT_ID_BLOCK + 6))
    assert ids.reserve_block(write_ok=lambda: False) is False  # failed write: keep sending


@pytest.mark.phase1
@pytest.mark.req("P1-R11")
@pytest.mark.decision("0011")
def test_event_ids_wrap_to_one() -> None:
    assert advance_event_id(0xFFFF, 1) == 1
    assert advance_event_id(0xFFFE, 3) == 2
    assert advance_event_id(1, 0xFFFF) == 1
