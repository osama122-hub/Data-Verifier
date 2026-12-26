import re
import time
import random
import requests
import pandas as pd
from bs4 import BeautifulSoup
from urllib.parse import urlparse
from ddgs import DDGS

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/123.0.0.0 Safari/537.36",
    "Accept-Language": "en-US,en;q=0.9",
}

SOCIAL_PATTERNS = {
    "linkedin_company": re.compile(r"https?://(?:www\.)?linkedin\.com/company/[a-zA-Z0-9._-]+/?", re.I),
    "linkedin_personal": re.compile(r"https?://(?:www\.)?linkedin\.com/in/[a-zA-Z0-9._-]+/?", re.I),
    "facebook": re.compile(
        r"https?://(?:www\.|m\.|web\.)?facebook\.com/(?!sharer|share|plugins|tr|watch|groups|events|marketplace|login|help|policies)[a-zA-Z0-9._-]+/?",
        re.I,
    ),
    "instagram": re.compile(
        r"https?://(?:www\.)?instagram\.com/(?!p/|reel/|reels/|explore/|accounts/|stories/|tv/)[a-zA-Z0-9._]+/?",
        re.I,
    ),
}

PHONE_REGEX = re.compile(r"(?:\+?\d{1,3}[-.\s]?)?\(?\d{3}\)?[-.\s]?\d{3}[-.\s]?\d{4}")
EMAIL_REGEX = re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}")

JUNK_DOMAINS = (
    "yelp.com", "yellowpages.com", "bbb.org", "mapquest.com", "angi.com",
    "thumbtack.com", "manta.com", "dnb.com", "zoominfo.com", "opencorporates.com",
    "whitepages.com", "chamberofcommerce.com", "bizapedia.com", "nextdoor.com"
)


def auto_detect_columns(df: pd.DataFrame) -> dict:
    """Automatically maps any CSV's headers to standard enrichment fields."""
    cols = list(df.columns)
    mapping = {
        "business": None,
        "website": None,
        "phone": None,
        "email": None,
        "location": None,
        "industry": None,
        "facebook": None,
        "instagram": None,
        "linkedin": None,
        "owner": None,
    }

    for col in cols:
        c = col.lower().strip()
        if not mapping["business"] and any(k in c for k in ["business", "company", "name", "organization", "entity", "title", "firm", "clinic", "agency", "store"]):
            if not any(x in c for x in ["owner", "founder", "contact", "person", "first", "last"]):
                mapping["business"] = col
        elif not mapping["website"] and any(k in c for k in ["website", "web", "url", "domain", "site", "link"]):
            if not any(x in c for x in ["facebook", "insta", "linkedin", "social"]):
                mapping["website"] = col
        elif not mapping["phone"] and any(k in c for k in ["phone", "tel", "mobile", "cell", "contact_num", "number"]):
            mapping["phone"] = col
        elif not mapping["email"] and any(k in c for k in ["email", "e-mail", "mail"]):
            mapping["email"] = col
        elif not mapping["location"] and any(k in c for k in ["city", "location", "address", "state", "region", "area", "zip", "country"]):
            mapping["location"] = col
        elif not mapping["industry"] and any(k in c for k in ["industry", "sector", "category", "niche", "type", "specialty", "naics"]):
            mapping["industry"] = col
        elif not mapping["facebook"] and ("facebook" in c or c == "fb"):
            mapping["facebook"] = col
        elif not mapping["instagram"] and ("instagram" in c or "insta" in c or c == "ig"):
            mapping["instagram"] = col
        elif not mapping["linkedin"] and "linkedin" in c:
            mapping["linkedin"] = col
        elif not mapping["owner"] and any(k in c for k in ["owner", "founder", "ceo", "decision", "principal", "director"]):
            mapping["owner"] = col

    # Fallback: if no business column matched, use the very first text column
    if not mapping["business"] and cols:
        mapping["business"] = cols[0]

    return mapping


def clean_val(val) -> str:
    if val is None or pd.isna(val):
        return ""
    s = str(val).strip()
    return "" if s.lower() in ("nan", "none", "null", "n/a", "-", "no website") else s


def clean_url(url: str) -> str:
    url = clean_val(url)
    if not url:
        return ""
    if not url.startswith("http"):
        url = "https://" + url
    return url.split("?")[0].rstrip("/")


def is_valid_social(url: str, platform: str) -> bool:
    if not url:
        return False
    low = url.lower().rstrip("/")
    bad_endings = ("facebook.com", "instagram.com", "linkedin.com", "https://linkedin.com", "https://linkedin.com")
    if any(low.endswith(b) for b in bad_endings):
        return False
    return bool(SOCIAL_PATTERNS[platform].search(url))


def ddg_search(query: str, max_results: int = 5) -> list:
    for attempt in range(2):
        try:
            time.sleep(random.uniform(0.25, 0.6))
            with DDGS() as ddgs:
                return list(ddgs.text(query, max_results=max_results))
        except Exception:
            time.sleep(1.0 * (attempt + 1))
    return []


