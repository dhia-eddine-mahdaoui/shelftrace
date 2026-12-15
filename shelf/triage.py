"""Small, inspectable local text classifier. No network or model downloads."""

import math
import re
from collections import Counter
from functools import lru_cache
from pathlib import Path

RESOURCE = Path(__file__).with_name("examples.tsv")
ACTIONS = {
    "Register sync": "Compare the till’s last acknowledged price file with the approved schedule. Recheck another lane.",
    "Shelf label": "Check the printed label and its effective date. Verify a new scan against the approved offer.",
    "Loyalty": "Check the membership event and receipt timestamp. Test both member and standard baskets.",
    "Promotion": "Check activation, end time and offer priority in the campaign history.",
    "Manual review": "Obtain a shelf photo and the till event log before assigning a cause.",
    "Schedule gap": "Request a valid base price and an unambiguous offer schedule for this store and SKU.",
}


def tokens(note):
    words = re.findall(r"[a-z]+", note.lower())
    words = [
        w
        for w in words
        if len(w) > 2
        and w
        not in {
            "the",
            "was",
            "for",
            "from",
            "not",
            "and",
            "but",
            "with",
            "are",
            "has",
            "show",
            "price",
        }
    ]
    return Counter(
        words + ["#" + w[i : i + 4] for w in words for i in range(len(w) - 3)]
    )


@lru_cache(maxsize=1)
def fit():
    rows = []
    for i, line in enumerate(RESOURCE.read_text().splitlines(), 1):
        label, example = line.split("\t")
        rows.append((label, example, tokens(example), i))
    counts = Counter(k for _, _, row, _ in rows for k in row)
    weights = {
        k: (1 + math.log((len(rows) + 1) / (n + 1)))
        * (0.55 if k.startswith("#") else 1)
        for k, n in counts.items()
    }
    return weights, [
        (label, example, vector(row, weights), i) for label, example, row, i in rows
    ]


def vector(row, weights):
    values = {k: math.sqrt(n) * weights.get(k, 3) for k, n in row.items()}
    norm = math.sqrt(sum(v * v for v in values.values())) or 1
    return {k: v / norm for k, v in values.items()}


def classify(note):
    weights, examples = fit()
    x = vector(tokens(note), weights)
    nearest = sorted(
        [
            (sum(x.get(k, 0) * v for k, v in row.items()), label, example, i)
            for label, example, row, i in examples
        ],
        reverse=True,
    )
    scores = Counter()
    for sim, label, _, _ in nearest[:5]:
        scores[label] += sim**2
    top = scores.most_common()
    best = top[0][0]
    hit = next(row for row in nearest if row[1] == best)
    runner = top[1][1] if len(top) > 1 else 0
    abstain = hit[0] < 0.27 or top[0][1] < runner * 1.45
    label = "Manual review" if abstain else best
    return {
        "label": label,
        "similarity": round(hit[0] * 100),
        "example": hit[2] if not abstain else None,
        "example_id": hit[3] if not abstain else None,
        "action": ACTIONS[label],
        "model": "tfidf-knn-v1",
    }


if __name__ == "__main__":
    import sys

    results = Counter()
    for line in Path(sys.argv[1]).read_text().splitlines():
        expected, note = line.split("\t")
        actual = classify(note)["label"]
        results[expected, actual] += 1
    for k, n in sorted(results.items()):
        print(k, n)
    print(sum(n for (a, b), n in results.items() if a == b), "/", sum(results.values()))
