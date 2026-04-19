import requests
import re
import time
import threading
from bs4 import BeautifulSoup
from concurrent.futures import ThreadPoolExecutor, as_completed
import pandas as pd

# =========================
# CONFIG
# =========================
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/123.0.0.0 Safari/537.36",
    "Referer": "https://findabroker.mfaa.com.au/find-accredited-broker/",
    "X-Requested-With": "XMLHttpRequest",
}

AJAX_URL = "https://findabroker.mfaa.com.au/wp-admin/admin-ajax.php"
BASE_URL = "https://findabroker.mfaa.com.au"

OUTPUT_CSV = "brokers_final_clean.csv"
MAX_WORKERS = 10
SLUG_PAGE_DELAY = 0.5
SOURCE_TAG = "mfaa_directory"

# Thread-local session storage
thread_local = threading.local()


def get_session():
    if not hasattr(thread_local, "session"):
        thread_local.session = requests.Session()
    return thread_local.session


# =========================
# NORMALIZATION / VALIDATION
# =========================
def normalize_text(value):
    if not value:
        return ""
    value = value.strip().lower()
    value = re.sub(r"\s+", " ", value)
    return value


def normalize_phone(phone):
    if not phone:
        return ""

    phone = re.sub(r"\D", "", str(phone).strip())

    if len(phone) == 11 and phone.startswith("614"):
        phone = "0" + phone[2:]
    elif len(phone) == 12 and phone.startswith("61"):
        phone = "0" + phone[2:]

    return phone


def is_valid_au_mobile(phone):
    return bool(re.fullmatch(r"^04\d{8}$", phone))


def normalize_email(email):
    if not email:
        return ""
    return email.strip().lower()


def is_valid_email(email):
    pattern = r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$"
    return bool(re.fullmatch(pattern, email))


def completeness_score(row):
    score = 0
    if row["name"]:
        score += 1
    if row["company"]:
        score += 1
    if row["phone_valid"]:
        score += 1
    if row["email_valid"]:
        score += 1
    return score


# =========================
# STEP 1: GET ALL SLUGS
# =========================
def get_all_slugs():
    session = requests.Session()
    slugs = set()
    page = 1

    while True:
        payload = {
            "action": "heartburst_mfaa_fab_load_brokers",
            "location": "",
            "lat": "",
            "lng": "",
            "page": page,
        }

        try:
            resp = session.post(AJAX_URL, headers=HEADERS, data=payload, timeout=30)
            resp.raise_for_status()
        except Exception as e:
            print(f"Error on page {page}: {e}")
            break

        html = resp.text.strip()
        if not html or html == "0":
            break

        found = re.findall(r'href="/broker/([^"]+)"', html)
        if not found:
            break

        new = set(found) - slugs
        slugs.update(found)

        print(f"Page {page}: +{len(new)} new slugs (total: {len(slugs):,})")

        if not new:
            break

        page += 1
        time.sleep(SLUG_PAGE_DELAY)

    return list(slugs)


