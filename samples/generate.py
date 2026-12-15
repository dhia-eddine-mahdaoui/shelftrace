"""Synthetic CAD unit prices and receipt lines. No customer identifiers."""

import csv
import random
from pathlib import Path

rng = random.Random(25)
dest = Path(__file__).parent
products = [
    ("Single-origin coffee", "CF-100", 1899, 1399),
    ("Oat drink", "OT-201", 499, 399),
    ("Pure maple syrup", "SY-527", 1499, 1199),
    ("Granola clusters", "GR-392", 749, 599),
    ("Wild blueberry jam", "JM-453", 929, 829),
    ("Extra virgin olive oil", "OL-913", 2199, 1699),
    ("Jasmine rice", "RC-803", 1199, 999),
    ("Sparkling water", "WT-222", 349, 249),
    ("Cocoa powder", "CP-708", 849, 679),
]
stores = ["Queen West", "Leslieville", "The Annex", "High Park"]


def price(i):
    return f"{i // 100}.{i % 100:02}"


def name(i):
    return stores[i].replace(" ", "-")


def date(day):
    return f"2026-11-{day:02}T00:00:00-05:00"


with (
    (dest / "prices.csv").open("w", newline="") as p,
    (dest / "receipts.csv").open("w", newline="") as r,
):
    a = csv.writer(p, lineterminator="\n")
    b = csv.writer(r, lineterminator="\n")
    a.writerow("rule_id store sku start end audience priority price".split())
    b.writerow(
        "event_id store sku product observed_at member units shelf paid note".split()
    )
    for s in range(4):
        for i, (product, sku, base, sale) in enumerate(products):
            for rule, amount, audience, start, end, k in [
                ("BASE", base, "base", 1, 30, 0),
                ("SAVE", sale, "public", 22, 29, 5),
                ("CLUB", sale - 100, "member", 24, 28, 9),
            ]:
                a.writerow(
                    [
                        f"{rule}-{s}{i:02}",
                        name(s),
                        sku,
                        date(start),
                        date(end),
                        audience,
                        k,
                        price(amount),
                    ]
                )
    issues = [
        (
            0,
            0,
            "yes",
            4,
            1299,
            1899,
            "Register cache still holds the old catalog file after overnight sync.",
        ),
        (
            1,
            2,
            "no",
            3,
            1199,
            1499,
            "Weekend promotion ended early on the store calendar.",
        ),
        (2, 5, "yes", 2, 1599, 1199, "Coupon stacked twice during sale."),
        (3, 1, "yes", 5, 299, 399, "Rewards lookup failed after card scan."),
        (0, 6, "no", 1, 1199, 999, "Old shelf ticket remains beside new stock."),
        (2, 4, "yes", 2, 729, 829, "Missing membership token on receipt."),
        (3, 7, "no", 1, 249, 349, "Awaiting more information."),
        (0, 8, "no", 2, 679, 599, "Flash sale markdown applied again."),
        (1, 3, "no", 1, 749, 599, "Aisle label printer jam."),
        (1, 0, "no", 1, 1399, 1899, "Till missed the morning batch update."),
        (0, 1, "no", 3, 399, 499, "POS update missing on one lane."),
        (2, 7, "yes", 2, 149, 249, "Member ID absent at checkout."),
    ]
    for j in range(249):
        if j < len(issues):
            s, i, member, q, shelf, paid, note = issues[j]
        else:
            s = rng.randrange(4)
            i = rng.randrange(len(products))
            member = rng.choice(["yes", "no"])
            q = 1
            shelf = paid = products[i][3] - (100 if member == "yes" else 0)
            note = ""
        product, sku, *_ = products[i]
        b.writerow(
            [
                f"TX-{8150 + j}",
                name(s),
                sku,
                product,
                f"2026-11-25T{10 + j % 9:02}:{(17 + j * 7) % 60:02}:00-05:00",
                member,
                q,
                price(shelf),
                price(paid),
                note,
            ]
        )
    b.writerow(
        [
            "TX-8441",
            name(2),
            "FR-777",
            "Pear nectar",
            "2026-11-25T11:35:00-05:00",
            "no",
            3,
            "2.99",
            "2.99",
            "New assortment.",
        ]
    )
