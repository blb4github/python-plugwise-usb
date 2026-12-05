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
from plugwise_usb.exceptions import FeatureError, NodeError
from plugwise_usb.messages.requests import CircleEnergyLogsRequest, NodeInfoRequest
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
    now = datetime.now(tz=UTC)
    with pytest.raises(NodeError, match="No matching energy history response"):
        await node.read_energy_history(
            now - timedelta(days=2), now, cursor=EnergyHistoryCursor(5, 6)
        )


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
