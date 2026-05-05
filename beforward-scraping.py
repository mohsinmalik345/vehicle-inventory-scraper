import requests
from bs4 import BeautifulSoup
import pandas as pd
import time
import random
import os
import math
from datetime import datetime, timezone, timedelta
import boto3
from botocore.exceptions import ClientError

# ─────────────────────────────────────────────
# CONFIG
# ─────────────────────────────────────────────
S3_BUCKET = "scraping-car-inventory"
S3_KEY = "inventory/cars_inventory.parquet"
LOCAL_PARQUET = "cars_inventory.parquet"

BASE_URL = (
    "https://www.beforward.jp/stocklist/"
    "stock_country=47/icon_promotion32=1/view_cnt=500/page={}/sortkey=n/"
    "from_stocklist=1/kmode=and/tp_country_id=40/alt_port_id=49/shipping_method=1/protection=1/city_delivery_flg=0/"
)

MAX_RETRIES = 3
PER_PAGE = 500

USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/122.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 Safari/605.1.15",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/121.0.0.0 Safari/537.36",
]

today = pd.Timestamp(datetime.now(timezone.utc).date())


# ─────────────────────────────────────────────
# S3 HELPERS
# ─────────────────────────────────────────────

def download_from_s3(s3_client, bucket, key, local_path):
    """Download parquet from S3. Returns True if found, False if not."""
    try:
        print("Downloading existing parquet from S3...")
        s3_client.download_file(bucket, key, local_path)
        print("Download complete.")
        return True
    except ClientError as e:
        if e.response["Error"]["Code"] in ("404", "NoSuchKey"):
            print("No existing parquet found. Starting fresh.")
            return False
        raise  # re-raise unexpected S3 errors


def upload_to_s3(s3_client, local_path, bucket, key):
    """Upload parquet to S3 with retry logic."""
    for attempt in range(1, MAX_RETRIES + 1):
        try:
            print(f"Uploading to S3 (attempt {attempt})...")
            s3_client.upload_file(local_path, bucket, key)
            print("Upload complete.")
            return
        except ClientError as e:
            print(f"Upload failed: {e}")
            if attempt < MAX_RETRIES:
                time.sleep(5)
    raise RuntimeError("S3 upload failed after all retries.")


# ─────────────────────────────────────────────
# SCRAPING HELPERS
# ─────────────────────────────────────────────

def make_session():
    session = requests.Session()
    session.headers.update({"User-Agent": random.choice(USER_AGENTS)})
    return session


def get_total_pages(session):
    """Fetch page 1 and extract total item count to calculate max pages."""
    url = BASE_URL.format(1)
    try:
        r = session.get(url, timeout=90)
        if r.status_code == 200:
            soup = BeautifulSoup(r.text, "html.parser")
            count_tag = soup.select_one(".search-count.fn-available-criteria-count")
            if count_tag:
                count_text = count_tag.get_text(strip=True).replace(",", "")
                total_items = int(count_text)
                total_pages = math.ceil(total_items / PER_PAGE)
                print(f"Total items: {total_items}, pages to scrape: {total_pages}")
                return total_pages
    except Exception as e:
        print(f"Error fetching total pages: {e}")

    print("Could not determine total pages. Defaulting to 25.")
    return 25


def get_text(parent, selector):
    tag = parent.select_one(selector)
    return tag.get_text(strip=True) if tag else ""


def parse_detailed_specs(car):
    specs = {
        "Model code": "",
        "Steering": "",
        "Fuel": "",
        "Seats": "",
        "Engine code": "",
        "Color": "",
        "Drive": "",
        "Doors": "",
    }
    table = car.select_one("table.table-detailed-spec")
    if not table:
        return specs

    for row in table.select("tr")[1:]:  # skip header
        cells = row.find_all(["td", "th"])
        for i in range(0, len(cells), 2):
            label_cell = cells[i]
            value_cell = cells[i + 1] if i + 1 < len(cells) else None
            if label_cell and value_cell:
                label = label_cell.get_text(strip=True)
                value = value_cell.get_text(strip=True)
                if label in specs:
                    specs[label] = value
    return specs


