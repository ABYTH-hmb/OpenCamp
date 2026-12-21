import argparse
from dataclasses import dataclass
import json
from statistics import median
import struct
import time

from rock4d_follow.esp32 import CONFIG, INIT, SPEEDS, Link


GET_ENCODER = 0x22
READY = 2
SPEED = 10
SETTINGS = (4680, 20000)  # Course firmware defaults, in pulses/rev and Hz.
PULSE_SECONDS = 0.75
REFRESH_SECONDS = 0.13
SAMPLE_SECONDS = 0.04
STILL_SECONDS = 0.15


@dataclass(frozen=True)
class Sample:
    stamp: float
    state: int
    rpm: tuple[int, int]
    encoder: tuple[int, int]


def emit(event, **fields):
    print(json.dumps(dict(event=event, monotonic_ns=time.monotonic_ns(), **fields)), flush=True)


def sample(link):
    state, rpm0, rpm1, _, _ = link.status()
    counts = link.request(GET_ENCODER, expected=GET_ENCODER)
    return Sample(time.monotonic(), state, (rpm0, rpm1), struct.unpack(">ii", counts))


def set_speed(link, speeds):
    sent = time.monotonic()
    link.request(SPEEDS, struct.pack(">hh", *speeds))
    return sent


def wait_still(link):
    previous = sample(link)
    unchanged_from = previous.stamp
    ready = previous.stamp if previous.state == READY else None
    deadline = time.monotonic() + 1.5
    while time.monotonic() < deadline:
        time.sleep(SAMPLE_SECONDS)
        current = sample(link)
        if ready is None and current.state == READY:
            ready = current.stamp
        if current.encoder != previous.encoder:
            unchanged_from = current.stamp
        if ready is not None and current.rpm == (0, 0) and current.stamp - unchanged_from >= STILL_SECONDS:
            return ready, unchanged_from, current
        previous = current
    raise RuntimeError("wheel feedback did not settle within the bench interval")


def pulse(link, channel, require_encoder=True):
    speeds = (SPEED, 0) if channel == 0 else (0, SPEED)
    start = sample(link)
    stop_at = time.monotonic() + PULSE_SECONDS
    refresh_at = 0.0
    last_command = None
    samples = []
    while time.monotonic() < stop_at:
        if time.monotonic() >= refresh_at:
            last_command = set_speed(link, speeds)
            refresh_at = last_command + REFRESH_SECONDS
        current = sample(link)
        if abs(current.encoder[1 - channel] - start.encoder[1 - channel]) > 8:
            raise RuntimeError("unexpected encoder movement on the uncommanded channel")
        samples.append(current)
        time.sleep(SAMPLE_SECONDS)
    if not samples:
        raise RuntimeError("no motor feedback was sampled during the pulse")
    if require_encoder and abs(samples[-1].encoder[channel] - start.encoder[channel]) < 8:
        raise RuntimeError(f"channel {channel} did not produce measurable encoder movement")
    if not require_encoder and any(item.encoder != start.encoder for item in samples):
        raise RuntimeError("encoder changed while the motor supply was expected to be disconnected")
    delta = tuple(b - a for a, b in zip(start.encoder, samples[-1].encoder))
    rpms = [item.rpm[channel] for item in samples if item.rpm[channel]]
    emit("wheel_pulse", channel=channel, target_rpm=15, encoder_delta=delta,
         median_rpm=median(rpms) if rpms else 0, samples=len(samples),
         last_speed_ns=round(last_command * 1e9))
    return last_command


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("preflight", "directions", "command-gap"))
    parser.add_argument("--power-isolated", action="store_true")
    args = parser.parse_args()
    if args.power_isolated and args.mode != "command-gap":
        parser.error("--power-isolated is supported only for the command-gap test")
    link = Link("auto", usb_cdc=True)
    initialized = False
    try:
        trips = link.check_watchdog()
        before = sample(link)
        time.sleep(0.20)
        current = sample(link)
        if before.encoder != current.encoder or current.rpm != (0, 0):
            raise RuntimeError("wheel feedback was already changing before the test")
        emit("wheel_preflight", watchdog_ms=400, watchdog_trips=trips,
             state=current.state, rpm=current.rpm, encoder=current.encoder)
        if args.mode == "preflight":
            return
        link.request(INIT)
        link.request(CONFIG, struct.pack(">HH", *SETTINGS))
        initialized = True
        set_speed(link, (0, 0))
        if args.mode == "directions":
            for channel in (0, 1):
                emit("wheel_start", channel=channel, speed_percent=SPEED)
                pulse(link, channel)
                command = set_speed(link, (0, 0))
                _, steady, last = wait_still(link)
                emit("wheel_zero", channel=channel, encoder=last.encoder,
                     steady_after_ms=round((steady - command) * 1000, 1))
                if channel == 0:
                    time.sleep(5)
        else:
            last_command = pulse(link, 0, require_encoder=not args.power_isolated)
            ready, steady, last = wait_still(link)
            after = link.check_watchdog()
            trip_delta = (after - trips) & 0xffff
            if trip_delta != 1:
                raise RuntimeError(f"expected one autonomous stop, got {trip_delta}")
            measured = {} if args.power_isolated else {"encoder_stable_ms": round((steady - last_command) * 1000, 1)}
            emit("wheel_gap_stop", last_speed_ns=round(last_command * 1e9),
                 watchdog_observed_ms=round((ready - last_command) * 1000, 1),
                 power_isolated=args.power_isolated, watchdog_trips=after,
                 encoder=last.encoder, **measured)
    finally:
        try:
            if initialized:
                set_speed(link, (0, 0))
        finally:
            link.close()


if __name__ == "__main__":
    main()
