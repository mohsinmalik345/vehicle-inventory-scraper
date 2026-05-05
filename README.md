# Beforward Car Inventory Scraper

## Overview

This repository contains a **web‑scraper** that extracts the latest car listings from the [Beforward Japan stock list](https://www.beforward.jp/stocklist/). The scraper collects detailed specifications for each vehicle, merges the new data with historical records, and stores the consolidated dataset in an Amazon S3 bucket as a Parquet file.

The **main entry point** is `beforward-scraping.py`. It:
1. Downloads the existing dataset from S3 (if present).
2. Scrapes all pages of the current inventory.
3. Merges today’s results with historical data, handling new, existing, and vanished cars.
4. Writes the updated dataset back to S3.

## Features

- **Robust pagination** – automatically determines the number of pages to scrape.
- **Retry & rotating User‑Agent** logic for reliable HTTP requests.
- **S3 integration** – seamless download/upload of a Parquet dataset.
- **Historical merge strategy** – tracks `First Seen`, `Last Seen`, status changes, and marks cars as *Unconfirmed* or *Sold* when they disappear.
- **Convenient date helpers** for analytics (e.g., cars added per day).

## Prerequisites

- Python 3.11+ (the project was developed with 3.11).
- AWS credentials with permission to `GetObject` and `PutObject` on the target bucket.
- Internet access for scraping the Beforward site.

## Installation

```bash
# Clone the repository (if you haven't already)
git clone <repo-url>
cd "C:/Users/mohsinuddin1019/OneDrive - HUL HUB PRIVATE LTD/Documents/Anti-Gravity repo/webscraping"

# (Optional) Create a virtual environment
python -m venv venv
source venv/Scripts/activate   # Windows PowerShell

# Install dependencies
pip install -r requirements.txt
```

> **Note** – If a `requirements.txt` file is missing, the core dependencies are:
>
> ```text
> requests
> beautifulsoup4
> pandas
> boto3
> botocore
> ```
>
> Install them manually with `pip install <package>`.

## Configuration

The script uses a few constants defined at the top of `beforward-scraping.py`:

```python
S3_BUCKET = "scraping-car-inventory"
S3_KEY = "inventory/cars_inventory.parquet"
LOCAL_PARQUET = "cars_inventory.parquet"
```

- **S3_BUCKET** – Name of the S3 bucket where the dataset is stored.
- **S3_KEY** – Path (key) inside the bucket for the Parquet file.
- **LOCAL_PARQUET** – Temporary local filename used for download/upload.

Update these values if you use a different bucket or key.

### AWS Credentials

The script relies on the default Boto3 credential resolution chain. Typical ways to provide credentials:
- Environment variables `AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY`.
- `~/.aws/credentials` file.
- IAM role (if running on an EC2 instance).

## Usage

Run the scraper directly:

```bash
python beforward-scraping.py
```

The script will:
1. **Download** the existing Parquet file from S3 (if it exists).
2. **Scrape** all available pages (the script automatically calculates the total page count).
3. **Merge** the fresh data with the historical dataset.
4. **Print** a concise summary (total cars, new cars today, unconfirmed, sold today).
5. **Upload** the updated Parquet back to S3.

### Scheduling (Optional)

To run the scraper daily, you can use Windows Task Scheduler or a CRON‑like service:
1. Create a batch file `run_scraper.bat`:
```bat
@echo off
cd "C:/Users/mohsinuddin1019/OneDrive - HUL HUB PRIVATE LTD/Documents/Anti-Gravity repo/webscraping"
python beforward-scraping.py
``` 
2. Schedule the batch file to execute at your preferred time.

## Output

- **`cars_inventory.parquet`** – A column‑ariented Parquet file containing all scraped records plus provenance columns:
  - `First Seen`
  - `Last Seen`
  - `Initial Status`
  - `Current Status`
  - `Status Change Date`
- The dataset can be loaded with `pandas.read_parquet` for downstream analysis.

## License

This project is provided **as‑is**. Feel free to modify and adapt it for your own use.

---

*Generated on $(date)*