def parse_car(car):
    """Extract all fields from a single car <tr> element. Returns dict or None."""
    ref = get_text(car, ".veh-stock-no span").replace("Ref No.", "").strip()
    if not ref:
        return None

    link = car.select_one("a.vehicle-url-link")
    make, model = "", ""

    if link:
        href = link.get("href", "")
        parts = href.strip("/").split("/")
        if len(parts) >= 2:
            make = parts[0].capitalize()
            model = parts[1].replace("-", " ").title()

    name_text = get_text(car, ".make-model")
    words = name_text.split()

    year = words.pop(0) if words else ""

    if words and words[0].lower() == make.lower():
        words.pop(0)

    model_words = model.lower().split()
    if len(words) >= len(model_words):
        if [w.lower() for w in words[: len(model_words)]] == model_words:
            words = words[len(model_words):]

    additional_details = " ".join(words)

    mileage = get_text(car, ".mileage .val")
    engine = get_text(car, ".engine .val")
    trans = get_text(car, ".trans .val")
    location = get_text(car, ".stock-area span")

    total_price_spans = car.select(".total-price span")

    total_price = ""
    if total_price_spans:
        total_price = total_price_spans[-1].get_text(strip=True)

    price, status = "", ""
    if car.select_one(".vehicle-price .price"):
        price = car.select_one(".vehicle-price .price").get_text(strip=True)
        status = "Available"
    elif car.select_one(".price-col-sold"):
        status = "Sold"
    elif car.select_one(".price-col-under-offer"):
        status = "Under Offer"

    detailed = parse_detailed_specs(car)

    return {
        "Ref No": ref,
        "Year": year,
        "Make": make,
        "Model": model,
        "Variant": additional_details,
        "Mileage": mileage,
        "Engine": engine,
        "Transmission": trans,
        "Location": location,
        "Price": price if price else "N/A",
        "Total Price": total_price if total_price else "N/A",
        "Status": status,
        **detailed,
    }


def scrape_page(session, page):
    """Scrape a single page. Returns list of car dicts, or None on failure."""
    url = BASE_URL.format(page)
    print(f"Scraping page {page}...")

    for attempt in range(1, MAX_RETRIES + 1):
        try:
            # Rotate user agent each attempt
            session.headers.update({"User-Agent": random.choice(USER_AGENTS)})
            r = session.get(url, timeout=90)
            if r.status_code == 200:
                break
            print(f"  HTTP {r.status_code}, retrying ({attempt}/{MAX_RETRIES})...")
        except Exception as e:
            print(f"  Request error: {e}, retrying ({attempt}/{MAX_RETRIES})...")
        time.sleep(5)
    else:
        print(f"  Skipping page {page} after {MAX_RETRIES} retries.")
        return None

    soup = BeautifulSoup(r.text, "html.parser")
    cars = soup.find_all("tr", class_="stocklist-row")
    print(f"  Found {len(cars)} cars.")
    return cars


def scrape_all():
    """Scrape all pages and return a DataFrame of today's listings."""
    session = make_session()
    max_pages = get_total_pages(session)
    all_cars = []

    for page in range(1, max_pages + 1):
        cars = scrape_page(session, page)

        if cars is None:
            continue  # skip failed pages, don't stop entirely

        if not cars:
            print("No more vehicles found. Stopping.")
            break

        for car in cars:
            try:
                data = parse_car(car)
                if data:
                    all_cars.append(data)
            except Exception as e:
                print(f"  Error parsing car: {e}")

        time.sleep(random.uniform(1.5, 3.5))

    print(f"\nTotal cars scraped today: {len(all_cars)}")
    return pd.DataFrame(all_cars)


# ─────────────────────────────────────────────
# MERGE LOGIC
# ─────────────────────────────────────────────

