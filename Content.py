import csv
import re
import time
import signal
import sys
import os
import argparse
import urllib.parse
from playwright.sync_api import sync_playwright

FILTER_LABELS = [
    "Distance",
    "Job Type",
    "Minimum Salary",
    "Date added",
]

jobs = []


def get_unique_output_path(base_path):
    if not os.path.exists(base_path):
        return base_path

    name, ext = os.path.splitext(base_path)
    counter = 2

    while True:
        new_path = f"{name}_{counter}{ext}"
        if not os.path.exists(new_path):
            return new_path
        counter += 1


def get_app_dir():
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


# ---------- CLI ----------
parser = argparse.ArgumentParser()
parser.add_argument("--job", help="Job title to search")
parser.add_argument("--pages", type=int, default=5)
parser.add_argument("--location", help="Job location (optional)")
args = parser.parse_args()

INTERACTIVE_MODE = not bool(args.job)

if not args.job:
    print("🔍 SimplyHired Job Crawler\n")

    args.job = input("Enter job title (required): ").strip()
    while not args.job:
        args.job = input("Job title cannot be empty. Enter job title: ").strip()

    pages = input("Number of pages to crawl (default 5): ").strip()
    args.pages = int(pages) if pages.isdigit() else 5

    loc = input("Enter location (optional, press Enter to skip): ").strip()
    args.location = loc if loc else None


JOB_TITLE = args.job
MAX_PAGES = args.pages
LOCATION = args.location


# ---------- URL ----------
HOME_DOMAIN = "https://www.simplyhired.ca"
ENCODED_TITLE = urllib.parse.quote(JOB_TITLE)
if LOCATION:
    ENCODED_LOCATION = urllib.parse.quote(LOCATION)
    BASE_URL = f"{HOME_DOMAIN}/search?q={ENCODED_TITLE}&l={ENCODED_LOCATION}"
else:
    BASE_URL = f"{HOME_DOMAIN}/search?q={ENCODED_TITLE}"


# ---------- Output ----------
safe_title = JOB_TITLE.lower().replace(" ", "_")
APP_DIR = get_app_dir()
BASE_CSV = os.path.join(APP_DIR, f"{safe_title}_jobs.csv")
OUTPUT_FILE = get_unique_output_path(BASE_CSV)


def handle_exit(signum=None, frame=None, message=None):
    if message:
        print(message)
    else:
        print("\n[!] stop crawling, exporting CSV...")

    if jobs:
        export_csv(jobs)
    else:
        print("[INFO] No jobs to export.")

    if getattr(sys, "frozen", False) or INTERACTIVE_MODE:
        try:
            input("\nPress Enter to close...")
        except Exception:
            pass

    sys.exit(0)


signal.signal(signal.SIGINT, handle_exit)


def wait(ms):
    time.sleep(ms / 1000)


def clean_text(text):
    if not text:
        return ""
    return re.sub(r"\s+", " ", text).strip()


def check_404_page(page):
    try:
        error_h1 = page.locator("[data-testid='404PageH1']")
        if error_h1.is_visible(timeout=3000):
            print("\n❌ SimplyHired returned a 404 error.")
            print("⚠️ The website has an internal issue or the search parameters are invalid.")
            print("👉 Please try again later or adjust job title / location / filters.\n")
            return True
    except Exception:
        pass
    return False


def check_no_results(page, job_title, location=None):
    try:
        headings = page.get_by_role("heading", level=2)
        count = headings.count()
        if count == 0:
            return False

        for i in range(count):
            text = headings.nth(i).inner_text().strip().lower()
            if "could not find any" in text:
                print("\n⚠️ No jobs found.")
                if location:
                    print(f"👉 We could not find any {job_title} jobs in {location}.")
                else:
                    print(f"👉 We could not find any {job_title} jobs.")
                print("💡 Please adjust your job title, location, or filters.\n")
                return True

    except Exception as e:
        print(f"[WARN] Error checking for no results: {e}")

    return False


