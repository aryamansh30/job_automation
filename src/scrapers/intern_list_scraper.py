"""
Intern List Scraper - CSV-backed version with DB de-duplication

Instead of scraping intern-list.com, this version loads job definitions
from a user-provided CSV file and returns them in the standard job dict
format used by the rest of the pipeline.

The CSV path can be:
  - passed in via the scraper config as 'csv_path', or
  - passed in via the `url` argument (treated as a filesystem path).

Required (at least one URL column, case-insensitive):
  - url, job_url, apply_url, link, job_link, or apply

Optional columns (any one of each group, case-insensitive):
  - title: title, position, position title, job_title, role
  - company: company, employer, organization
  - location: location, city, office

De-duplication:
  - This scraper inspects the SQLite DB (job_applications.db by default)
    and collects all URL-like fields (url, job_url, apply_url, link,
    job_link, apply) from all tables.
  - Any CSV job whose URL already appears in the DB is logged as
    "already applied" and skipped from the returned list.
"""

import time
import random
from typing import List, Dict, Set
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.common.exceptions import TimeoutException, NoSuchElementException
from selenium.webdriver.common.action_chains import ActionChains
from loguru import logger
from bs4 import BeautifulSoup
import re
import csv
import os
import sqlite3


class InternListScraper:
    """CSV-backed 'scraper' for Intern List jobs with DB-aware de-duplication."""

    def __init__(self, config: Dict):
        self.config = config
        # Maximum number of jobs to return from the CSV
        self.max_jobs = 100

    def scrape_jobs(self, driver, url: str) -> List[Dict]:
        """
        Load job listings from a local CSV file instead of scraping intern-list.com.

        The CSV path can be either:
          - provided via the scraper config as 'csv_path', or
          - provided via the `url` argument (treated as a local filesystem path).

        The CSV must have at least one column that contains the job URL, e.g.
        'url', 'job_url', 'apply_url', 'link', 'job_link', or 'apply'.

        Jobs whose URLs already exist in the job applications database are
        logged and skipped.
        """
        # driver is kept for interface compatibility but not used here
        _ = driver

        csv_path = self.config.get("csv_path") or url
        logger.info(f"Loading Intern List jobs from CSV: {csv_path}")

        # Load set of URLs that have already been logged/applied in the DB
        applied_urls = self._load_applied_urls_from_db()
        logger.info(f"Found {len(applied_urls)} URL(s) already recorded in DB.")

        jobs = self._load_jobs_from_csv(csv_path, applied_urls=applied_urls)

        logger.info(f"Total NEW jobs loaded from CSV (not in DB): {len(jobs)}")
        return jobs[:self.max_jobs]

    # -------------------------------------------------------------------------
    # Core CSV loading with de-duplication
    # -------------------------------------------------------------------------

    def _load_jobs_from_csv(self, csv_path: str, applied_urls: Set[str]) -> List[Dict]:
        """Load job definitions from a CSV file into the standard job dict format."""
        jobs: List[Dict] = []

        if not csv_path:
            logger.error("No CSV path provided for InternListScraper.")
            return jobs

        if not os.path.exists(csv_path):
            logger.error(f"CSV file not found: {csv_path}")
            return jobs

        skipped_already_applied = 0
        total_rows = 0

        try:
            with open(csv_path, newline='', encoding='utf-8-sig') as f:
                reader = csv.DictReader(f)

                if not reader.fieldnames:
                    logger.error("CSV file has no header row / fieldnames.")
                    return jobs

                # Normalize field names to handle different header styles
                fieldnames = [fn.strip() for fn in reader.fieldnames]
                lower_to_actual = {fn.lower(): fn for fn in fieldnames}

                def pick_column(candidates):
                    for cand in candidates:
                        if cand in lower_to_actual:
                            return lower_to_actual[cand]
                    return None

                # Find URL column (required)
                url_col = pick_column(
                    ["url", "job_url", "apply_url", "link", "job_link", "apply"]
                )
                if not url_col:
                    logger.error(
                        "Could not find a URL column in CSV. "
                        "Expected one of: url, job_url, apply_url, link, job_link, apply."
                    )
                    return jobs

                # Optional columns
                title_col = pick_column(
                    ["title", "position", "position title", "job_title", "role"]
                )
                company_col = pick_column(
                    ["company", "employer", "organization"]
                )
                location_col = pick_column(
                    ["location", "city", "office"]
                )

                for row in reader:
                    total_rows += 1

                    raw_url = (row.get(url_col) or "").strip()
                    if not raw_url:
                        # Skip rows without a URL
                        continue

                    # De-duplication: skip if URL already in DB
                    if raw_url in applied_urls:
                        skipped_already_applied += 1
                        logger.info(f"Skipping already-applied job from CSV: {raw_url}")
                        continue

                    job: Dict = {}
                    job["url"] = raw_url

                    raw_title = (row.get(title_col) or "") if title_col else ""
                    raw_company = (row.get(company_col) or "") if company_col else ""
                    raw_location = (row.get(location_col) or "") if location_col else ""

                    if raw_title:
                        job["title"] = self._clean_text(raw_title)
                    else:
                        job["title"] = "Internship"

                    if raw_company:
                        job["company"] = self._clean_text(raw_company)
                    else:
                        job["company"] = "Company Not Specified"

                    if raw_location:
                        job["location"] = self._clean_text(raw_location)
                    else:
                        job["location"] = "Remote/Various"

                    # Simple description; main thing is to keep keys consistent
                    job["description"] = f"{job['title']} at {job['company']}"

                    jobs.append(job)

            logger.info(
                f"Loaded {len(jobs)} new job(s) from CSV out of {total_rows} rows; "
                f"skipped {skipped_already_applied} already-applied job(s)."
            )
        except Exception as e:
            logger.error(f"Error loading jobs from CSV '{csv_path}': {e}")

        return jobs

    # -------------------------------------------------------------------------
    # DB inspection to find already-applied URLs
    # -------------------------------------------------------------------------

    def _get_project_root(self) -> str:
        """
        Best-effort guess of project root: two levels up from this file.
        src/scrapers/intern_list_scraper.py -> src -> project root
        """
        here = os.path.abspath(os.path.dirname(__file__))
        project_root = os.path.abspath(os.path.join(here, "..", ".."))
        return project_root

    def _get_db_path(self) -> str:
        """
        Determine path to the job applications SQLite DB.

        Priority:
          1) config['db_path'] if provided
          2) 'job_applications.db' at project root (default)
        """
        if "db_path" in self.config and self.config["db_path"]:
            return self.config["db_path"]

        project_root = self._get_project_root()
        default_db = os.path.join(project_root, "job_applications.db")
        return default_db

    def _load_applied_urls_from_db(self) -> Set[str]:
        """
        Introspect the SQLite DB and collect all URL-like fields.

        We treat any value in columns named (case-insensitive):
        'url', 'job_url', 'apply_url', 'link', 'job_link', 'apply'
        as an "already applied" job URL.
        """
        applied_urls: Set[str] = set()
        db_path = self._get_db_path()

        if not os.path.exists(db_path):
            logger.warning(
                f"Job applications DB not found at {db_path}. "
                "Proceeding with no de-duplication from DB."
            )
            return applied_urls

        try:
            conn = sqlite3.connect(db_path)
            cursor = conn.cursor()

            # Get all table names
            cursor.execute("SELECT name FROM sqlite_master WHERE type='table'")
            tables = [row[0] for row in cursor.fetchall()]

            url_like_cols = {"url", "job_url", "apply_url", "link", "job_link", "apply"}

            for table in tables:
                try:
                    # Get column info for the table
                    cursor.execute(f"PRAGMA table_info('{table}')")
                    cols_info = cursor.fetchall()
                    col_names = [c[1] for c in cols_info]  # PRAGMA: (cid, name, type, ...)

                    # Find URL-like columns in this table
                    candidate_cols = [
                        col for col in col_names if col.lower() in url_like_cols
                    ]

                    for col in candidate_cols:
                        try:
                            logger.debug(f"Reading URLs from {table}.{col}")
                            cursor.execute(
                                f"SELECT DISTINCT {col} FROM '{table}' "
                                f"WHERE {col} IS NOT NULL"
                            )
                            for (val,) in cursor.fetchall():
                                if isinstance(val, str) and val.strip():
                                    applied_urls.add(val.strip())
                        except Exception as inner_e:
                            logger.debug(
                                f"Error reading column {col} from table {table}: {inner_e}"
                            )
                            continue

                except Exception as tbl_e:
                    logger.debug(f"Error inspecting table {table}: {tbl_e}")
                    continue

            conn.close()
            logger.info(
                f"Collected {len(applied_urls)} distinct URL(s) from DB at {db_path}."
            )
        except Exception as e:
            logger.error(f"Error loading applied URLs from DB '{db_path}': {e}")

        return applied_urls

    # -------------------------------------------------------------------------
    # Utilities
    # -------------------------------------------------------------------------

    def _clean_text(self, text: str) -> str:
        """Clean and normalize text."""
        if not text:
            return ""

        # Remove extra whitespace
        text = ' '.join(text.split())

        # Remove special characters at the beginning/end
        text = text.strip('.,;:!? ')

        return text
