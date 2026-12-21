"""Injectable clock: production uses time.time, tests use FakeClock."""
import time


def system_clock():
    return time.time()


class FakeClock:
    def __init__(self, start=1_700_000_000.0):
        self.now = float(start)

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds
        return self.now
