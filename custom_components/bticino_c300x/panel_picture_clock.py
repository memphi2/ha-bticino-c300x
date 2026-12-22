"""When a picture was taken, on Home Assistant's clock."""

VIDEO_RATE = 90000
# Further behind its arrival than this, a source time is not believed.
MAX_LATE_SECONDS = 2.0


class _Anchor:
    """What brings source times to the loop clock, shared by their pictures."""

    def __init__(self, offset):
        self.offset = offset


class Picture(bytes):
    """One H.264 picture with the time it was taken (seconds, loop clock).

    The time gets more exact while later pictures arrive: one that was held
    up less moves the anchor, also for the pictures before it.
    """

    source = 0.0
    anchor = None
    # When it reached Home Assistant, if its source time is the sender's.
    arrived = None

    @classmethod
    def taken(cls, data, source, anchor=None, arrived=None):
        picture = cls(data)
        picture.source, picture.anchor = source, anchor
        picture.arrived = arrived
        return picture

    @property
    def at(self):
        return self.source + (self.anchor.offset if self.anchor else 0)


class PictureClock:
    """Bring the sender's timestamps to the clock of their arrival.

    The least delayed picture so far sets the offset, so a picture that was
    held up on the way keeps its place. A missing timestamp, or one that
    jumps, gives the time of arrival.
    """

    def __init__(self):
        self._anchor = None

    def picture(self, data, timestamp, arrived):
        if timestamp is None:
            return Picture.taken(data, arrived, arrived=arrived)
        source = timestamp / VIDEO_RATE
        offset = arrived - source
        late = None if self._anchor is None else offset - self._anchor.offset
        if late is None or abs(late) > MAX_LATE_SECONDS:
            # The pictures before a jump keep the anchor they had.
            self._anchor = _Anchor(offset)
        elif late < 0:
            self._anchor.offset = offset
        return Picture.taken(data, source, self._anchor, arrived)


# How much slower than ours a sender's clock may run and still be followed.
MAX_DRIFT = 0.02


class Pace:
    """When to show each picture so that uneven arrival does not show.

    Pictures are due at their sender's time plus a fixed delay. The sender's
    clock is tied to ours by the least delayed picture, and may drift slowly.
    """

    def __init__(self, delay):
        self.delay = delay
        self._offset = self._last = None

    def due(self, picture):
        """The loop time to show this picture, or None to show it at once."""
        arrived = getattr(picture, "arrived", None)
        if not self.delay or arrived is None:
            return None
        offset = arrived - picture.source
        if (
            self._offset is None
            or offset < self._offset
            or offset - self._offset > MAX_LATE_SECONDS
        ):
            self._offset = offset
        else:
            self._offset += min(
                offset - self._offset, MAX_DRIFT * max(0.0, arrived - self._last)
            )
        self._last = arrived
        return picture.source + self._offset + self.delay
