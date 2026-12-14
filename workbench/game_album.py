"""Álbum del Callejón. Los dos dispositivos reconstruyen las mismas cartas a partir de los hechos."""
from collections import defaultdict
from datetime import date
import json


# The stable slot of each print is shared with juego.js: 0–19 normal, 20–39 chromatic.
TIERS = ((0, 1, 2, 3, 4, 5, 12), (6, 7, 8, 13, 15, 16), (9, 10, 14, 17, 18), (11, 19))
PRICES = (5, 15, 35, 80, 240)
BASE_TIERS = {card: tier for tier, group in enumerate(TIERS) for card in group}
CARD_COUNT = len(BASE_TIERS)


def set_cards(day):
    """Separate draws for rarity, character and finish. Keep in sync with juego.js."""
    state = int(day.replace("-", "")) * 2654435761 & 0xffffffff

    def draw(limit):
        nonlocal state
        state ^= (state << 13) & 0xffffffff
        state ^= state >> 17
        state ^= (state << 5) & 0xffffffff
        return state % limit

    cards = []
    for _ in range(3):
        roll = draw(100)
        tier = 0 if roll < 58 else 1 if roll < 86 else 2 if roll < 97 else 3
        pool = TIERS[tier]
        card = pool[draw(len(pool))]
        if draw(100) < 5:
            card += CARD_COUNT
        cards.append(card)
    return cards


def pack_cards(day):
    """La fecha identifica el sobre. Mantener este sorteo estable conserva las colecciones anteriores."""
    state = int(day.replace("-", "")) * 2654435761 & 0xffffffff
    cards = []
    for _ in range(3):
        state = (1664525 * state + 1013904223) & 0xffffffff
        roll, variant = state % 100, state // 100
        if roll < 58:
            cards.append(variant % 6)
        elif roll < 86:
            cards.append(6 + variant % 3)
        elif roll < 97:
            cards.append(9 + variant % 2)
        else:
            cards.append(11)
    return cards


def daily_tasks(counted, goals, local_day):
    """Cuenta cada tarea en el día en que alcanzó su meta del período."""
    groups, daily = defaultdict(list), defaultdict(set)
    for event in counted:
        if event["reason"] == "task":
            ref = str(event["ref"]).split("|")
            if len(ref) in (2, 3):
                groups[tuple(ref[:2])].append(event)
    for (task, _), marks in groups.items():
        for count, event in enumerate(marks, 1):
            detail = event.get("detail")
            if isinstance(detail, str):
                detail = json.loads(detail or "{}")
            target = detail.get("goal") if isinstance(detail, dict) else None
            if type(target) is not int or target < 1:
                target = goals.get(task) or 1
            if count >= target:
                daily[local_day(event)].add(task)
                break
    return daily


def collection(facts, daily, today):
    editions, sales = {}, {}
    for event in facts:
        if event["kind"] != "mark":
            continue
        ref = event.get("ref")
        if event["reason"] == "pack_open" and isinstance(ref, str):
            try:
                if date.fromisoformat(ref).isoformat() == ref:
                    detail = event.get("detail") or {}
                    if isinstance(detail, str):
                        detail = json.loads(detail)
                    edition = 2 if isinstance(detail, dict) and detail.get("edition") == 2 else 1
                    # If an older offline device also opened this day, preserve its original cards and sales.
                    editions[ref] = min(editions.get(ref, edition), edition)
            except ValueError:
                pass
        elif event["reason"] == "card_sale":
            sales.setdefault(ref, event)
    packs = {day: (pack_cards(day) if editions[day] == 1 else set_cards(day)) for day in sorted(editions)}
    copies = [[] for _ in range(CARD_COUNT * 2)]
    for day, cards in packs.items():
        for slot, card in enumerate(cards):
            ref = f"{day}/{slot}" if editions[day] == 1 else f"v2/{day}/{slot}"
            copies[card].append(ref)
    cards, credits = [], []
    for card, owned in enumerate(copies):
        price = PRICES[BASE_TIERS[card % CARD_COUNT] + card // CARD_COUNT]
        kept = [ref for ref in owned if ref not in sales]
        if owned and not kept:
            kept.append(owned[0])  # Ventas simultáneas: conservar siempre un ejemplar.
        for ref in owned:
            if ref in sales and ref != kept[0]:
                credits.append({**sales[ref], "kind": "earn", "coins": price, "detail": {}})
        cards.append({"count": len(kept), "price": price, "sell": kept[-1] if len(kept) > 1 else None})
    ready = sorted(day for day, tasks in daily.items() if len(tasks) >= 3 and day not in editions and day <= today)
    return {"today": today, "progress": min(3, len(daily.get(today, ()))), "ready": ready,
            "opened": packs, "cards": cards}, credits