# =========================
# STEP 2: SCRAPE EACH PROFILE
# =========================
def scrape_profile(slug):
    url = f"{BASE_URL}/broker/{slug}"
    session = get_session()

    try:
        resp = session.get(url, headers=HEADERS, timeout=20)
        if resp.status_code != 200:
            return None

        soup = BeautifulSoup(resp.text, "html.parser")

        # Name
        name_el = soup.select_one("h1")
        name = name_el.get_text(strip=True) if name_el else ""

        # Company
        company = ""
        for sel in [".broker-company", "[class*='company']", "[class*='business']"]:
            el = soup.select_one(sel)
            if el and el.get_text(strip=True):
                company = el.get_text(strip=True)
                break

        # Location
        location = ""
        loc_el = soup.select_one(".broker-location, [class*='location'], [class*='suburb']")
        if loc_el:
            location = loc_el.get_text(strip=True)

        # Phone
        phone = ""
        phone_el = soup.select_one("[data-phone]")
        if phone_el:
            phone = phone_el.get("data-phone", "").strip()

        # Email
        email = ""
        email_el = soup.select_one("[data-email]")
        if email_el:
            email = email_el.get("data-email", "").strip()

        # Normalize + validate
        name_clean = normalize_text(name)
        company_clean = normalize_text(company)

        phone_clean = normalize_phone(phone)
        phone_valid = is_valid_au_mobile(phone_clean)
        if not phone_valid:
            phone_clean = ""

        email_clean = normalize_email(email)
        email_valid = is_valid_email(email_clean)
        if not email_valid:
            email_clean = ""

        record = {
            "name": name.strip(),
            "company": company.strip(),
            "location": location.strip(),
            "phone": phone_clean,
            "email": email_clean,
            "profile_url": url,
            "source": SOURCE_TAG,
            "name_key": name_clean,
            "company_key": company_clean,
            "dedupe_key": f"{name_clean}|{company_clean}",
            "phone_valid": phone_valid,
            "email_valid": email_valid,
            "phone_missing": int(phone_clean == ""),
            "email_missing": int(email_clean == ""),
        }

        record["completeness_score"] = completeness_score(record)
        return record

    except Exception:
        return None


# =========================
# MAIN
# =========================
if __name__ == "__main__":
    print("=== STEP 1: Collecting broker slugs ===")
    slug_list = get_all_slugs()
    print(f"\nTotal slugs found: {len(slug_list):,}")

    print(f"\n=== STEP 2: Scraping profiles ({MAX_WORKERS} workers) ===")
    start = time.time()
    records = []

    completed = 0
    success = 0

    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
        futures = {executor.submit(scrape_profile, slug): slug for slug in slug_list}

        for future in as_completed(futures):
            completed += 1
            broker = future.result()

            if broker:
                records.append(broker)
                success += 1

            if completed % 200 == 0 or completed == len(slug_list):
                elapsed = time.time() - start
                rate = completed / elapsed if elapsed > 0 else 0
                remaining = (len(slug_list) - completed) / rate if rate > 0 else 0

                print(
                    f"[{completed:,}/{len(slug_list):,}] "
                    f"{success:,} OK | "
                    f"{rate:.2f}/s | "
                    f"~{remaining/60:.1f} min remaining"
                )

    elapsed = time.time() - start
    print(f"\nRaw scraped records: {len(records):,}")
    print(f"Scraping done in {elapsed/60:.1f} minutes")

    print("\n=== STEP 3: Deduplicate on Name + Company ===")
    df = pd.DataFrame(records)

    before_dedup = len(df)

    # Only remove rows where BOTH name and company are blank
    df = df[(df["name_key"] != "") | (df["company_key"] != "")].copy()

    # Deduplicate on normalized Name + Company
    df = df.drop_duplicates(subset=["dedupe_key"], keep="first").copy()

    after_dedup = len(df)
    removed = before_dedup - after_dedup

    print(f"Before dedupe: {before_dedup:,}")
    print(f"After dedupe:  {after_dedup:,}")
    print(f"Removed:       {removed:,}")

    print("\n=== STEP 4: Save final clean CSV ===")
    final_columns = [
        "name",
        "company",
        "location",
        "phone",
        "email",
        "profile_url",
        "source",
        "phone_valid",
        "email_valid",
        "phone_missing",
        "email_missing",
        "completeness_score",
    ]

    df[final_columns].to_csv(OUTPUT_CSV, index=False, encoding="utf-8")

    print(f"\n✅ Done")
    print(f"Final clean file saved as: {OUTPUT_CSV}")

    print("\n=== DATA QUALITY SUMMARY ===")
    print(f"Total final records:      {len(df):,}")
    print(f"Valid phones:             {int(df['phone_valid'].sum()):,}")
    print(f"Valid emails:             {int(df['email_valid'].sum()):,}")
    print(f"Missing/invalid phones:   {int(df['phone_missing'].sum()):,}")
    print(f"Missing/invalid emails:   {int(df['email_missing'].sum()):,}")