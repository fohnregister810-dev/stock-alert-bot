"""REST API клиент Ozon Seller (адаптер SnapshotSource с retry и без утечки ключей)."""

from __future__ import annotations

import time
from collections import defaultdict
from collections.abc import Callable
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

import httpx

from ..models import SALES_WINDOW_DAYS, Marketplace, ProductSnapshot
from ..retry import RetryPolicy
from .errors import PermanentSourceError, request_json_with_retry

DEFAULT_OZON_BASE_URL = "https://api-seller.ozon.ru"


def _to_decimal(value: object) -> Decimal | None:
    if value is None or value == "":
        return None
    try:
        parsed = Decimal(str(value))
    except InvalidOperation:
        return None
    return parsed if parsed.is_finite() and parsed > 0 else None


class OzonSource:
    """Забирает остатки FBO/FBS, продажи за 14 дней и цены из Ozon Seller API."""

    def __init__(
        self,
        client_id: str,
        api_key: str,
        *,
        as_of_date: date | None = None,
        base_url: str = DEFAULT_OZON_BASE_URL,
        previous_prices: dict[str, Decimal] | None = None,
        target_days_by_sku: dict[str, int] | None = None,
        client: httpx.Client | None = None,
        timeout: float = 15.0,
        policy: RetryPolicy | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if not client_id.strip() or not api_key.strip():
            raise ValueError("Ozon client_id и api_key не должны быть пустыми")
        self._client_id = client_id.strip()
        self._api_key = api_key.strip()
        self._as_of_date = as_of_date
        self._base_url = base_url.rstrip("/")
        self._previous_prices = {k.upper(): v for k, v in (previous_prices or {}).items()}
        self._target_days = {k.upper(): v for k, v in (target_days_by_sku or {}).items()}
        self._external_client = client
        self._timeout = timeout
        self._policy = policy or RetryPolicy()
        self._sleep = sleep

    def fetch(self) -> list[ProductSnapshot]:
        run_date = self._as_of_date or date.today()
        headers = {"Client-Id": self._client_id, "Api-Key": self._api_key}
        if self._external_client is not None:
            return self._fetch_with_client(self._external_client, run_date, headers)
        with httpx.Client(timeout=self._timeout) as client:
            return self._fetch_with_client(client, run_date, headers)

    def _fetch_with_client(
        self,
        client: httpx.Client,
        run_date: date,
        headers: dict[str, str],
    ) -> list[ProductSnapshot]:
        window_start = run_date - timedelta(days=SALES_WINDOW_DAYS - 1)
        stocks_raw = request_json_with_retry(
            client,
            "POST",
            f"{self._base_url}/v4/product/info/stocks",
            source_name="Ozon stocks",
            headers=headers,
            json_body={"filter": {"visibility": "ALL"}, "limit": 1000},
            policy=self._policy,
            sleep=self._sleep,
        )
        prices_raw = request_json_with_retry(
            client,
            "POST",
            f"{self._base_url}/v5/product/info/prices",
            source_name="Ozon prices",
            headers=headers,
            json_body={"filter": {"visibility": "ALL"}, "limit": 1000},
            policy=self._policy,
            sleep=self._sleep,
        )
        analytics_raw = request_json_with_retry(
            client,
            "POST",
            f"{self._base_url}/v1/analytics/data",
            source_name="Ozon analytics",
            headers=headers,
            json_body={
                "date_from": window_start.isoformat(),
                "date_to": run_date.isoformat(),
                "metrics": ["ordered_units"],
                "dimension": ["sku", "day"],
                "limit": 1000,
                "offset": 0,
            },
            policy=self._policy,
            sleep=self._sleep,
        )

        if not isinstance(stocks_raw, dict) or not isinstance(prices_raw, dict):
            raise PermanentSourceError("Ozon: ожидались JSON-объекты stocks и prices")

        stock_fbo: dict[str, int] = defaultdict(int)
        stock_fbs: dict[str, int] = defaultdict(int)
        names: dict[str, str] = {}
        offer_by_product_id: dict[str, str] = {}

        stock_items = stocks_raw.get("items") or stocks_raw.get("result", {}).get("items", [])
        if not isinstance(stock_items, list):
            raise PermanentSourceError("Ozon stocks: поле items должно быть списком")
        for item in stock_items:
            if not isinstance(item, dict):
                continue
            sku = str(item.get("offer_id") or item.get("product_id") or "").strip().upper()
            if not sku:
                continue
            if item.get("product_id") is not None:
                offer_by_product_id[str(item["product_id"])] = sku
            names.setdefault(sku, str(item.get("name") or sku).strip() or sku)
            for entry in item.get("stocks") or []:
                if not isinstance(entry, dict):
                    continue
                present = max(0, int(entry.get("present", 0) or 0))
                reserved = max(0, int(entry.get("reserved", 0) or 0))
                available = max(0, present - reserved)
                stock_type = str(entry.get("type") or "").strip().lower()
                if stock_type == "fbs":
                    stock_fbs[sku] += available
                else:
                    stock_fbo[sku] += available

        current_prices: dict[str, Decimal] = {}
        old_prices: dict[str, Decimal] = {}
        price_items = prices_raw.get("items") or prices_raw.get("result", {}).get("items", [])
        if isinstance(price_items, list):
            for item in price_items:
                if not isinstance(item, dict):
                    continue
                sku = str(item.get("offer_id") or item.get("product_id") or "").strip().upper()
                if not sku:
                    continue
                price_block = item.get("price") if isinstance(item.get("price"), dict) else {}
                current = _to_decimal(price_block.get("price"))
                old = _to_decimal(price_block.get("old_price"))
                if current is not None:
                    current_prices[sku] = current
                if old is not None:
                    old_prices[sku] = old

        sales_by_sku: dict[str, list[int]] = defaultdict(lambda: [0] * SALES_WINDOW_DAYS)
        analytics_rows = (
            analytics_raw.get("result", {}).get("data", [])
            if isinstance(analytics_raw, dict) and isinstance(analytics_raw.get("result"), dict)
            else []
        )
        if isinstance(analytics_rows, list):
            for row in analytics_rows:
                if not isinstance(row, dict):
                    continue
                dims = row.get("dimensions") or []
                metrics = row.get("metrics") or []
                if len(dims) < 2 or not metrics:
                    continue
                dim_sku = dims[0] if isinstance(dims[0], dict) else {}
                dim_day = dims[1] if isinstance(dims[1], dict) else {}
                raw_id = str(dim_sku.get("id") or "").strip()
                sku = offer_by_product_id.get(raw_id, raw_id.upper())
                if not sku:
                    continue
                if dim_sku.get("name"):
                    names.setdefault(sku, str(dim_sku["name"]).strip())
                try:
                    sale_day = date.fromisoformat(str(dim_day.get("id") or "")[:10])
                except ValueError:
                    continue
                offset = (sale_day - window_start).days
                if 0 <= offset < SALES_WINDOW_DAYS:
                    sales_by_sku[sku][offset] += max(0, int(metrics[0] or 0))

        all_skus = sorted(set(stock_fbo) | set(stock_fbs) | set(sales_by_sku) | set(current_prices))
        snapshots: list[ProductSnapshot] = []
        for sku in all_skus:
            price = current_prices.get(sku)
            if price is None:
                continue
            previous = self._previous_prices.get(sku) or old_prices.get(sku)
            snapshots.append(
                ProductSnapshot(
                    sku=sku,
                    name=names.get(sku, sku),
                    marketplace=Marketplace.OZON,
                    stock_fbo=stock_fbo.get(sku, 0),
                    stock_fbs=stock_fbs.get(sku, 0),
                    sales_14d=tuple(sales_by_sku[sku]),
                    current_price=price,
                    previous_price=previous,
                    target_days=self._target_days.get(sku, 21),
                )
            )
        return snapshots
