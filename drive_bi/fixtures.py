"""Générateur de lots déterministes et intégralement fictifs."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from random import Random


START_DATE = "2026-11-02"
INCIDENT_DATE = "2026-11-28"
TIMEZONE = timezone.utc
STORES = (
    ("D01", "Drive de Bel-Orme"),
    ("D02", "Drive du Val-des-Aunes"),
    ("D03", "Drive des Prairies"),
    ("D04", "Drive de Mont-Érable"),
)
PRODUCTS = (
    ("F01", "Lait demi-écrémé", "Frais", 109),
    ("F02", "Yaourt nature", "Frais", 189),
    ("F03", "Œufs plein air", "Frais", 359),
    ("E01", "Riz basmati", "Épicerie", 289),
    ("E02", "Pâtes penne", "Épicerie", 149),
    ("E03", "Tomates concassées", "Épicerie", 115),
    ("B01", "Jus de pomme", "Boissons", 249),
    ("B02", "Eau pétillante", "Boissons", 69),
    ("M01", "Lessive liquide", "Maison", 689),
    ("M02", "Liquide vaisselle", "Maison", 229),
)


@dataclass(frozen=True)
class Batch:
    key: str
    name: str
    description: str
    orders: tuple[dict, ...]
    stocks: tuple[dict, ...]


def stamp(day, hour, minute=0):
    return day.replace(hour=hour, minute=minute).isoformat(timespec="seconds")


def order(line, store, product, placed, ordered, picked, substituted, *, promotion=False, changed=None):
    return {
        "event_id": f"{line}-v1", "line_id": line, "store": store, "sku": product,
        "ordered_at": placed, "recorded_at": changed or placed,
        "ordered_units": ordered, "picked_units": picked, "substituted_units": substituted,
        "promotion": int(promotion),
    }


def stock(event, store, product, snapshot, available):
    return {
        "event_id": event, "store": store, "sku": product, "stock_at": snapshot,
        "available_units": available,
    }


def demo_batches():
    rng = Random(147087)
    starts = datetime.fromisoformat(START_DATE).replace(tzinfo=TIMEZONE)
    orders, stocks = [], []
    for offset in range(26):
        day = starts + timedelta(days=offset)
        for store, _ in STORES:
            for sku, *_ in PRODUCTS:
                qty = rng.randint(8, 24)
                short = rng.random() < 0.045
                available = 0 if short else rng.randint(30, 75)
                key = f"{offset:02}-{store}-{sku}"
                stocks.append(stock(f"S-{key}", store, sku, stamp(day, 9), available))
                orders.append(order(f"L-{key}", store, sku, stamp(day, 10), qty, 0 if short else qty,
                                    int(short and rng.random() < 0.2)))
    base = Batch("baseline", "Historique de référence", "26 jours de commandes sur quatre Drives fictifs.",
                 tuple(orders), tuple(stocks))

    day = datetime.fromisoformat(INCIDENT_DATE).replace(tzinfo=TIMEZONE)
    promotion_stocks = (
        stock("S-PROMO-D01-F01", "D01", "F01", stamp(day, 9, 50), 0),
        stock("S-PROMO-D02-F01", "D02", "F01", stamp(day, 6), 25),
        stock("S-PROMO-D03-F01", "D03", "F01", stamp(day, 9, 50), 42),
        stock("S-PROMO-D01-E01", "D01", "E01", stamp(day, 9, 50), 42),
        stock("S-PROMO-D02-E01", "D02", "E01", stamp(day, 9, 50), 25),
        stock("S-PROMO-D02-B01", "D02", "B01", stamp(day, 9, 50), 38),
        stock("S-PROMO-D03-B01", "D03", "B01", stamp(day, 9, 50), 38),
    )
    promo_orders = (
        order("PROMO-D01-F01", "D01", "F01", stamp(day, 10), 30, 0, 6, promotion=True),
        order("PROMO-D02-F01", "D02", "F01", stamp(day, 10), 28, 12, 4, promotion=True),
        order("PROMO-D03-F01", "D03", "F01", stamp(day, 10), 32, 29, 1, promotion=True),
        order("PROMO-D04-F01", "D04", "F01", stamp(day, 10), 26, 23, 0, promotion=True),
        order("PROMO-D01-E01", "D01", "E01", stamp(day, 10), 15, 15, 0),
        order("PROMO-D02-E01", "D02", "E01", stamp(day, 10), 13, 13, 0),
        order("PROMO-D02-B01", "D02", "B01", stamp(day, 10), 20, 20, 0),
        order("PROMO-D03-B01", "D03", "B01", stamp(day, 10), 18, 18, 0),
    )
    incident = Batch("incident", "Promotion et écarts de disponibilité",
                     "Un stock à zéro, un flux périmé, un écart de préparation et une source sans relevé de départ.",
                     promo_orders + (promo_orders[0].copy(),), promotion_stocks)
    next_day = day + timedelta(days=1)
    corrections = (
        {**promo_orders[1], "event_id": "PROMO-D02-F01-v2", "recorded_at": stamp(next_day, 8),
         "picked_units": 18, "substituted_units": 4},
        {**promo_orders[6], "event_id": "PROMO-D02-B01-v2", "recorded_at": stamp(next_day, 8),
         "picked_units": 19},
    )
    recovered = Batch("reprise", "Correction tardive et reprise du flux",
                      "Un relevé horodaté avant la commande arrive le lendemain avec deux corrections de préparation.",
                      corrections, (stock("S-REPRISE-D02-F01", "D02", "F01", stamp(day, 9, 55), 0),))
    bad = Batch("invalide", "Lot défectueux à bloquer",
                "Un identifiant déjà attribué à un autre contenu et une quantité préparée incohérente.",
                (
                    {**promo_orders[0], "picked_units": 1},
                    {**promo_orders[3], "event_id": "PROMO-D04-F01-incorrect", "picked_units": 27},
                    {**promo_orders[4], "event_id": "PROMO-D01-E01-incorrect",
                     "recorded_at": stamp(day, 9, 10)},
                ), ())
    return {batch.key: batch for batch in (base, incident, recovered, bad)}