def normalize_filters_for_csv(selected_filters):
    return {
        "distance": selected_filters.get("Distance", ""),
        "job_type": selected_filters.get("Job Type", ""),
        "minimum_salary": selected_filters.get("Minimum Salary", ""),
        "date_added": selected_filters.get("Date added", ""),
    }


def ask_filter_choice_dynamic(filter_name, options):
    if not options:
        print(f"\n⚠️ No available options for {filter_name}, skipping")
        return None

    print(f"\n🔹 {filter_name}")
    use = input("Do you want to apply this filter? (y/n): ").strip().lower()

    if use != "y":
        return None

    print("\nAvailable options:")
    for i, opt in enumerate(options, 1):
        print(f"{i}. {opt}")

    while True:
        choice = input("Enter the number of your choice: ").strip()
        if choice.isdigit() and 1 <= int(choice) <= len(options):
            return options[int(choice) - 1]
        else:
            print("Invalid choice. Please try again.")


def get_dropdown_options(page, label_text):
    try:
        label = page.locator(f"text={label_text}").first
        label.wait_for(state="visible", timeout=10000)
        label.scroll_into_view_if_needed()

        dropdown_button = label.locator(
            "xpath=following::button[@data-testid='dropdown']"
        ).first
        dropdown_button.click()

        dropdown_menu = page.locator(
            "[data-testid='dropdown-list']:visible"
        ).first
        dropdown_menu.wait_for(state="visible", timeout=5000)

        options = dropdown_menu.locator("[data-testid='dropdown-option']")
        texts = []

        for i in range(options.count()):
            text = options.nth(i).inner_text().strip()
            if text:
                texts.append(text)

        page.keyboard.press("Escape")
        time.sleep(0.3)

        return texts

    except Exception as e:
        print(f"[WARN] Could not read options for '{label_text}': {e}")
        try:
            page.keyboard.press("Escape")
        except Exception:
            pass
        return []


def select_filter_option(page, label_text, option_text):
    try:
        label = page.locator(f"text={label_text}").first
        label.scroll_into_view_if_needed()

        dropdown_button = label.locator(
            "xpath=following::button[@data-testid='dropdown']"
        ).first
        dropdown_button.click()

        dropdown_menu = page.locator(
            "[data-testid='dropdown-list']:visible"
        ).first
        dropdown_menu.wait_for(state="visible", timeout=5000)

        options = dropdown_menu.locator("[data-testid='dropdown-option']")
        count = options.count()

        for i in range(count):
            opt = options.nth(i)
            if option_text.lower() in opt.inner_text().lower():
                opt.scroll_into_view_if_needed()
                opt.click(force=True)
                print(f"[INFO] Filter applied: {label_text} → {option_text}")
                time.sleep(1)
                return True

        print(f"[WARN] Option '{option_text}' not found for filter '{label_text}', skipping")
        page.keyboard.press("Escape")
        time.sleep(0.5)
        return False

    except Exception as e:
        print(f"[WARN] Failed to apply filter '{label_text}': {e}")
        try:
            page.keyboard.press("Escape")
        except Exception:
            pass
        return False


def go_to_page(page, page_number):
    selectors = [
        f'[data-testid="paginationBlock{page_number}"]',
        f'a[data-testid="paginationBlock{page_number}"]',
        f'nav[aria-label*="pagination" i] a:text-is("{page_number}")',
        f'nav[aria-label*="pagination" i] button:text-is("{page_number}")',
    ]

    for selector in selectors:
        try:
            el = page.query_selector(selector)
            if not el:
                continue
            el.scroll_into_view_if_needed()
            time.sleep(0.5)
            el.click()
            page.wait_for_load_state("networkidle")
            return True
        except Exception:
            continue

    print(f"[INFO] Page {page_number} not available.")
    return False


