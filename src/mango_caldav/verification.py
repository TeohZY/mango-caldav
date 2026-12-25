"""Conservative, order-independent comparison for CalDAV read-back."""

from collections import Counter
from datetime import datetime, UTC


def _bag(values):
    # Preserve multiplicity (in particular repeated alarms and attendees).
    return frozenset(Counter(values).items())


def _field(name, value):
    params = value.params.copy()
    data = value.to_ical()
    instant = getattr(value, "dt", None)
    if (
        name in {"DTSTART", "DTEND", "DUE"}
        and isinstance(instant, datetime)
        and instant.utcoffset() is not None
    ):
        data = instant.astimezone(UTC)
        params.pop("TZID", None)
        if params.get("VALUE") == "DATE-TIME":
            params.pop("VALUE")
    if name == "TRIGGER" and params.get("RELATED") == "START":
        params.pop("RELATED")
    return name, params.to_ical(), data


def _component(component):
    ignored = (
        {"DTSTAMP", "LAST-MODIFIED"} if component.name in {"VEVENT", "VTODO"} else set()
    )
    fields = _bag(
        _field(name, v)
        for name, values in component.items()
        if name not in ignored
        for v in (values if isinstance(values, list) else [values])
    )
    return component.name, fields, _bag(map(_component, component.subcomponents))


def matches(expected, actual):
    if any(c.errors for cal in (expected, actual) for c in cal.walk()):
        return False
    return _component(expected) == _component(actual)
