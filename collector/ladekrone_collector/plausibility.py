"""Preisprüfung: meldet auffällige Preise je Ladenetz, ändert aber keine.

Verglichen werden die regulären Ad-hoc-Preise je Quelle, Ladenetz und Stromart:

- ``jump``: Der mittlere Preis eines Netzes springt von einem Lauf zum nächsten stark.
  Passt der Sprung zur Mehrwertsteuer, steht ``tax`` dabei.
- ``double_tax``: Das Netz ist deutlich teurer als üblich, und seine Preise werden erst
  ohne 19 % glatt, auf einen halben Cent. So sah Aral pulse aus (Issue 25). Ein glatter
  Nettopreis auf ganze Cent zählt nicht, denn viele Quellen runden so. Doppelte Steuer
  auf einen ganzen Centbetrag fällt deshalb nur beim Wechsel auf, als ``jump``.
- ``outlier``: Einzelne Stationen liegen weit neben dem mittleren Preis ihres Netzes.
- ``range``: Preise, die es so kaum gibt, etwa Cent statt Euro.

Ein Befund ist ein Hinweis zum Nachsehen, kein Beweis. Der Stand der Netze und die
bekannten Befunde liegen mit im Preisverlauf, damit nur neue Befunde warnen.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterator
from datetime import date, timedelta
from statistics import median
from typing import Any

from .history import reference_price

VAT = 1.19
MIN_STATIONS = 5
MIN_STATIONS_OUTLIER = 10
JUMP = 0.15
TAX_TOLERANCE = 0.01
KEEP_JUMP = timedelta(days=7)
# Ab diesem Abstand zum üblichen Preis aller Netze kommt doppelte Steuer in Betracht
DOUBLE_TAX_LEVEL = 1.15
DOUBLE_TAX_SHARE = 0.8
OUTLIER_FACTOR = 2.0
# 0 € ist kostenloses Laden und kein Fehler
LOWEST = 0.05
HIGHEST = 1.5
EXAMPLES = 5

Network = tuple[str, str, str]


def _prices(record: dict) -> Iterator[tuple[str, float]]:
    """Je Stromart der günstigste reguläre Ad-hoc-Preis der Station."""
    rates = record.get("r") or []
    best: dict[str, float] = {}
    for group in record.get("g") or []:
        current = group.get("c")
        picked = [rates[i] for i in group.get("r") or [] if 0 <= i < len(rates)]
        price = reference_price({"r": picked})
        if current and price is not None:
            best[current] = min(price, best.get(current, price))
    yield from best.items()


def _round_only_without_tax(price: float) -> bool:
    """Wird der Preis erst ohne Mehrwertsteuer glatt, und zwar auf einen halben Cent?

    Ganze Cent zählen nicht: Viele Quellen melden den Nettopreis auf Cent gerundet. Aus
    0,76 € brutto werden so 0,64 € netto und 0,7616 €, ganz ohne doppelte Steuer.
    """
    net = price / VAT
    half_cents = round(net * 200)
    return (
        half_cents % 2 == 1
        and abs(price - round(price, 2)) > 0.0015
        and abs(net - half_cents / 200) < 0.0002
    )


def _entry(kind: str, network: Network, stations: int, **details: Any) -> dict[str, Any]:
    source, operator, current = network
    return {
        "kind": kind,
        "source": source,
        "operator": operator,
        "current": current,
        "stations": stations,
        **details,
    }


def _examples(items: list[tuple[str, float]]) -> list[dict[str, Any]]:
    return [{"id": station_id, "price": price} for station_id, price in items[:EXAMPLES]]


def _jump(before: float, now: float) -> dict[str, Any] | None:
    if before <= 0 or now <= 0 or abs(now / before - 1) < JUMP:
        return None
    ratio = max(now / before, before / now)
    return {"from": before, "to": now, "tax": abs(ratio - VAT) <= TAX_TOLERANCE}


def _key(finding: dict[str, Any]) -> str:
    return "|".join(finding[part] for part in ("kind", "source", "operator", "current"))


def check(state: dict[str, Any], stations: list[dict], today: date) -> list[dict[str, Any]]:
    """Prüft alle Netze, merkt sich ihren Stand in ``state`` und liefert die Befunde.

    Jeder Befund trägt ``since``, den Tag des ersten Auftretens, und ``new``, wenn ihn
    der vorige Lauf noch nicht kannte.
    """
    networks: dict[Network, list[tuple[str, float]]] = defaultdict(list)
    for record in stations:
        operator = record.get("o") or record.get("b")
        if not operator:
            continue
        for current, price in _prices(record):
            networks[(record["s"], operator, current)].append((record["id"], price))

    levels: dict[Network, float] = {
        network: round(median(price for _id, price in items), 4)
        for network, items in networks.items()
        if len(items) >= MIN_STATIONS
    }
    # Jedes Netz zählt einmal, sonst bestimmten die größten allein, was üblich ist.
    usual = {
        current: median(level for (_s, _o, c), level in levels.items() if c == current)
        for current in {network[2] for network in levels}
    }

    stored = state.get("checks")
    stored = stored if isinstance(stored, dict) else {}
    old_levels = stored.get("levels") or {}
    old_findings = stored.get("findings") or {}
    day = today.isoformat()
    findings: list[dict[str, Any]] = []

    for network, items in sorted(networks.items()):
        off_range = [i for i in items if 0 < i[1] < LOWEST or i[1] > HIGHEST]
        if off_range:
            findings.append(_entry("range", network, len(off_range), examples=_examples(off_range)))
        level = levels.get(network)
        if not level:
            continue

        jump = _jump(old_levels.get("|".join(network)) or 0, level)
        if jump is None:
            # Ein Sprung bleibt einige Tage stehen, solange der neue Preis gilt.
            known = old_findings.get("|".join(("jump", *network)))
            if (
                known
                and date.fromisoformat(known["since"]) + KEEP_JUMP > today
                and _jump(known["from"], level)
            ):
                jump = {"from": known["from"], "to": level, "tax": known["tax"]}
        if jump:
            findings.append(_entry("jump", network, len(items), **jump))

        suspicious = sum(_round_only_without_tax(price) for _id, price in items)
        if (
            level >= usual[network[2]] * DOUBLE_TAX_LEVEL
            and suspicious >= len(items) * DOUBLE_TAX_SHARE
        ):
            findings.append(
                _entry("double_tax", network, suspicious, price=level, net=round(level / VAT, 4))
            )

        if len(items) >= MIN_STATIONS_OUTLIER:
            outliers = [
                i
                for i in items
                if i[1] > 0
                and i not in off_range
                and not level / OUTLIER_FACTOR < i[1] < level * OUTLIER_FACTOR
            ]
            if outliers:
                findings.append(
                    _entry(
                        "outlier",
                        network,
                        len(outliers),
                        price=level,
                        examples=_examples(outliers),
                    )
                )

    for finding in findings:
        known = old_findings.get(_key(finding))
        repeated = known and (finding["kind"] != "jump" or known["from"] == finding["from"])
        finding["since"] = known["since"] if repeated else day
        finding["new"] = not repeated

    state["checks"] = {
        "levels": {"|".join(network): level for network, level in levels.items()},
        "findings": {
            _key(f): {k: f[k] for k in ("since", "from", "tax") if k in f} for f in findings
        },
    }
    return findings


def _euro(value: float) -> str:
    text = f"{value:.4f}".rstrip("0")
    whole, _, cents = text.partition(".")
    return f"{whole},{cents.ljust(2, '0')} €"


def describe(finding: dict[str, Any]) -> str:
    """Ein Befund als deutscher Satz für Protokoll und Zusammenfassung."""
    kind = finding["kind"]
    if kind == "jump":
        hint = " – Unterschied passt zu 19 % Mehrwertsteuer" if finding["tax"] else ""
        text = f"mittlerer Preis von {_euro(finding['from'])} auf {_euro(finding['to'])}{hint}"
    elif kind == "double_tax":
        text = (
            f"{_euro(finding['price'])} ist ungewöhnlich teuer und nur ohne Mehrwertsteuer "
            f"glatt ({_euro(finding['net'])}) – vielleicht doppelt besteuert"
        )
    else:
        examples = ", ".join(_euro(e["price"]) for e in finding["examples"])
        text = f"{finding['stations']} Stationen mit auffälligem Preis ({examples})"
        if kind == "outlier":
            text += f", üblich sind hier {_euro(finding['price'])}"
    return f"{finding['operator']} ({finding['source']}, {finding['current'].upper()}): {text}"