def extract_card_summary(card):
    """Trích xuất thông tin từ thẻ công việc ở danh sách cột trái."""
    job_key = card.get_attribute("data-jobkey") or ""

    title_link_el = (
        card.query_selector('[data-testid="searchSerpJobTitle"] a')
        or card.query_selector('h2 a[href]')
        or card.query_selector('a[href*="/job/"]')
        or card.query_selector('a[href]')
    )

    title = clean_text(title_link_el.inner_text()) if title_link_el else "N/A"
    raw_href = None
    if title_link_el:
        raw_href = title_link_el.get_attribute("href") or title_link_el.get_attribute("data-mdref")

    if raw_href:
        link = urllib.parse.urljoin(HOME_DOMAIN, raw_href.strip())
    elif job_key:
        link = f"{HOME_DOMAIN}/job/{job_key}"
    else:
        link = "N/A"

    company_el = (
        card.query_selector('[data-testid="companyName"]')
        or card.query_selector("span.jobposting-company")
    )
    location_el = (
        card.query_selector('[data-testid="searchSerpJobLocation"]')
        or card.query_selector("span.jobposting-location")
    )

    company = clean_text(company_el.inner_text()) if company_el else "N/A"
    location = clean_text(location_el.inner_text()) if location_el else "N/A"

    if company == "N/A" or location == "N/A":
        subtitle_p = card.query_selector("p")
        if subtitle_p:
            sub_text = clean_text(subtitle_p.inner_text())
            if "—" in sub_text:
                left, right = [part.strip() for part in sub_text.split("—", 1)]
                if company == "N/A" and left:
                    company = left
                if location == "N/A" and right:
                    cleaned_loc = re.sub(r"\s+\d+(?:\.\d+)?\s*★?$", "", right).strip()
                    location = cleaned_loc or right

    salary = "N/A"
    card_job_type = "N/A"
    chips_container = card.query_selector('[data-testid="variant3-allChips"]')
    if chips_container:
        chip_texts = chips_container.evaluate(
            """el => Array.from(el.querySelectorAll('*'))
                .filter(n => n.children.length === 0 && !n.closest('svg') && n.textContent.trim())
                .map(n => n.textContent.trim())"""
        )
        for txt in chip_texts:
            if "$" in txt and salary == "N/A":
                salary = txt
            elif txt.lower() in {
                "full-time", "part-time", "contract", "permanent",
                "temporary", "internship", "casual", "seasonal"
            } and card_job_type == "N/A":
                card_job_type = txt
    else:
        salary_el = (
            card.query_selector("span.SalaryEstimate")
            or card.query_selector("span:has-text('$')")
        )
        if salary_el:
            salary = clean_text(salary_el.inner_text())

    quick_apply_el = (
        card.query_selector('[data-testid="searchSerpJobQuickApply"]')
        or card.query_selector("span.QuickApply")
    )
    quick_apply = clean_text(quick_apply_el.inner_text()) if quick_apply_el else "apply_now"

    posted_on_card = "N/A"
    card_lines = [clean_text(line) for line in card.inner_text().splitlines() if clean_text(line)]
    for line in reversed(card_lines):
        if line.lower() == "quick apply":
            quick_apply = "Quick apply"
        elif re.match(r"^(?:\d+[hdwmy]\+?|just posted|today)$", line, re.I):
            posted_on_card = line
            break

    return {
        "job_key": job_key,
        "title": title,
        "link": link,
        "title_link_el": title_link_el,
        "company": company,
        "location": location,
        "salary": salary,
        "card_job_type": card_job_type,
        "quick_apply": quick_apply,
        "posted_on_card": posted_on_card,
    }


