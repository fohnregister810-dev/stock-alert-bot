"""REST API клиент Wildberries (адаптер SnapshotSource с retry и без утечки токена)."""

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

DEFAULT_WB_STATS_BASE_URL = "https://statistics-api.wildberries.ru"
DEFAULT_WB_PRICES_BASE_URL = "https://discounts-prices-api.wildberries.ru"


def _to_decimal(value: object, *, fallback: Decimal | None = None) -> Decimal | None:
    if value is None:
        return fallback
    try:
        parsed = Decimal(str(value))
    except InvalidOperation:
        return fallback
    return parsed if parsed.is_finite() and parsed > 0 else fallback


class WildberriesSource:
    """Забирает остатки, продажи за 14 дней и цены WB, собирая ProductSnapshot."""

    def __init__(
        self,
        api_token: str,
        *,
        as_of_date: date | None = None,
        stats_base_url: str = DEFAULT_WB_STATS_BASE_URL,
        prices_base_url: str = DEFAULT_WB_PRICES_BASE_URL,
        previous_prices: dict[str, Decimal] | None = None,
        target_days_by_sku: dict[str, int] | None = None,
        client: httpx.Client | None = None,
        timeout: float = 15.0,
        policy: RetryPolicy | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if not api_token or not api_token.strip():
            raise ValueError("WB api_token не должен быть пустым")
        self._token = api_token.strip()
        self._as_of_date = as_of_date
        self._stats_base_url = stats_base_url.rstrip("/")
        self._prices_base_url = prices_base_url.rstrip("/")
        self._previous_prices = {k.upper(): v for k, v in (previous_prices or {}).items()}
        self._target_days = {k.upper(): v for k, v in (target_days_by_sku or {}).items()}
        self._external_client = client
        self._timeout = timeout
        self._policy = policy or RetryPolicy()
        self._sleep = sleep

    def fetch(self) -> list[ProductSnapshot]:
        run_date = self._as_of_date or date.today()
        date_from = (run_date - timedelta(days=SALES_WINDOW_DAYS - 1)).isoformat()
        headers = {"Authorization": self._token}

        if self._external_client is not None:
            return self._fetch_with_client(self._external_client, run_date, date_from, headers)
        with httpx.Client(timeout=self._timeout) as client:
            return self._fetch_with_client(client, run_date, date_from, headers)

    def _fetch_with_client(
        self,
        client: httpx.Client,
        run_date: date,
        date_from: str,
        headers: dict[str, str],
    ) -> list[ProductSnapshot]:
        stocks_raw = request_json_with_retry(
            client,
            "GET",
            f"{self._stats_base_url}/api/v1/supplier/stocks",
            source_name="Wildberries stocks",
            headers=headers,
            params={"dateFrom": date_from},
            policy=self._policy,
            sleep=self._sleep,
        )
        sales_raw = request_json_with_retry(
            client,
            "GET",
            f"{self._stats_base_url}/api/v1/supplier/sales",
            source_name="Wildberries sales",
            headers=headers,
            params={"dateFrom": date_from},
            policy=self._policy,
            sleep=self._sleep,
        )
        prices_raw = request_json_with_retry(
            client,
            "GET",
            f"{self._prices_base_url}/api/v2/list/goods/filter",
            source_name="Wildberries prices",
            headers=headers,
            params={"limit": 1000},
            policy=self._policy,
            sleep=self._sleep,
        )

        if not isinstance(stocks_raw, list) or not isinstance(sales_raw, list):
            raise PermanentSourceError("Wildberries: ожидались списки stocks и sales")

        stock_fbo: dict[str, int] = defaultdict(int)
        stock_fbs: dict[str, int] = defaultdict(int)
        names: dict[str, str] = {}
        fallback_prices: dict[str, Decimal] = {}

        for row in stocks_raw:
            if not isinstance(row, dict):
                continue
            sku = str(row.get("supplierArticle") or row.get("nmId") or "").strip().upper()
            if not sku:
                continue
            qty = max(0, int(row.get("quantity", 0) or 0))
            warehouse_type = str(row.get("warehouseType") or "FBO").strip().upper()
            if warehouse_type == "FBS" or bool(
                row.get("isSupply") is False and row.get("isRealization") is False
            ):
                stock_fbs[sku] += qty
            else:
                stock_fbo[sku] += qty
            name = str(row.get("subject") or row.get("brand") or sku).strip()
            names.setdefault(sku, name or sku)
            price = _to_decimal(row.get("Price"))
            if price is not None:
                fallback_prices.setdefault(sku, price)

        window_start = run_date - timedelta(days=SALES_WINDOW_DAYS - 1)
        sales_by_sku: dict[str, list[int]] = defaultdict(lambda: [0] * SALES_WINDOW_DAYS)
        for row in sales_raw:
            if not isinstance(row, dict):
                continue
            sku = str(row.get("supplierArticle") or row.get("nmId") or "").strip().upper()
            if not sku:
                continue
            sale_id = str(row.get("saleID") or "S")
            if sale_id.startswith("R"):  # возврат не считается продажей
                continue
            raw_date = str(row.get("date") or "")[:10]
            try:
                sale_day = date.fromisoformat(raw_date)
            except ValueError:
                continue
            offset = (sale_day - window_start).days
            if 0 <= offset < SALES_WINDOW_DAYS:
                sales_by_sku[sku][offset] += max(1, int(row.get("quantity", 1) or 1))
            names.setdefault(sku, str(row.get("subject") or sku).strip() or sku)

        current_prices: dict[str, Decimal] = {}
        goods_list = (
            prices_raw.get("data", {}).get("listGoods", [])
            if isinstance(prices_raw, dict) and isinstance(prices_raw.get("data"), dict)
            else []
        )
        if isinstance(goods_list, list):
            for item in goods_list:
                if not isinstance(item, dict):
                    continue
                sku = str(item.get("vendorCode") or item.get("nmID") or "").strip().upper()
                if not sku:
                    continue
                sizes = item.get("sizes") or []
                price_value = None
                if isinstance(sizes, list) and sizes and isinstance(sizes[0], dict):
                    price_value = _to_decimal(
                        sizes[0].get("discountedPrice") or sizes[0].get("price")
                    )
                if price_value is None:
                    price_value = _to_decimal(item.get("price"))
                if price_value is not None:
                    current_prices[sku] = price_value

        all_skus = sorted(set(stock_fbo) | set(stock_fbs) | set(sales_by_sku) | set(current_prices))
        snapshots: list[ProductSnapshot] = []
        for sku in all_skus:
            price = current_prices.get(sku) or fallback_prices.get(sku)
            if price is None:
                continue
            snapshots.append(
                ProductSnapshot(
                    sku=sku,
                    name=names.get(sku, sku),
                    marketplace=Marketplace.WB,
                    stock_fbo=stock_fbo.get(sku, 0),
                    stock_fbs=stock_fbs.get(sku, 0),
                    sales_14d=tuple(sales_by_sku[sku]),
                    current_price=price,
                    previous_price=self._previous_prices.get(sku),
                    target_days=self._target_days.get(sku, 21),
                )
            )
        return snapshots