def merge_with_history(old_df, new_df):
    """
    Merge today's scrape into the historical dataset.

    Rules:
    - New car       → add with full provenance metadata
    - Existing car  → update Last Seen + status change if needed
                      only overwrite fields if new value is non-empty
    - Vanished car  → not in today's scrape
                        missing 1 run  → "Unconfirmed"
                        missing 2+ runs → "Sold"
    """
    final_df = old_df.copy()
    new_refs = set(new_df["Ref No"].values)

    # ── Upsert new/existing cars ──────────────────────────────────────────
    new_rows = []  # collect new cars here, concat once after loop

    for _, row in new_df.iterrows():
        ref = row["Ref No"]

        if ref not in final_df["Ref No"].values:
            # NEW CAR
            new_row = row.to_dict()
            new_row["First Seen"] = today
            new_row["Last Seen"] = today
            new_row["Initial Status"] = row["Status"]
            new_row["Current Status"] = row["Status"]
            new_row["Status Change Date"] = pd.NaT
            new_rows.append(new_row)

        else:
            # EXISTING CAR
            idx = final_df.index[final_df["Ref No"] == ref][0]

            # Don't update Last Seen for cars already marked Sold
            if final_df.loc[idx, "Current Status"] != "Sold":
                final_df.loc[idx, "Last Seen"] = today

            # Status change detection
            if row["Status"] != final_df.loc[idx, "Current Status"]:
                final_df.loc[idx, "Current Status"] = row["Status"]
                final_df.loc[idx, "Status Change Date"] = today

            # Only overwrite fields with non-empty values
            for col in new_df.columns:
                new_val = row[col]
                if new_val not in ("", "N/A", None):
                    final_df.loc[idx, col] = new_val

    # ── Append all new cars at once ───────────────────────────────────────
    if new_rows:
        final_df = pd.concat(
            [final_df, pd.DataFrame(new_rows)], ignore_index=True
        )

    # ── Vanished car logic ────────────────────────────────────────────────
    yesterday = pd.Timestamp(today - timedelta(days=1))
    active_statuses = ["Available", "Under Offer", "Unconfirmed"]

    # Cars not seen today and still in an active state
    vanished_mask = (
        ~final_df["Ref No"].isin(new_refs)
        & final_df["Current Status"].isin(active_statuses)
    )

    # Missing for exactly 1 run → Unconfirmed
    vanished_once = vanished_mask & (final_df["Last Seen"] >= yesterday)

    # Missing for 2+ runs → Sold
    vanished_confirmed = vanished_mask & (final_df["Last Seen"] < yesterday)

    unconfirmed_count = vanished_once.sum()
    sold_count = vanished_confirmed.sum()

    if unconfirmed_count:
        print(f"Marking {unconfirmed_count} cars as Unconfirmed (missing 1 run).")
        final_df.loc[vanished_once, "Current Status"] = "Unconfirmed"

    if sold_count:
        print(f"Marking {sold_count} cars as Sold (missing 2+ runs).")
        final_df.loc[vanished_confirmed, "Current Status"] = "Sold"
        final_df.loc[vanished_confirmed, "Status Change Date"] = today

    return final_df


def init_new_dataset(df):
    """Initialise provenance columns for a brand-new dataset."""
    df = df.copy()
    df["First Seen"] = today
    df["Last Seen"] = today
    df["Initial Status"] = df["Status"]
    df["Current Status"] = df["Status"]
    df["Status Change Date"] = pd.NaT
    return df


# ─────────────────────────────────────────────
# DATE QUERY HELPERS
# ─────────────────────────────────────────────

def cars_added_on(df, date):
    """Return rows first seen on a specific date."""
    return df[df["First Seen"] == pd.Timestamp(date)]


def cars_added_between(df, start_date, end_date):
    """Return rows first seen within a date range (inclusive)."""
    mask = (df["First Seen"] >= pd.Timestamp(start_date)) & (
        df["First Seen"] <= pd.Timestamp(end_date)
    )
    return df[mask]


def count_added_per_day(df):
    """Return a summary of how many cars were added each day."""
    return (
        df.groupby("First Seen")
        .size()
        .reset_index(name="Cars Added")
        .sort_values("First Seen")
    )


# ─────────────────────────────────────────────
# MAIN
# ─────────────────────────────────────────────

def main():
    s3 = boto3.client("s3")

    # 1. Load existing data
    file_exists = download_from_s3(s3, S3_BUCKET, S3_KEY, LOCAL_PARQUET)

    # 2. Scrape today's listings
    new_df = scrape_all()

    if new_df.empty:
        print("No cars scraped. Aborting to avoid overwriting data.")
        return

    # 3. Merge or initialise
    if file_exists:
        old_df = pd.read_parquet(LOCAL_PARQUET)
        final_df = merge_with_history(old_df, new_df)
    else:
        final_df = init_new_dataset(new_df)

    # 4. Cast date columns
    for col in ["First Seen", "Last Seen", "Status Change Date"]:
        final_df[col] = pd.to_datetime(final_df[col])

    # 5. De-duplicate (keep last occurrence per Ref No)
    final_df = final_df.drop_duplicates(subset="Ref No", keep="last")

    # 6. Summary
    print(f"\n── Summary ──────────────────────────────")
    print(f"Total cars in dataset : {len(final_df)}")
    print(f"New today             : {(final_df['First Seen'] == pd.Timestamp(today)).sum()}")
    print(f"Unconfirmed           : {(final_df['Current Status'] == 'Unconfirmed').sum()}")
    print(f"Marked Sold today     : {(final_df['Status Change Date'] == pd.Timestamp(today)).sum()}")
    print(f"─────────────────────────────────────────\n")

    # 7. Save & upload
    final_df.to_parquet(LOCAL_PARQUET, index=False)
    print("Parquet saved locally.")
    upload_to_s3(s3, LOCAL_PARQUET, S3_BUCKET, S3_KEY)


if __name__ == "__main__":
    main()