def parse_view_job_pane(target_page, fallback_link="N/A"):
    """Đọc toàn bộ chi tiết từ các selector viewJob* (Right Panel hoặc trang chi tiết)."""
    details = {
        "job_type_detail": "N/A",
        "posted_date_detail": "N/A",
        "salary_detail": "N/A",
        "qualifications": "N/A",
        "description": "N/A",
        "apply_type": "N/A",
        "apply_link": fallback_link,
    }

    # 1. Job details (Part-time / $18.45 an hour / 12 days ago)
    try:
        heading = target_page.locator(':is(h2, h3, p, span):text-is("Job details")').first
        if heading.count() > 0:
            section = heading.locator("xpath=..")
            lines = [clean_text(l) for l in section.inner_text().splitlines() if clean_text(l)]
            job_types = []
            for line in lines:
                if line.lower() == "job details":
                    continue
                if re.search(r"\b(?:ago|today|just posted)\b", line, re.I):
                    if details["posted_date_detail"] == "N/A":
                        details["posted_date_detail"] = line
                elif "$" in line and details["salary_detail"] == "N/A":
                    details["salary_detail"] = line
                else:
                    job_types.append(line)
            if job_types:
                details["job_type_detail"] = " | ".join(job_types)
    except Exception:
        pass

    # 2. Qualifications
    try:
        qual_container = target_page.locator('[data-testid="viewJobQualificationsContainer"]').first
        if qual_container.count() > 0:
            items = qual_container.evaluate(
                """el => {
                    const seen = new Set();
                    const res = [];
                    for (const n of el.querySelectorAll('*')) {
                        if (n.children.length === 0 && !n.closest('svg')) {
                            const t = n.textContent.trim();
                            if (t && t.toLowerCase() !== 'qualifications' && !seen.has(t)) {
                                seen.add(t);
                                res.push(t);
                            }
                        }
                    }
                    return res;
                }"""
            )
            if items:
                details["qualifications"] = " | ".join(items)
    except Exception:
        pass

    # 3. Full job description
    try:
        desc_el = target_page.locator('[data-testid="viewJobBodyJobFullDescriptionContent"]').first
        if desc_el.count() > 0:
            desc_text = desc_el.inner_text().strip()
            if desc_text:
                details["description"] = desc_text
    except Exception:
        pass

    # 4. Apply button & Apply link
    try:
        apply_btn = target_page.locator('[data-testid="viewJobHeaderFooterApplyButton"]').first
        if apply_btn.count() > 0:
            btn_text = clean_text(apply_btn.inner_text())
            if btn_text:
                details["apply_type"] = btn_text
            href = apply_btn.get_attribute("href")
            if href and href.strip():
                details["apply_link"] = urllib.parse.urljoin(HOME_DOMAIN, href.strip())
    except Exception:
        pass

    return details


def get_right_pane_snapshot(page):
    """Lấy chữ ký nhanh của khung chi tiết bên phải để phát hiện sự thay đổi."""
    title_text = ""
    apply_href = ""
    desc_prefix = ""
    try:
        t = page.locator('[data-testid="viewJobTitle"]').first
        if t.count() > 0:
            title_text = clean_text(t.inner_text()).lower()
    except Exception:
        pass
    try:
        a = page.locator('[data-testid="viewJobHeaderFooterApplyButton"]').first
        if a.count() > 0:
            apply_href = a.get_attribute("href") or ""
    except Exception:
        pass
    try:
        d = page.locator('[data-testid="viewJobBodyJobFullDescriptionContent"]').first
        if d.count() > 0:
            desc_prefix = clean_text(d.inner_text())[:150]
    except Exception:
        pass
    return title_text, apply_href, desc_prefix


def click_card_and_wait_right_pane(
    page, title_el, expected_title, allow_preselected=False, timeout_sec=6.0
):
    """Click card và đảm bảo khung phải đã đổi đủ Title, Description và Apply Link."""
    expected_norm = clean_text(expected_title).lower()
    before_title, before_apply, before_desc = get_right_pane_snapshot(page)

    if allow_preselected:
        try:
            if (
                title_el.get_attribute("aria-current") == "page"
                and before_title == expected_norm
                and bool(before_apply)
            ):
                return True
        except Exception:
            pass

    try:
        title_el.scroll_into_view_if_needed()
        title_el.click()
    except Exception:
        return False

    deadline = time.time() + timeout_sec

    while time.time() < deadline:
        cur_title, cur_apply, cur_desc = get_right_pane_snapshot(page)
        if cur_title == expected_norm:
            desc_changed = bool(cur_desc) and (cur_desc != before_desc or not before_desc)
            apply_changed = bool(cur_apply) and (cur_apply != before_apply or not before_apply)
            if desc_changed and apply_changed:
                return True
        time.sleep(0.2)

    return False


