# Store catalog platform

Collects real product data from TopDawg, cleans and prices it, makes it searchable, and publishes selected products to a BigCommerce store.

This is a portfolio project, not a real shop. Orders are not fulfilled.

- **Catalog:** 89,731 products with 200,102 variants, all created from TopDawg records.
- **Store:** 220 of those products are in a BigCommerce trial store, with a customized Cornerstone theme. Selling prices are wholesale × 1.25.
- **Updates:** a daily job can collect changes and pass them on to search and the store. Live collection is off by default.

**Built with:** Python, FastAPI, SQLAlchemy, Postgres, Typesense, Next.js, Docker and BigCommerce Stencil.

**Data rule:** only real source records may enter the catalog database. There is no seed data. Tests use a separate database.

## Services

| Service | Address | Purpose |
|---|---|---|
| Frontend | http://127.0.0.1:3000 | Next.js dashboard |
| Backend | http://127.0.0.1:8001 | FastAPI; interactive docs at `/docs` |
| Postgres 16 | 127.0.0.1:5433 | Catalog database |
| Typesense | 127.0.0.1:8108 | Search |

All ports accept connections from this machine only. The dashboard and API have no login, so do not expose them.

## Start

Requires Docker.

```sh
cp .env.example .env    # then replace each CHANGE_ME
docker compose up -d --build --wait
```

Migrations run before the backend starts. `docker compose down` stops everything and keeps the data. Adding `-v` **deletes the database and search index**.

If you change `POSTGRES_PASSWORD` after the first start, also change it inside Postgres; the variable only applies when the database is created.

## Develop

Backend, from `backend/`, with Python 3.12 and the Compose databases running (tests use a separate database and search index):

```sh
python3.12 -m venv .venv
.venv/bin/pip install -e '.[dev]'
.venv/bin/pytest
.venv/bin/ruff check . && .venv/bin/ruff format --check .
.venv/bin/uvicorn app.main:app --reload --port 8002
```

New migration after changing models:

```sh
.venv/bin/alembic revision --autogenerate -m "describe the change"
```

Docker installs the exact versions in `requirements.lock`. Update that file when changing dependencies in `pyproject.toml`.

Frontend, from `frontend/`:

```sh
npm ci
npm run dev -- --port 3001
npm run typecheck
```

## Crawl

From `backend/`:

```sh
.venv/bin/python -m app.scraping.cli run --slice automotive-boating
.venv/bin/python -m app.scraping.cli status RUN_ID
.venv/bin/python -m app.scraping.cli resume RUN_ID
```

`run` without `--slice` covers everything in `config/topdawg_scope.toml`. `run` and `resume` refuse to start unless `TOPDAWG_LIVE_SCRAPING=true` and a permission record exists at `docs/permission.txt`. That file is private and not in this repository. Create your own only if TopDawg has given you permission.

A crawl saves source records unchanged in `source_product_records`. To create or update products from a finished crawl:

```sh
.venv/bin/python -m app.pipeline.cli import CRAWL_RUN_ID
```

The import is one transaction, so an error changes nothing. Invalid records go to `failed_records` with reasons. Importing the same data again makes no changes. Importing a newer crawl records each price, stock, title and other change in `product_history`.

It halts on 401, 403, a CAPTCHA, a changed page format, or 5 failures in a row. Find the cause before resuming.

## Process

```sh
.venv/bin/python -m app.pipeline.cli duplicates    # refresh the duplicate review list
.venv/bin/python -m app.pipeline.cli review ID rejected --reviewer NAME
.venv/bin/python -m app.pipeline.cli price         # load data/price-multipliers.csv
```

- **Cleaning:** rules are in `app/pipeline/normalize.py`, and category corrections in `config/category_aliases.toml`. After changing them, import the latest crawl again. The original text stays in `source_product_records`.
- **Duplicates:** pairs are only listed for review. Nothing is merged.
- **Prices:** fill in the multipliers, for example `Pets,1.6`. A category uses its own rule or the nearest parent's, so `Pets > Beds,1.8` overrides `Pets`. Blank means no selling price.

## Search

Browse the catalog at http://127.0.0.1:3000/products. After an import or a price change, update the index from `backend/`:

```sh
.venv/bin/python -m app.search.cli update     # changed variants only
.venv/bin/python -m app.search.cli rebuild    # everything; needed after changing the index fields
```

A rebuild fills a new index and then switches to it, so search keeps working. It takes about a minute.

- Search covers titles, brands, categories, colors, SKUs (with or without the supplier prefix) and UPCs. Add `in_descriptions=true` to include descriptions.
- Repeat a filter to match any of several values: `brand=A&brand=B`. Filters ignore upper and lower case.
- Discontinued variants are not in the index.
- Product images load from TopDawg's image server.

## BigCommerce

Set `BIGCOMMERCE_STORE_HASH` and `BIGCOMMERCE_ACCESS_TOKEN` in `.env`. Then, from `backend/`:

```sh
.venv/bin/python -m app.integrations.bigcommerce.cli dry-run
.venv/bin/python -m app.integrations.bigcommerce.cli dry-run --category "Pets > Toys"
.venv/bin/python -m app.integrations.bigcommerce.cli sync --products 1 11    # catalog IDs to add
.venv/bin/python -m app.integrations.bigcommerce.cli sync --add 200           # choose and add 200 more
.venv/bin/python -m app.integrations.bigcommerce.cli sync --add 50 --category Pets
.venv/bin/python -m app.integrations.bigcommerce.cli sync                     # update existing ones only
```

`dry-run` compares the catalog with the store and reports which products would be created or updated, and why others are held back. It only reads from the store. Full examples are saved in `data/bigcommerce/dry-run.json`.

