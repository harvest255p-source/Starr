from app.security import is_admin
from app.config import settings

def test_admin_allowlist_is_exactly_two_configured_ids(monkeypatch):
    monkeypatch.setattr(settings,"admin_ids","111,222")
    assert is_admin(111) and is_admin(222) and not is_admin(333)
    monkeypatch.setattr(settings,"admin_ids","111")
    assert not is_admin(111)