def fetch_details_via_new_tab(context, job_url):
    """Fallback mở tab phụ nếu khung bên phải không cập nhật hoặc 2 job giống nhau hoàn toàn."""
    detail_page = context.new_page()
    try:
        detail_page.goto(job_url, wait_until="domcontentloaded", timeout=30000)
        try:
            detail_page.locator('[data-testid="viewJobBodyJobFullDescriptionContent"]').first.wait_for(
                state="visible", timeout=6000
            )
        except Exception:
            pass
        return parse_view_job_pane(detail_page, fallback_link=job_url)
    except Exception as e:
        print(f"[WARN] Fallback tab failed for {job_url}: {e}")
        return {
            "job_type_detail": "N/A",
            "posted_date_detail": "N/A",
            "salary_detail": "N/A",
            "qualifications": "N/A",
            "description": "N/A",
            "apply_type": "N/A",
            "apply_link": job_url,
        }
    finally:
        try:
            detail_page.close()
        except Exception:
            pass


# ---------- Crawl ----------
def crawl():
    global jobs
    fingerprints = set()
    current_page = 1

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=False, channel="chrome")
        context = browser.new_context(viewport={"width": 1366, "height": 900})
        page = context.new_page()
        page.goto(f"{HOME_DOMAIN}/")

        try:
            consent_btn = page.query_selector('button:has-text("Accept")')
            if consent_btn:
                consent_btn.click()
                wait(2000)
        except Exception:
            pass

        page.goto(BASE_URL)

        try:
            consent_btn = page.query_selector('button:has-text("Accept")')
            if consent_btn:
                consent_btn.click()
                wait(2000)
        except Exception:
            pass

        page.wait_for_load_state("networkidle")

        if check_404_page(page):
            browser.close()
            handle_exit(message="❌ SimplyHired returned a 404 error. Try again later.")

        if check_no_results(page, JOB_TITLE, LOCATION):
            browser.close()
            handle_exit(
                message=f"⚠️ No jobs found for '{JOB_TITLE}'"
                + (f" in '{LOCATION}'." if LOCATION else ".")
            )

        time.sleep(2)

        selected_filters = {}

        for label in FILTER_LABELS:
            options = get_dropdown_options(page, label)
            if not options:
                print(f"[INFO] No options available for {label}, skipping")
                continue

            choice = ask_filter_choice_dynamic(label, options)
            if choice:
                selected_filters[label] = choice

        for label, option in selected_filters.items():
            select_filter_option(page, label, option)
            page.wait_for_load_state("networkidle")
            wait(2000)
            time.sleep(1)

            if check_404_page(page):
                browser.close()
                handle_exit(message="❌ SimplyHired returned a 404 error. Try again later.")

            if check_no_results(page, JOB_TITLE, LOCATION):
                browser.close()
                handle_exit(
                    message=f"⚠️ No jobs found for '{JOB_TITLE}'"
                    + (f" in '{LOCATION}'." if LOCATION else ".")
                )

        while current_page <= MAX_PAGES:
            print(f"[+] Crawling page {current_page}")

            if check_404_page(page):
                browser.close()
                handle_exit(message="❌ SimplyHired returned a 404 error. Try again later.")

            if check_no_results(page, JOB_TITLE, LOCATION):
                browser.close()
                handle_exit(
                    message=f"⚠️ No jobs found for '{JOB_TITLE}'"
                    + (f" in '{LOCATION}'." if LOCATION else ".")
                )

            page.wait_for_selector(
                '[data-testid="searchSerpJob"]',
                state="attached",
                timeout=30000
            )

            cards = page.query_selector_all('[data-testid="searchSerpJob"]')
            print(f"[DEBUG] Found {len(cards)} job cards")

            for idx, card in enumerate(cards):
                summary = extract_card_summary(card)
                title = summary["title"]
                link = summary["link"]
                if title == "N/A" and link == "N/A":
                    continue

                fingerprint = (
                    f"key:{summary['job_key']}"
                    if summary["job_key"]
                    else f"{summary['company']}{title}{summary['location']}".lower().replace(" ", "")
                )
                if fingerprint in fingerprints:
                    continue

                print(f"  - Reading details: {title}")

                clicked_ok = False
                title_el = summary["title_link_el"]
                if title_el:
                    clicked_ok = click_card_and_wait_right_pane(
                        page,
                        title_el,
                        title,
                        allow_preselected=(current_page == 1 and idx == 0),
                        timeout_sec=6.0,
                    )

                if "/search" not in page.url:
                    try:
                        page.go_back(wait_until="domcontentloaded")
                        page.wait_for_selector('[data-testid="searchSerpJob"]', timeout=15000)
                    except Exception:
                        pass
                    clicked_ok = False

                if clicked_ok:
                    details = parse_view_job_pane(page, fallback_link=link)
                elif link != "N/A":
                    print(f"    -> Fallback to new tab: {link}")
                    details = fetch_details_via_new_tab(context, link)
                else:
                    details = parse_view_job_pane(page, fallback_link=link)

                time.sleep(0.5)

                final_salary = summary["salary"] if summary["salary"] != "N/A" else details["salary_detail"]
                final_job_type = (
                    details["job_type_detail"]
                    if details["job_type_detail"] != "N/A"
                    else summary["card_job_type"]
                )
                final_posted = (
                    summary["posted_on_card"]
                    if summary["posted_on_card"] != "N/A"
                    else details["posted_date_detail"]
                )
                final_apply_type = (
                    details["apply_type"]
                    if details["apply_type"] != "N/A"
                    else summary["quick_apply"]
                )

                filter_meta = normalize_filters_for_csv(selected_filters)

                job = {
                    "search": JOB_TITLE,
                    "job_key": summary["job_key"] or "N/A",
                    "company": summary["company"],
                    "title": title,
                    "link": link,
                    "apply_link": details["apply_link"],
                    "salary": final_salary,
                    "location": summary["location"],
                    "quick_apply": final_apply_type,
                    "job_type_detail": final_job_type,
                    "posted_date": final_posted,
                    "qualifications": details["qualifications"],
                    "description": details["description"],
                    "filter_distance": filter_meta["distance"],
                    "filter_job_type": filter_meta["job_type"],
                    "filter_minimum_salary": filter_meta["minimum_salary"],
                    "filter_date_added": filter_meta["date_added"],
                    "page": current_page,
                }

                jobs.append(job)
                fingerprints.add(fingerprint)

            next_page = current_page + 1
            if next_page > MAX_PAGES:
                break

            print(f"[INFO] Clicking page {next_page}")
            success = go_to_page(page, next_page)

            if not success:
                print("[INFO] No more pages found.")
                break

            current_page += 1
            time.sleep(2)

        print(f"[INFO] Finished crawling {current_page} page(s)")
        browser.close()

    return jobs


