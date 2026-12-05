"""Tests for reading Circle logs independently of the live statistics cache."""

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, Mock

from plugwise_usb.api import (
    EnergyHistoryCursor,
    HistoricalEnergyReading,
    NodeFeature,
    NodeType,
)
from plugwise_usb.connection import StickController
from plugwise_usb.constants import LOGADDR_MAX
from plugwise_usb.exceptions import FeatureError, NodeError, StickError
from plugwise_usb.messages.requests import CircleEnergyLogsRequest, NodeInfoRequest
from plugwise_usb.messages.responses import CircleEnergyLogsResponse
from plugwise_usb.nodes.circle import PlugwiseCircle
from plugwise_usb.nodes.helpers import EnergyCalibration
import pytest


@pytest.mark.asyncio
async def test_history_paginates_and_skips_empty_slots(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Retrieve old slots, distinguish zero from missing, and wrap the log ring."""
    node = PlugwiseCircle(
        "1111111111111111", NodeType.CIRCLE, StickController(), AsyncMock()
    )
    node._loaded = True
    node._features += (NodeFeature.ENERGY,)
    node._calibration = EnergyCalibration(
        gain_a=1.0, gain_b=0.0, off_noise=0.0, off_tot=0.0
    )
    end_stamp = datetime(2026, 8, 1, 10, tzinfo=UTC)
    start, end = end_stamp - timedelta(hours=2), end_stamp
    before = node.energy
    monkeypatch.setattr(
        NodeInfoRequest,
        "send",
        AsyncMock(return_value=Mock(current_logaddress_pointer=0)),
    )
    send = AsyncMock(
        side_effect=[
            Mock(log_address=0, log_data={1: (end_stamp, 0), 2: (None, None)}),
            Mock(
                log_address=LOGADDR_MAX - 1,
                log_data={1: (end_stamp - timedelta(hours=3), 5)},
            ),
        ]
    )
    monkeypatch.setattr(CircleEnergyLogsRequest, "send", send)

    first = await node.read_energy_history(start, end, max_addresses=1)
    assert first.readings == (HistoricalEnergyReading(end_stamp, 0.0),)
    assert first.next_cursor == EnergyHistoryCursor(LOGADDR_MAX - 1, LOGADDR_MAX - 1)
    second = await node.read_energy_history(start, end, cursor=first.next_cursor)
    assert not second.readings
    assert second.next_cursor is None
    assert send.await_count == 2
    assert node.energy is before


@pytest.mark.asyncio
async def test_missing_log_response_fails_without_advancing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Keep transient failures distinguishable from a completed scan."""
    node = PlugwiseCircle(
        "1111111111111111", NodeType.CIRCLE, StickController(), AsyncMock()
    )
    node._loaded = True
    node._features += (NodeFeature.ENERGY,)
    node._calibration = EnergyCalibration(
        gain_a=1.0, gain_b=0.0, off_noise=0.0, off_tot=0.0
    )
    monkeypatch.setattr(CircleEnergyLogsRequest, "send", AsyncMock(return_value=None))
    monkeypatch.setattr("plugwise_usb.nodes.circle.sleep", AsyncMock())
    now = datetime.now(tz=UTC)
    with pytest.raises(NodeError, match="No matching energy history response"):
        await node.read_energy_history(
            now - timedelta(days=2), now, cursor=EnergyHistoryCursor(5, 6)
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("fails_twice", [False, True])
async def test_history_retries_usb_timeout_at_same_address(
    monkeypatch: pytest.MonkeyPatch, fails_twice: bool
) -> None:
    """Keep earlier hours on recovery and propagate an exhausted retry."""
    controller = StickController()
    stamp = datetime(2026, 8, 1, 10, tzinfo=UTC)
    addresses: list[int] = []

    async def send(request: CircleEnergyLogsRequest, _suppress_errors: bool) -> Mock:
        address = request._log_address
        addresses.append(address)
        if address == 4 and (addresses.count(4) == 1 or fails_twice):
            raise StickError("No response received for CircleEnergyLogsRequest") from (
                BaseException("USB-Stick responded with timeout")
            )
        return Mock(
            spec=CircleEnergyLogsResponse,
            log_address=address,
            log_data={1: (stamp - timedelta(hours=5 - address), 0)},
        )

    monkeypatch.setattr(controller, "send", send)
    pause = AsyncMock()
    monkeypatch.setattr("plugwise_usb.nodes.circle.sleep", pause)
    node = PlugwiseCircle("1111111111111111", NodeType.CIRCLE, controller, AsyncMock())
    node._loaded = True
    node._features += (NodeFeature.ENERGY,)
    node._calibration = EnergyCalibration(
        gain_a=1.0, gain_b=0.0, off_noise=0.0, off_tot=0.0
    )
    cursor = EnergyHistoryCursor(5, 6)
    start = stamp - timedelta(hours=2)
    if fails_twice:
        with pytest.raises(StickError, match="No response received"):
            await node.read_energy_history(start, stamp, cursor=cursor, max_addresses=2)
    else:
        page = await node.read_energy_history(
            start, stamp, cursor=cursor, max_addresses=2
        )
        assert page.readings == (
            HistoricalEnergyReading(stamp, 0.0),
            HistoricalEnergyReading(stamp - timedelta(hours=1), 0.0),
        )
        assert page.next_cursor == EnergyHistoryCursor(3, 4)
    assert addresses == [5, 4, 4]
    pause.assert_awaited_once()


def test_ambiguous_log_is_not_imported() -> None:
    """Avoid attributing a paired import/export record to consumption."""
    stamp = datetime(2026, 8, 1, 10, tzinfo=UTC)
    calibration = EnergyCalibration(gain_a=1.0, gain_b=0.0, off_noise=0.0, off_tot=0.0)
    with pytest.raises(FeatureError, match="ambiguous"):
        PlugwiseCircle._collect_history_page(
            {1: (stamp, 8), 2: (stamp, 2)},
            calibration,
            stamp,
            stamp + timedelta(hours=1),
            {},
        )