def verify_and_crawl_site(url: str) -> dict:
    """Pings website, verifies live status, and scrapes homepage + key subpages."""
    res = {
        "status": "No Website",
        "live_url": "",
        "socials": {},
        "phones": [],
        "emails": [],
    }
    if not url:
        return res

    try:
        resp = requests.get(url, headers=HEADERS, timeout=8, allow_redirects=True)
        if resp.status_code >= 400:
            res["status"] = "No Website (Broken Link)"
            return res

        res["status"] = "Verified Live"
        res["live_url"] = resp.url
        combined_html = resp.text
        soup = BeautifulSoup(combined_html, "html.parser")
        all_hrefs = [a.get("href", "") for a in soup.find_all("a", href=True)]

        parsed = urlparse(resp.url)
        base = f"{parsed.scheme}://{parsed.netloc}"

        # Crawl common contact/about/leadership paths
        for path in ["/contact", "/contact-us", "/about", "/about-us", "/team", "/our-team"]:
            try:
                sub = requests.get(base + path, headers=HEADERS, timeout=4, allow_redirects=True)
                if sub.status_code == 200 and len(sub.text) > 500:
                    combined_html += "\n" + sub.text
                    sub_soup = BeautifulSoup(sub.text, "html.parser")
                    all_hrefs.extend([a.get("href", "") for a in sub_soup.find_all("a", href=True)])
            except Exception:
                continue

        search_blob = " ".join(all_hrefs) + " " + combined_html
        for key, pattern in SOCIAL_PATTERNS.items():
            for match in pattern.findall(search_blob):
                cleaned = clean_url(match)
                if is_valid_social(cleaned, key):
                    res["socials"][key] = cleaned
                    break

        visible_text = BeautifulSoup(combined_html, "html.parser").get_text(" ", strip=True)
        phones = list(dict.fromkeys(PHONE_REGEX.findall(visible_text)))
        emails = [
            e for e in dict.fromkeys(EMAIL_REGEX.findall(visible_text))
            if not any(x in e.lower() for x in ["example.com", "sentry.io", "wixpress.com", ".png", ".jpg"])
        ]
        res["phones"] = phones[:2]
        res["emails"] = emails[:2]

    except Exception:
        res["status"] = "No Website (Unreachable)"

    return res


def discover_missing_website(biz_name: str, location: str, industry: str) -> str:
    """Attempts to find an official website if missing or dead in the CSV."""
    query = f'"{biz_name}" {location} {industry}'.strip()
    results = ddg_search(query, max_results=5)
    for r in results:
        href = r.get("href", "")
        low = href.lower()
        if any(d in low for d in JUNK_DOMAINS) or any(s in low for s in ["facebook.com", "instagram.com", "linkedin.com"]):
            continue
        parsed = urlparse(href)
        if parsed.netloc:
            return f"{parsed.scheme}://{parsed.netloc}"
    return ""


def enrich_single_row(row_data: dict) -> dict:
    """Runs full verification, deep social hunt, and owner research on a single business."""
    biz = clean_val(row_data.get("business"))
    loc = clean_val(row_data.get("location"))
    ind = clean_val(row_data.get("industry"))
    raw_web = clean_url(row_data.get("website"))
    phone = clean_val(row_data.get("phone"))
    email = clean_val(row_data.get("email"))
    owner_name = clean_val(row_data.get("owner"))

    socials = {
        "facebook": clean_url(row_data.get("facebook")),
        "instagram": clean_url(row_data.get("instagram")),
        "linkedin_company": clean_url(row_data.get("linkedin")),
        "linkedin_personal": "",
    }

    verified_sources = []

    if not biz:
        return {
            "Website_Status": "Skipped (Missing Business Name)",
            "Verified_Website": "No Website",
            "Verified_Phone": phone,
            "Verified_Email": email,
            "Company_Facebook": socials["facebook"],
            "Company_Instagram": socials["instagram"],
            "Company_LinkedIn": socials["linkedin_company"],
            "Owner_Name": owner_name,
            "Owner_Role": "",
            "Owner_LinkedIn": "",
            "Owner_Instagram": "",
            "Owner_Facebook": "",
            "Owner_Direct_Contact": "",
            "Social_Coverage": "0/3",
            "Verified_Sources": "",
        }

    # --- STEP 1: WEBSITE VERIFICATION & DEEP CRAWL ---
    web_audit = verify_and_crawl_site(raw_web)

    # If website was missing or broken, run a discovery search to verify if they truly have no site
    if web_audit["status"] != "Verified Live":
        discovered_url = discover_missing_website(biz, loc, ind)
        if discovered_url:
            web_audit = verify_and_crawl_site(discovered_url)

    if web_audit["status"] == "Verified Live":
        final_website = web_audit["live_url"]
        website_status = "Verified Live Website"
        verified_sources.append(f"Website: {final_website}")

        for k, v in web_audit["socials"].items():
            if not socials.get(k) and v:
                socials[k] = v
                verified_sources.append(f"{k} (from site)")