# ---------- CSV ----------
def export_csv(jobs):
    print("[DEBUG] Exporting CSV...")
    print(f"[DEBUG] OUTPUT_FILE: {OUTPUT_FILE}")
    print(f"[DEBUG] jobs length before export: {len(jobs)}")

    with open(OUTPUT_FILE, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow([
            "Search Keyword",
            "Search Location",
            "Job Key",
            "Company",
            "Job Title",
            "Job Link",
            "Apply Link",
            "Salary",
            "Quick Apply/Apply Now",
            "Location",
            "Job Type (Detail)",
            "Posted",
            "Qualifications",
            "Job Description",
            "Filter Distance",
            "Filter Job Type",
            "Filter Minimum Salary",
            "Filter Date Added",
            "Page",
        ])

        for j in jobs:
            writer.writerow([
                JOB_TITLE,
                LOCATION if LOCATION else "Any",
                j["job_key"],
                j["company"],
                j["title"],
                j["link"],
                j["apply_link"],
                j["salary"],
                j["quick_apply"],
                j["location"],
                j["job_type_detail"],
                j["posted_date"],
                j["qualifications"],
                j["description"],
                j["filter_distance"],
                j["filter_job_type"],
                j["filter_minimum_salary"],
                j["filter_date_added"],
                j["page"],
            ])

    print(f"\n✅ Exported {len(jobs)} jobs to {OUTPUT_FILE}")


# ---------- Run ----------
try:
    crawl()
finally:
    handle_exit(message="✅ Crawling finished.")