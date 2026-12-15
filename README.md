# Shelftrace

When a customer pays more than the shelf price, the store needs to know which offer applied at checkout and how much was at stake. Shelftrace reconstructs the price from an approved schedule, ranks discrepancies by amount, and gives reviewers the source rows behind each decision. A local text classifier suggests which team to investigate first.

[![A reviewer traces a C$24 overcharge to a missed member offer](docs/media/shelftrace.gif)](docs/media/shelftrace.mp4)

[Watch the 16-second film with sound · 1080p](docs/media/shelftrace.mp4)

![Exception desk showing a C$24 overcharge on four packs of coffee](docs/desk.png)

## Follow a receipt

Open **TX-8150** in the synthetic Toronto batch. The base price was C$18.99. A public offer lowered it to C$13.99 and an eligible higher-priority club offer lowered it to C$12.99. The till charged the base price on four units. The reviewer can inspect the three rules, read the register note, compare it with a similar past example and download a JSON evidence packet.

The sample contains 250 receipt lines across four fictional stores. Of these, 237 match, 13 need review and one lacks a base price. Quantifiable open exceptions include C$51.00 in overcharges and C$9.60 in undercharges. The missing price stays outside those totals.

![Reviewer selecting a cause and recording the evidence](docs/review.png)

## Run privately

Use Docker Compose v2, OpenSSL and a new checkout. The sign-in and signing secrets stay outside version control. Keep the .env file and database private.

```sh
umask 077
test ! -e .env && (
  echo SHELF_PASSWORD=$(openssl rand -hex 16)
  echo SHELF_SECRET=$(openssl rand -hex 42)
) > .env
docker compose build
docker compose run --rm api python -m shelf.store
docker compose up -d --wait
```

Open http://127.0.0.1:8962 and use SHELF_PASSWORD from .env. To start empty skip the sample loader. From another workstation, forward only the loopback port with `ssh -N -L 8962:127.0.0.1:8962 dhia`. [Mobile view](docs/mobile.png)

## Operating model

- Import a [schedule](samples/prices.csv) alongside [receipt lines](samples/receipts.csv). Use one unique event ID per line and exclude personal information. Both UTF-8 files are required. Maximum 5,000 rows and 1 MB per file, 64 rules per store and SKU. Use absolute, pre-tax CAD unit prices and ISO timestamps with an explicit UTC offset.
- Each batch is an independent snapshot. The time window includes the start and excludes the end. One active base price is mandatory. Eligible public and member offers compete by integer priority, largest first. The base applies when there are no eligible offers. Conflicts or missing bases withhold the expected price. The model does not choose prices. No coupon stacking, tax, returns, volume breaks, multi-currency or percentage discounts.
- Replaying the same pair of files reopens the original batch. Reusing an event ID across changed files rolls back the full import. Evidence includes source record numbers, file SHA-256 digests, the retained matching rules, observed prices and model version. Keep original CSVs separately for provenance.
- Reviewers choose the cause, document evidence and resolve, dismiss or reopen exceptions. Transactions guard against stale revisions. The append-only history links successive decisions with SHA-256 checksums. A database administrator can still rewrite local storage. No payment, refund or till system receives updates.
- Session-authenticated GET routes include /api/batches, /api/batches/{id} and /api/cases/{id}. The latter exports an evidence packet with internal notes. GET /health probes SQLite readiness.

## Local model and evaluation

The model builds TF-IDF vectors over words and four-character fragments from [32 labelled examples](shelf/examples.tsv). It uses squared cosine scores across five nearest neighbours. Weak or ambiguous matches cause abstention. The interface exposes the nearest supporting example, similarity and a suggested diagnostic step. Similarity is not a probability.

On [20 hand-authored probes](samples/evaluation.tsv), 19 predictions matched the expected label. One generic refund query was assigned to loyalty instead of manual review. The small synthetic set is a regression check. Validate on independent historical store incidents, review false assignments and tune abstention before operational use.

```sh
python3.12 -m venv .venv
. .venv/bin/activate
pip install -r requirements-dev.txt
python -m pytest -q
python -m shelf.triage samples/evaluation.tsv
```

## Read-only MCP

Run `docker compose exec -T api python -m shelf.bridge` from the checkout using a trusted stdio client. Three tools list recent imports, page unresolved cases and check a receipt by internal ID. Try “Find the highest-impact unresolved receipt and show which offer won, citing source records.” Tool results exclude receipt notes and reviewer history. Other operational fields are visible. The operator requires trusted local container access. Never give general Docker permissions to retail staff.

## Deployment boundaries

This single-reviewer work sample uses SQLite and a private loopback listener. The shared reviewer identity is suitable for isolated evaluation. Before multi-user deployment, implement named identities, store permissions, centrally enforced throttling, encrypted backups and retention controls. Use a trusted TLS reverse proxy with request limits and set SHELF_TLS=1 and SHELF_HOSTS for a non-loopback origin. Keep 127.0.0.1 in the allowed hosts for the readiness check. Run one worker for the local login throttle. Preserve the ledger volume across upgrades.

The bundled Manrope typeface is distributed under the [SIL Open Font License](shelf/static/OFL.txt).
