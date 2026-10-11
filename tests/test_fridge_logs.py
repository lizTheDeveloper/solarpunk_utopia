import logging

from app.logging_privacy import SharingSpotLogFilter, install


def _record(path, client="203.0.113.7:5123"):
    return logging.LogRecord("uvicorn.access", logging.INFO, __file__, 1,
                             '%s - "%s %s HTTP/%s" %d', (client, "POST", path, "1.1", 200), None)


def test_taking_an_item_is_not_logged_with_address_or_ids():
    r = _record("/api/fridges/f-123/items/i-456/gone")
    assert SharingSpotLogFilter().filter(r)
    line = r.getMessage()
    assert "203.0.113.7" not in line and "f-123" not in line and "i-456" not in line
    assert "/api/fridges/*/items/*" in line


def test_other_routes_are_left_alone():
    r = _record("/api/cells/c-1")
    SharingSpotLogFilter().filter(r)
    assert "203.0.113.7" in r.getMessage() and "/api/cells/c-1" in r.getMessage()


def test_installed_on_uvicorn_access_by_the_app():
    import app.main  # noqa: F401  (installs the filter at import)
    assert any(isinstance(f, SharingSpotLogFilter) for f in logging.getLogger("uvicorn.access").filters)
