from __future__ import annotations

from datetime import date
from decimal import Decimal

import httpx
import pytest

from stock_alert_bot.models import Marketplace, ValidationError
from stock_alert_bot.retry import RetryPolicy
from stock_alert_bot.sources.composite import CompositeSource
from stock_alert_bot.sources.errors import PermanentSourceError, SourceError
from stock_alert_bot.sources.ozon_client import OzonSource
from stock_alert_bot.sources.wb_client import WildberriesSource

DAY = date(2026, 12, 14)


def test_wb_source_parses_stocks_sales_and_prices_ignoring_returns() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == "fake-wb-token"
        if request.url.path == "/api/v1/supplier/stocks":
            return httpx.Response(
                200,
                json=[
                    {
                        "supplierArticle": "wb-101",
                        "subject": "Синтетический коврик",
                        "quantity": 8,
                        "warehouseType": "FBO",
                        "Price": 1000,
                    },
                    {
                        "supplierArticle": "wb-101",
                        "subject": "Синтетический коврик",
                        "quantity": 4,
                        "warehouseType": "FBS",
                    },
                ],
            )
        if request.url.path == "/api/v1/supplier/sales":
            return httpx.Response(
                200,
                json=[
                    {
                        "supplierArticle": "wb-101",
                        "saleID": "S1",
                        "date": "2026-12-13T10:00:00",
                        "quantity": 3,
                    },
                    {
                        "supplierArticle": "wb-101",
                        "saleID": "R2",
                        "date": "2026-12-13T12:00:00",
                        "quantity": 5,
                    },
                    {
                        "supplierArticle": "wb-101",
                        "saleID": "S3",
                        "date": "2026-12-14T09:00:00",
                        "quantity": 4,
                    },
                ],
            )
        if request.url.path == "/api/v2/list/goods/filter":
            return httpx.Response(
                200,
                json={
                    "data": {
                        "listGoods": [
                            {"vendorCode": "wb-101", "sizes": [{"discountedPrice": 1150}]}
                        ]
                    }
                },
            )
        return httpx.Response(404)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        source = WildberriesSource(
            "fake-wb-token",
            as_of_date=DAY,
            previous_prices={"WB-101": Decimal("1000")},
            client=client,
            sleep=lambda _: None,
        )
        items = source.fetch()

    assert len(items) == 1
    item = items[0]
    assert item.sku == "WB-101"
    assert item.marketplace is Marketplace.WB
    assert item.stock_fbo == 8 and item.stock_fbs == 4
    assert sum(item.sales_14d) == 7  # возврат R2 проигнорирован
    assert item.current_price == Decimal("1150")
    assert item.previous_price == Decimal("1000")


def test_wb_source_retries_429_with_retry_after_and_fails_on_401() -> None:
    attempts = 0
    slept: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        if request.url.path == "/api/v1/supplier/stocks":
            attempts += 1
            if attempts == 1:
                return httpx.Response(429, headers={"Retry-After": "2"})
            return httpx.Response(200, json=[])
        if request.url.path == "/api/v1/supplier/sales":
            return httpx.Response(200, json=[])
        return httpx.Response(200, json={"data": {"listGoods": []}})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        source = WildberriesSource(
            "secret-token-xyz",
            as_of_date=DAY,
            client=client,
            policy=RetryPolicy(max_attempts=3, base_delay=0.5),
            sleep=slept.append,
        )
        assert source.fetch() == []
    assert attempts == 2 and slept == [2.0]

    def unauthorized(_: httpx.Request) -> httpx.Response:
        return httpx.Response(401)

    with httpx.Client(transport=httpx.MockTransport(unauthorized)) as client:
        source = WildberriesSource(
            "secret-token-xyz", as_of_date=DAY, client=client, sleep=lambda _: None
        )
        with pytest.raises(PermanentSourceError) as exc_info:
            source.fetch()
    assert "secret-token-xyz" not in str(exc_info.value)


def test_ozon_source_parses_available_stocks_prices_and_analytics() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["Client-Id"] == "999"
        assert request.headers["Api-Key"] == "fake-ozon-key"
        if request.url.path == "/v4/product/info/stocks":
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "product_id": 5001,
                            "offer_id": "oz-01",
                            "name": "Синтетический органайзер",
                            "stocks": [
                                {"type": "fbo", "present": 12, "reserved": 2},
                                {"type": "fbs", "present": 5, "reserved": 1},
                            ],
                        }
                    ]
                },
            )
        if request.url.path == "/v5/product/info/prices":
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "offer_id": "oz-01",
                            "price": {"price": "790.00", "old_price": "990.00"},
                        }
                    ]
                },
            )
        if request.url.path == "/v1/analytics/data":
            return httpx.Response(
                200,
                json={
                    "result": {
                        "data": [
                            {
                                "dimensions": [
                                    {"id": "5001", "name": "Синтетический органайзер"},
                                    {"id": "2026-12-14"},
                                ],
                                "metrics": [14],
                            }
                        ]
                    }
                },
            )
        return httpx.Response(404)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        source = OzonSource(
            "999", "fake-ozon-key", as_of_date=DAY, client=client, sleep=lambda _: None
        )
        items = source.fetch()

    assert len(items) == 1
    item = items[0]
    assert item.sku == "OZ-01"
    assert item.marketplace is Marketplace.OZON
    assert item.stock_fbo == 10 and item.stock_fbs == 4
    assert sum(item.sales_14d) == 14
    assert item.current_price == Decimal("790.00")
    assert item.previous_price == Decimal("990.00")


def test_ozon_exhausts_retries_on_503_and_composite_detects_duplicates() -> None:
    with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(503))) as client:
        source = OzonSource(
            "1",
            "key",
            as_of_date=DAY,
            client=client,
            policy=RetryPolicy(max_attempts=2, base_delay=0.0),
            sleep=lambda _: None,
        )
        with pytest.raises(SourceError, match="2 попыток"):
            source.fetch()

    class StaticSource:
        def __init__(self, sku: str) -> None:
            self.sku = sku

        def fetch(self):
            from stock_alert_bot.models import ProductSnapshot

            return [
                ProductSnapshot(
                    sku=self.sku,
                    name="Товар",
                    marketplace=Marketplace.WB,
                    stock_fbo=5,
                    stock_fbs=0,
                    sales_14d=(1,) * 14,
                    current_price=Decimal("100"),
                )
            ]

    combined = CompositeSource([StaticSource("A-1"), StaticSource("B-2")]).fetch()
    assert [item.sku for item in combined] == ["A-1", "B-2"]

    with pytest.raises(ValidationError, match="Дублирующийся SKU"):
        CompositeSource([StaticSource("A-1"), StaticSource("A-1")]).fetch()
