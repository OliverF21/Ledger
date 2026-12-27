from __future__ import annotations

import json
from datetime import date

import pytest

from app.services import model_file_service as service


TODAY = date.today().isoformat()


def model(as_of=TODAY, **changes):
    return {"version": 1, "as_of": as_of, "premium": 0.07, "cash": 0.04, "same_company": {},
            "stocks": {"AAA": {"beta": 1.0, "tilt": 0.0, "industry": "Chips"}}, "funds": {}, **changes}


class Response:
    def __init__(self, body):
        self.content = body if isinstance(body, bytes) else json.dumps(body).encode()

    def raise_for_status(self):
        pass


def serve(monkeypatch, body):
    calls = []

    def get(url, **kwargs):
        calls.append(url)
        return Response(body)

    monkeypatch.setattr(service.requests, "get", get)
    return calls


def test_the_shipped_file_is_valid_and_used_without_a_download():
    assert service.load()["funds"]["VOO"]


def test_a_newer_file_is_saved_and_used_and_checked_once_a_week(monkeypatch):
    calls = serve(monkeypatch, model())
    assert service.refresh() is True
    assert service.load()["as_of"] == TODAY
    assert service.refresh() is False and len(calls) == 1


@pytest.mark.parametrize("bad", [b"not json", model(version=2), model(as_of="2001-01-31"),
                                 {k: v for k, v in model().items() if k != "stocks"},
                                 model(stocks={"AAA": {"beta": 1}}), model(as_of=None),
                                 model(premium=float("nan")), model(premium=7), model(cash="0.04"),
                                 model(stocks={"AAA": {"beta": "1.0", "tilt": 0.0, "industry": "Chips"}}),
                                 model(stocks={"AAA": {"beta": 100, "tilt": 0.0, "industry": "Chips"}}),
                                 model(funds={"FFF": {"beta": 1.0, "tilt": 0.0, "holdings": None, "industries": {}}}),
                                 model(funds={"FFF": {"beta": 1.0, "tilt": 0.0, "holdings": {"AAA": 8}, "industries": {}}}),
                                 model(as_of="2099-01-31")])
def test_a_bad_or_older_download_is_not_saved(monkeypatch, bad):
    before = service.load()
    serve(monkeypatch, bad)
    assert service.refresh() is False
    assert not service.downloaded_path().exists()
    assert service.load() == before


def test_no_network_keeps_what_there_is():
    assert service.refresh() is False  # conftest points the address at a closed port
    assert service.load() is not None


def test_a_broken_downloaded_file_is_ignored():
    service.downloaded_path().write_text("{")
    assert service.load()["funds"]["VOO"]


def test_a_stock_without_a_score_is_fine():
    assert service.validate(model(stocks={"AAA": {"beta": None, "tilt": None, "industry": None}}))


def test_a_file_from_the_future_does_not_block_later_ones(monkeypatch):
    service.downloaded_path().write_text(json.dumps(model(as_of="2099-01-31")))
    assert service.load()["as_of"] != "2099-01-31"
    serve(monkeypatch, model())
    assert service.refresh() is True
    assert service.load()["as_of"] == TODAY


def test_a_refused_file_is_tried_again_at_once(monkeypatch):
    serve(monkeypatch, model(premium=7))
    assert service.refresh() is False
    serve(monkeypatch, model())
    assert service.refresh() is True


def test_the_shipped_file_works_when_the_clock_is_behind(monkeypatch):
    class Past(date):
        @classmethod
        def today(cls):
            return date(2020, 1, 1)

    monkeypatch.setattr(service, "date", Past)
    assert service.load() is not None
