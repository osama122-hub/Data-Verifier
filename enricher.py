import re
import time
import random
import requests
import pandas as pd
import dns.resolver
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

GENERIC_EMAIL_PREFIXES = ("info@", "contact@", "support@", "admin@", "hello@", "sales@", "office@", "team@", "service@")
MX_CACHE = {}


def auto_detect_columns(df: pd.DataFrame) -> dict:
    """Automatically maps any CSV's headers across A-Z industries."""
    cols = list(df.columns)
    mapping = {
        "business": None, "website": None, "phone": None, "email": None,
        "location": None, "industry": None, "facebook": None,
        "instagram": None, "linkedin": None, "owner": None,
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

    if not mapping["business"] and cols:
        mapping["business"] = cols.__getitem__(0)

    return mapping


def clean_val(val) -> str:
    if val is None or pd.isna(val):
        return ""
    s = str(val).strip()
    return "" if s.lower() in ("nan", "none", "null", "n/a", "-", "no website", "no website found") else s


def clean_url(url: str) -> str:
    url = clean_val(url)
    if not url:
        return ""
    if not url.startswith("http"):
        url = "https://" + url
    return url.split("?").__getitem__(0).rstrip("/")


def normalize_phone_digits(phone: str) -> str:
    digits = re.sub(r"\D", "", clean_val(phone))
    return digits[-10:] if len(digits) >= 10 else digits


def get_root_domain(url: str) -> str:
    u = clean_url(url)
    if not u:
        return ""
    netloc = urlparse(u).netloc.lower()
    return netloc[4:] if netloc.startswith("www.") else netloc


def deduplicate_dataframe(df: pd.DataFrame, biz_col: str, web_col: str, phone_col: str) -> tuple:
    """Removes duplicate businesses by root domain, normalized phone, and cleaned business name."""
    before = len(df)
    work = df.copy()

    work["_dedup_biz"] = work[biz_col].fillna("").astype(str).str.lower().str.replace(r"[^a-z0-9]", "", regex=True)
    work["_dedup_dom"] = work[web_col].apply(get_root_domain) if web_col != "(None)" else ""
    work["_dedup_ph"] = work[phone_col].apply(normalize_phone_digits) if phone_col != "(None)" else ""

    has_dom = work[work["_dedup_dom"] != ""].drop_duplicates(subset=["_dedup_dom"], keep="first")
    no_dom = work[work["_dedup_dom"] == ""]
    work = pd.concat([has_dom, no_dom]).sort_index()

    has_ph = work[work["_dedup_ph"] != ""].drop_duplicates(subset=["_dedup_ph"], keep="first")
    no_ph = work[work["_dedup_ph"] == ""]
    work = pd.concat([has_ph, no_ph]).sort_index()

    work = work.drop_duplicates(subset=["_dedup_biz"], keep="first")
    work = work.drop(columns=["_dedup_biz", "_dedup_dom", "_dedup_ph"])

    removed = before - len(work)
    return work, removed


def verify_email_mx(email: str) -> str:
    """Checks DNS MX records to verify if an email's domain can receive mail."""
    email = clean_val(email).lower()
    if not email or "@" not in email:
        return "No Email"

    domain = email.split("@")[-1]
    if domain not in MX_CACHE:
        try:
            records = dns.resolver.resolve(domain, "MX", lifetime=4)
            MX_CACHE[domain] = len(records) > 0
        except Exception:
            MX_CACHE[domain] = False

    if not MX_CACHE[domain]:
        return "Invalid / Dead Mail Domain"

    if any(email.startswith(p) for p in GENERIC_EMAIL_PREFIXES):
        return "Valid MX (Generic Role)"
    return "Valid MX (Direct / Named)"


def score_match_confidence(biz_name: str, location: str, phone: str, domain: str, title: str, snippet: str) -> tuple:
    """Scores how reliably a search result belongs to the target business and checks activity."""
    blob = f"{title} {snippet}".lower()
    score = 0

    biz_tokens = [w for w in re.sub(r"[^a-z0-9\s]", "", biz_name.lower()).split() if len(w) > 2]
    if biz_tokens and all(t in blob for t in biz_tokens[:2]):
        score += 2
    elif biz_tokens and any(t in blob for t in biz_tokens):
        score += 1

    if location:
        loc_tokens = [w for w in re.sub(r"[^a-z0-9\s]", "", location.lower()).split() if len(w) > 2]
        if any(t in blob for t in loc_tokens):
            score += 2

    ph_digits = normalize_phone_digits(phone)
    if ph_digits and ph_digits[-7:] in re.sub(r"\D", "", blob):
        score += 3

    if domain and domain in blob:
        score += 3

    active_cues = ("followers", "posts", "photos", "reviews", "2024", "2025", "2026", "hours", "open", "likes")
    activity = "Active Social" if any(c in blob for c in active_cues) else "Unverified Activity"

    if score >= 4:
        return "High", activity
    elif score >= 2:
        return "Medium", activity
    return "Low", activity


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
            time.sleep(random.uniform(0.25, 0.55))
            with DDGS() as ddgs:
                return list(ddgs.text(query, max_results=max_results))
        except Exception:
            time.sleep(1.0 * (attempt + 1))
    return list()


def verify_and_crawl_site(url: str) -> dict:
    """Pings website, verifies live status, and scrapes homepage + key subpages."""
    res = {
        "status": "No Website",
        "live_url": "",
        "socials": dict(),
        "phones": list(),
        "emails": list(),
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
    """Runs full verification, confidence scoring, MX check, social hunt, owner research & tiering."""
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

    verified_sources = list()
    confidence_levels = list()
    activity_statuses = list()

    if not biz:
        return {
            "Lead_Priority": "Unverified",
            "Match_Confidence": "Low",
            "Website_Status": "Skipped (Missing Name)",
            "Verified_Website": "No Website",
            "Verified_Phone": phone,
            "Verified_Email": email,
            "Email_MX_Status": verify_email_mx(email),
            "Company_Facebook": socials["facebook"],
            "Company_Instagram": socials["instagram"],
            "Company_LinkedIn": socials["linkedin_company"],
            "Social_Activity": "Unknown",
            "Owner_Name": owner_name,
            "Owner_Role": "",
            "Owner_LinkedIn": "",
            "Owner_Instagram": "",
            "Owner_Facebook": "",
            "Owner_Direct_Contact": "",
            "Verified_Sources": "",
        }

    # --- STEP 1: WEBSITE VERIFICATION & DEEP CRAWL ---
    web_audit = verify_and_crawl_site(raw_web)

    if web_audit["status"] != "Verified Live":
        discovered_url = discover_missing_website(biz, loc, ind)
        if discovered_url:
            web_audit = verify_and_crawl_site(discovered_url)

    root_dom = ""
    if web_audit["status"] == "Verified Live":
        final_website = web_audit["live_url"]
        root_dom = get_root_domain(final_website)
        website_status = "Verified Live Website"
        verified_sources.append(f"Website: {final_website}")
        confidence_levels.append("High")

        for k, v in web_audit["socials"].items():
            if not socials.get(k) and v:
                socials[k] = v
                verified_sources.append(f"{k} (from site)")
                activity_statuses.append("Linked on Official Site")

        if not phone and web_audit["phones"]:
            phone = web_audit["phones"].__getitem__(0)
            verified_sources.append(f"Phone: {final_website}")
        if not email and web_audit["emails"]:
            email = web_audit["emails"].__getitem__(0)
            verified_sources.append(f"Email: {final_website}")
    else:
        final_website = "No Website"
        website_status = "No Website Found"

    # --- STEP 2: DEEP SOCIAL HUNT WITH CONFIDENCE SCORING ---
    context_str = f'"{biz}" {loc}'.strip()
    social_queries = [
        ("facebook", f"{context_str} site:facebook.com"),
        ("instagram", f"{context_str} site:instagram.com"),
        ("linkedin_company", f"{context_str} site:https://linkedin.com"),
    ]

    for platform, query in social_queries:
        if not is_valid_social(socials.get(platform, ""), platform):
            results = ddg_search(query, max_results=4)
            for r in results:
                href = clean_url(r.get("href", ""))
                title = r.get("title", "")
                body = r.get("body", "")
                if is_valid_social(href, platform):
                    conf, act = score_match_confidence(biz, loc, phone, root_dom, title, body)
                    if conf == "Low" and loc:
                        continue
                    socials[platform] = href
                    confidence_levels.append(conf)
                    activity_statuses.append(act)
                    verified_sources.append(f"{platform} [{conf}]: {href}")

                    if not phone:
                        pm = PHONE_REGEX.search(body)
                        if pm:
                            phone = pm.group(0)
                            verified_sources.append(f"Phone via {href}")
                    if not email:
                        em = EMAIL_REGEX.search(body)
                        if em:
                            email = em.group(0)
                            verified_sources.append(f"Email via {href}")
                    break

    # Fallback broad query if still zero socials found
    found_company_socials = sum(
        1 for k in ["facebook", "instagram", "linkedin_company"] if is_valid_social(socials.get(k, ""), k)
    )
    if found_company_socials == 0:
        broad_results = ddg_search(f'"{biz}" {loc} (facebook OR instagram OR linkedin)', max_results=5)
        for r in broad_results:
            href = clean_url(r.get("href", ""))
            conf, act = score_match_confidence(biz, loc, phone, root_dom, r.get("title", ""), r.get("body", ""))
            for k in ["facebook", "instagram", "linkedin_company"]:
                if not socials.get(k) and is_valid_social(href, k):
                    socials[k] = href
                    confidence_levels.append(conf)
                    activity_statuses.append(act)
                    verified_sources.append(f"{k} [{conf}]: {href}")

    # --- STEP 3: BUSINESS OWNER / DECISION-MAKER DEEP RESEARCH ---
    owner_role = ""
    owner_linkedin = socials.get("linkedin_personal", "")
    owner_insta = ""
    owner_fb = ""
    owner_direct_contact = ""

    owner_query = f'"{biz}" {loc} (Owner OR Founder OR CEO OR President OR Principal) site:https://linkedin.com'
    owner_hits = ddg_search(owner_query, max_results=4)
    for r in owner_hits:
        href = clean_url(r.get("href", ""))
        title = r.get("title", "")
        body = r.get("body", "")
        if is_valid_social(href, "linkedin_personal"):
            conf, _ = score_match_confidence(biz, loc, phone, root_dom, title, body)
            if conf == "Low" and loc:
                continue
            owner_linkedin = href
            parts = [p.strip() for p in title.split("-")]
            if not owner_name and parts:
                owner_name = parts.__getitem__(0).split("|").__getitem__(0).strip()
            if len(parts) > 1:
                owner_role = parts.__getitem__(1).split("|").__getitem__(0).strip()
            confidence_levels.append(conf)
            verified_sources.append(f"Owner LinkedIn [{conf}]: {owner_linkedin}")
            break

    if owner_name:
        for p_key, dom, pat_key in [
            ("ig", "instagram.com", "instagram"),
            ("fb", "facebook.com", "facebook"),
        ]:
            p_hits = ddg_search(f'"{owner_name}" "{biz}" site:{dom}', max_results=2)
            for r in p_hits:
                href = clean_url(r.get("href", ""))
                if is_valid_social(href, pat_key):
                    if p_key == "ig":
                        owner_insta = href
                        verified_sources.append(f"Owner IG: {owner_insta}")
                    else:
                        owner_fb = href
                        verified_sources.append(f"Owner FB: {owner_fb}")
                    break

        contact_hits = ddg_search(f'"{owner_name}" "{biz}" (phone OR email OR contact OR "@")', max_results=3)
        for r in contact_hits:
            snippet = r.get("body", "")
            src_url = r.get("href", "")
            pm = PHONE_REGEX.search(snippet)
            em = EMAIL_REGEX.search(snippet)
            if pm and pm.group(0) != phone:
                owner_direct_contact = pm.group(0)
                verified_sources.append(f"Owner Phone: {src_url}")
                break
            if em and em.group(0) != email:
                owner_direct_contact = em.group(0)
                verified_sources.append(f"Owner Email: {src_url}")
                break

    # --- STEP 4: PHONE FALLBACK & MX EMAIL VERIFICATION ---
    if not phone:
        dir_hits = ddg_search(f'"{biz}" {loc} phone number', max_results=3)
        for r in dir_hits:
            pm = PHONE_REGEX.search(r.get("body", ""))
            if pm:
                phone = pm.group(0)
                verified_sources.append(f"Phone Source: {r.get('href', '')}")
                break

    mx_status = verify_email_mx(email)

    # --- STEP 5: OVERALL CONFIDENCE, ACTIVITY & OUTREACH TIER TAGGING ---
    if "High" in confidence_levels:
        overall_conf = "High"
    elif "Medium" in confidence_levels:
        overall_conf = "Medium"
    else:
        overall_conf = "Low"

    overall_activity = (
        "Active Social"
        if any("Active" in a or "Official" in a for a in activity_statuses)
        else "Unverified / Check Manually"
    )

    has_social = any([socials["facebook"], socials["instagram"], socials["linkedin_company"], owner_linkedin])
    has_owner = bool(owner_name or owner_linkedin)

    if website_status == "No Website Found" and has_social and (phone or owner_direct_contact):
        lead_tier = "🔥 Tier 1: Hot Pitch (No Website + Socials)"
    elif has_owner and (owner_direct_contact or phone or "Valid MX" in mx_status):
        lead_tier = "⭐ Tier 2: Decision-Maker Verified"
    elif has_social and (phone or "Valid MX" in mx_status):
        lead_tier = "📋 Tier 3: Company Verified"
    else:
        lead_tier = "⚠️ Tier 4: Needs Manual Review"

    return {
        "Lead_Priority": lead_tier,
        "Match_Confidence": overall_conf,
        "Website_Status": website_status,
        "Verified_Website": final_website,
        "Verified_Phone": phone,
        "Verified_Email": email,
        "Email_MX_Status": mx_status,
        "Company_Facebook": socials["facebook"],
        "Company_Instagram": socials["instagram"],
        "Company_LinkedIn": socials["linkedin_company"],
        "Social_Activity": overall_activity,
        "Owner_Name": owner_name,
        "Owner_Role": owner_role,
        "Owner_LinkedIn": owner_linkedin,
        "Owner_Instagram": owner_insta,
        "Owner_Facebook": owner_fb,
        "Owner_Direct_Contact": owner_direct_contact,
        "Verified_Sources": " | ".join(dict.fromkeys(verified_sources)) if verified_sources else "Original CSV Only",
    }