- Products are held back if they have no selling price, are out of stock, have variants a shopper could not tell apart, or repeat a name or SKU already in use.
- `sync` adds the products you name and updates those already in the store. Unchanged products are skipped, and nothing is ever deleted.
- `--add` spreads its choice over departments, sections and brands. It skips products with no image or description and possible duplicates. Running it again adds more.
- Several products are sent at once, within BigCommerce's request limit. After a failure it goes one by one until one works, and it stops after five failures in a row.
- When the price covers several pieces, the product page shows the pack size under the price, in TopDawg's words.
- New products and categories are hidden. Later syncs never change a product's visibility.
- Later syncs do not replace the main image. If someone changes a product's variants in the store, that product is reported as failed so that it can be fixed by hand.
- If an answer from the store is lost, the next sync finds the product by SKU and does not create it again.
- Items that are not real goods, and categories TopDawg uses for records under review, are listed in `config/bigcommerce.toml`.

## Storefront theme

`storefront/theme` is BigCommerce's Cornerstone 6.24.0 (MIT license) with changes for this catalog. To preview it with live store data at http://127.0.0.1:3002:

```sh
storefront/preview.sh
```

`storefront/publish.sh` uploads the theme and makes it active at once. Afterwards, check under Storefront > Themes that it is active, because the tool can report success when an upload failed.

The preview publishes nothing, and Ctrl+C stops it. The key in `.env` needs the Themes permission (modify) and Sites & routes (read-only). The Stencil tool runs in Docker because it needs Node 24.

## Dashboard

Every number is read from the database when the page loads.

| Page | Shows |
|---|---|
| `/` | Totals, products by department and brand, crawl progress, coverage, changes, BigCommerce status |
| `/runs` | Every crawl, import and index update, with results, duration and errors |
| `/changes` | Price, stock, content and status changes |
| `/duplicates` | Possible duplicate pairs, with a form to record a decision. Nothing is merged |
| `/errors` | Rejected records and failed requests |
| `/sources` | Permission, live-collection switch, and the last crawl, import and CSV export |

- Coverage is measured against the parts of the site chosen for a crawl, never the whole TopDawg catalog.
- "Interrupted" means a run was started but no process is working on it. Continue a crawl with `resume`.
- A product with variants in two departments is counted once, under its main department.

## Keep the catalog current

The `daily` service runs once a day at `DAILY_UPDATE_TIME` in `DAILY_UPDATE_TIMEZONE` (both in `.env`). It needs `TOPDAWG_LIVE_SCRAPING=true`. It does four steps, and each starts only if the one before succeeded:

1. Crawl the whole scope, at no more than 1 request per second. Products in the partly collected section that were not reached are asked for again by ID.
2. Import the changes and recalculate prices.
3. Refresh search.
4. Update the products already in BigCommerce. It adds none and never changes visibility.

Every update is on the dashboard under Runs, with the reason if it failed.

- **Computer asleep or off:** the update runs when the computer and Docker are back. An interrupted crawl continues where it stopped, for up to 12 hours.
- **TopDawg unreachable:** the crawl is tried three times, 15 minutes apart. If access is refused, it stops at once and does not retry that day.
- **Products TopDawg no longer lists** become unavailable in the store. They are not deleted.
- **Safety stop:** if the share of products in stock falls by more than 20 points, or more than 10% of a department disappears, those changes are not passed on. Check the crawl first.
- **Variants added later** to a product already in the store are not added to it.

```sh
docker compose up -d daily          # start the schedule
docker compose logs -f daily        # watch it
docker compose stop daily           # stop the schedule
cd backend && .venv/bin/python -m app.tasks.daily run    # update now
```

After changing `.env` or the backend code, run `docker compose up -d --build daily`.

## Online demo

A read-only copy with a sample of 5,000 real products runs on free plans: `render.yaml` sets up the API and database on Render, and the dashboard in `frontend` runs on Vercel.

- **Render:** create a Blueprint from this repository.
- **Vercel:** import the repository with `frontend` as the root directory, and set `BACKEND_URL` to the Render address and `DEMO_MODE` to `true`.
- **Data:** put the database's external address in `.env` as `CLOUD_DATABASE_URL`, then run the command below from `backend/` and restart the Render service.

```sh
.venv/bin/python -m app.tasks.cloud_copy    # replaces the sample; this catalog is only read
```

The server sleeps when idle and takes a minute or two to wake. Search follows about two minutes later. Render deletes free databases after 30 days: create a new one and copy the sample again. Crawls and store updates never run online.

## Endpoints

| Path | Returns |
|---|---|
| `/health` | The API process is running |
| `/health/ready` | Database and Typesense status; 503 if either is down |
| `/api/v1/catalog/stats` | Row counts read from the database |
| `/api/v1/products/search` | Products with filters, sorting, pages and facet counts; all parameters are listed at `/docs` |
| `/api/v1/dashboard/...` | `overview`, `runs`, `runs/{id}`, `changes`, `duplicates`, `problems`, `sources` |
| `POST /api/v1/dashboard/duplicates/{id}/review` | Records a decision on a duplicate pair |

## Layout

- `backend/app`: API, models and services. `scraping` holds the crawler, `pipeline` the processing and `integrations` the BigCommerce code; `tasks` the daily update; `connectors` is empty
- `backend/migrations`: Alembic migrations
- `frontend`: dashboard
- `infrastructure`: reserved for deployment files
- `data/topdawg`: official CSV exports, ignored by git
- `backend/scripts`: the benchmark
- `storefront`: the BigCommerce theme and its preview script
