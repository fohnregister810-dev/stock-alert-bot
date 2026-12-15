"""Полностью синтетический набор из 12 товаров. Совпадения с реальными брендами случайны."""

from __future__ import annotations

from decimal import Decimal

from ..models import Marketplace, ProductSnapshot

_WB = Marketplace.WB
_OZ = Marketplace.OZON

# 001-004: КРИТИЧНО (< 7 дней); 005-007: ВНИМАНИЕ (7 и 14 дней включительно);
# 008-010: ОК (> 14 дней); 011-012: НЕТ ПРОДАЖ. Числа подобраны как демонстрация
# границ и округления, а не как рыночная статистика.
DEMO_PRODUCTS: tuple[ProductSnapshot, ...] = (
    ProductSnapshot(
        sku="DEMO-001",
        name="Термокружка походная 450 мл",
        marketplace=_WB,
        stock_fbo=0,
        stock_fbs=6,
        sales_14d=(1, 2, 2, 3, 2, 2, 1, 2, 3, 2, 2, 2, 2, 2),
        current_price=Decimal("1290.00"),
        previous_price=Decimal("1290.00"),
    ),
    ProductSnapshot(
        sku="DEMO-002",
        name="Органайзер для кабелей, 5 секций",
        marketplace=_OZ,
        stock_fbo=15,
        stock_fbs=0,
        sales_14d=(2, 4, 3, 3, 5, 2, 4, 3, 2, 4, 3, 2, 3, 2),
        current_price=Decimal("749.00"),
        previous_price=Decimal("899.00"),
        target_days=30,
    ),
    ProductSnapshot(
        sku="DEMO-003",
        name="Ночник LED с датчиком движения",
        marketplace=_WB,
        stock_fbo=4,
        stock_fbs=5,
        sales_14d=(2, 2, 1, 3, 2, 2, 2, 1, 2, 3, 2, 2, 2, 2),
        current_price=Decimal("2190.00"),
        previous_price=Decimal("2190.00"),
    ),
    ProductSnapshot(
        sku="DEMO-004",
        name="Массажный валик ручной",
        marketplace=_OZ,
        stock_fbo=0,
        stock_fbs=0,
        sales_14d=(0, 1, 0, 0, 1, 0, 1, 0, 0, 1, 0, 0, 1, 2),
        current_price=Decimal("1150.00"),
        previous_price=Decimal("1000.00"),
    ),
    ProductSnapshot(
        sku="DEMO-005",
        name="Коврик для йоги 6 мм",
        marketplace=_WB,
        stock_fbo=21,
        stock_fbs=0,
        sales_14d=(4, 2, 3, 5, 2, 3, 4, 2, 3, 4, 2, 3, 3, 2),
        current_price=Decimal("1590.00"),
        previous_price=Decimal("1590.00"),
    ),
    ProductSnapshot(
        sku="DEMO-006",
        name="Бутылка спортивная 700 мл",
        marketplace=_OZ,
        stock_fbo=10,
        stock_fbs=10,
        sales_14d=(1, 2, 3, 2, 1, 3, 2, 2, 3, 1, 2, 2, 2, 2),
        current_price=Decimal("1390.00"),
        previous_price=Decimal("1590.00"),
    ),
    ProductSnapshot(
        sku="DEMO-007",
        name="Подставка для ноутбука складная",
        marketplace=_WB,
        stock_fbo=8,
        stock_fbs=6,
        sales_14d=(1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1),
        current_price=Decimal("765.00"),
        previous_price=Decimal("900.00"),
        target_days=30,
    ),
    ProductSnapshot(
        sku="DEMO-008",
        name="Набор силиконовых крышек",
        marketplace=_OZ,
        stock_fbo=30,
        stock_fbs=10,
        sales_14d=(2, 1, 2, 3, 2, 2, 1, 2, 2, 3, 2, 2, 2, 2),
        current_price=Decimal("890.00"),
        previous_price=Decimal("890.00"),
    ),
    ProductSnapshot(
        sku="DEMO-009",
        name="Плечевая сумка-холодильник",
        marketplace=_WB,
        stock_fbo=100,
        stock_fbs=30,
        sales_14d=(0, 1, 0, 2, 1, 0, 1, 1, 0, 1, 2, 1, 1, 3),
        current_price=Decimal("990.00"),
        previous_price=Decimal("990.00"),
    ),
    ProductSnapshot(
        sku="DEMO-010",
        name="Лампа настольная складная",
        marketplace=_WB,
        stock_fbo=15,
        stock_fbs=15,
        sales_14d=(3, 2, 2, 1, 2, 3, 2, 2, 3, 1, 2, 2, 2, 1),
        current_price=Decimal("1190.00"),
        previous_price=Decimal("1690.00"),
    ),
    ProductSnapshot(
        sku="DEMO-011",
        name="Чехол для очков жёсткий",
        marketplace=_OZ,
        stock_fbo=12,
        stock_fbs=8,
        sales_14d=(0,) * 14,
        current_price=Decimal("650.00"),
        previous_price=Decimal("650.00"),
    ),
    ProductSnapshot(
        sku="DEMO-012",
        name="Расчёска-массажёр деревянная",
        marketplace=_WB,
        stock_fbo=0,
        stock_fbs=0,
        sales_14d=(0,) * 14,
        current_price=Decimal("320.00"),
        previous_price=None,
    ),
)
