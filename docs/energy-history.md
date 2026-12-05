# Historical electricity consumption

A loaded Circle with hourly consumption logging can read finalized log records
through `await node.read_energy_history(start, end)`. The UTC range is
start-inclusive and end-exclusive, using the start of each hour. Each returned
reading contains the interval end in UTC and calibrated kWh. A zero reading is
retained. A missing slot does not produce a reading.

The method reads up to eight log addresses by default. Follow `next_cursor`
with the same bounds to continue. If an address yields no response or a stick
communication error, the reader tries that address once more after a short
pause. If it still fails, the page raises an error and the input cursor can
be reused. The reader stops at an older page or after one pass through the
device's ring. It assumes timestamp order across that range and supports
hourly consumption logging. Mixed or ambiguous logs can raise a feature
error. The method does not change logging settings or update the live
hour/day cache.

## Read one physical Circle

Use a disposable Python 3.14 environment and give it exclusive access to the
USB stick. Stop other applications using that stick first. A normal Stick
initialization and node load run before the historical read. Use a
non-critical Circle with hourly consumption logging and production logging
turned off.

Install this branch:

```sh
python -m pip install 'plugwise-usb @ git+https://github.com/blb4github/python-plugwise-usb.git@feature/energy-history'
```

Run the following script with the USB serial path and the Circle MAC. It looks
back 72 hours and prints the start and end of each readable hour. This makes
it possible to compare timestamps and backfill against an independent
observation, including readings older than 24 hours.

```python
import asyncio
from datetime import UTC, datetime, timedelta
import sys

from plugwise_usb import Stick


async def main(port, mac):
    stick = Stick(port, cache_enabled=False)
    try:
        await stick.connect()
        await stick.initialize()
        await stick.discover_nodes(load=False)
        async with asyncio.timeout(60):
            while mac.upper() not in stick.nodes:
                await asyncio.sleep(0.5)
        circle = stick.nodes[mac.upper()]
        await circle.load()

        hour = timedelta(hours=1)
        end = datetime.now(tz=UTC).replace(minute=0, second=0, microsecond=0)
        start = end - 72 * hour
        cursor = None
        while True:
            page = await circle.read_energy_history(start, end, cursor=cursor)
            for reading in page.readings:
                print(reading.interval_end - hour, reading.interval_end, reading.kwh)
            cursor = page.next_cursor
            if cursor is None:
                break
    finally:
        await stick.disconnect()


asyncio.run(main(sys.argv[1], sys.argv[2]))
```

For timestamp validation, run a known load during a single full hour and
check whether the recorded energy appears in that hour. Repeat around a
clock change before relying on backfill across clock corrections. Avoid
sharing serial paths, MAC addresses, or raw debug logs publicly.

## Physical validation

A 72-hour read succeeded on one Circle. On a second Circle, a physical read
returned 61 consecutive hourly records, including readings older than 24
hours. Four overnight hours contained about 0.934 kWh in total. The USB stick
then reported a communication timeout while reading the next log address,
which stopped the scan. An automated regression test reproduces this error
and verifies that the reader retries the same address once and retains earlier
hours in the page if it recovers. Physical retry behavior and independent
timestamp alignment remain to be verified.
