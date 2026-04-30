import requests
import json
import os
import re
from datetime import datetime
from zoneinfo import ZoneInfo
from playwright.sync_api import sync_playwright


def load_config():
    config_path = os.path.join(os.path.dirname(__file__), "config.json")
    with open(config_path) as f:
        return json.load(f)


def is_active_window(config):
    tz = ZoneInfo(config["timezone"])
    now = datetime.now(tz)
    day_name = now.strftime("%A")

    if day_name not in config["schedule"]:
        return False

    window = config["schedule"][day_name]
    return window["start"] <= now.hour < window["end"]


def launch_browser():
    p = sync_playwright().start()
    browser = p.chromium.launch(headless=True)
    return p, browser


def fetch_page(browser, url):
    page = browser.new_page()
    page.goto(url, wait_until="networkidle", timeout=60000)
    content = page.content()
    page.close()
    return content


def section_has_odds(content, section_name):
    """Check if a section has odds numbers (e.g. -126, +104) populated."""
    lower = content.lower()
    idx = lower.find(section_name.lower())
    if idx < 0:
        return False

    next_section = len(content)
    for other in ["round 1 matchups", "round 2 matchups", "round 3 matchups",
                   "round 4 matchups", "tournament matchups"]:
        other_idx = lower.find(other.lower(), idx + len(section_name))
        if other_idx > idx and other_idx < next_section:
            next_section = other_idx

    section_html = content[idx:next_section]
    odds = re.findall(r'[+-]\d{3,4}', section_html)
    return len(odds) > 0


def check_odds(browser, config):
    content = fetch_page(browser, config["url"])
    found = []

    for term in config["search_terms"]:
        if section_has_odds(content, term):
            found.append(term)

    return found


def get_dropbox_pdfs(browser, config):
    """Get PGA PDFs with their file sizes from Dropbox folder."""
    if "dropbox" not in config:
        return {}

    dropbox = config["dropbox"]
    page = browser.new_page()
    page.goto(dropbox["url"], wait_until="networkidle", timeout=60000)

    # Wait for file list to render — Dropbox is heavily JS-driven
    try:
        page.wait_for_selector('[role=row]', timeout=15000)
    except Exception:
        # Try a second load attempt
        print("[dropbox] no rows on first load, retrying...")
        page.reload(wait_until="networkidle", timeout=60000)
        try:
            page.wait_for_selector('[role=row]', timeout=15000)
        except Exception:
            print("[dropbox] no rows after retry")
            page.close()
            return {}

    rows = page.query_selector_all('[role=row]')
    print(f"[dropbox] found {len(rows)} rows on page")
    pdfs = {}
    for row in rows:
        text = row.inner_text().strip()
        if '.pdf' not in text.lower():
            continue
        # Format: "name.pdf\tmodified\tsize"
        parts = [p.strip() for p in text.split('\t') if p.strip()]
        if len(parts) < 3:
            continue
        name = parts[0]
        size = parts[-1]
        for keyword in dropbox["keywords"]:
            if keyword.lower() in name.lower():
                pdfs[name] = size
                break

    page.close()
    return pdfs


def load_state():
    state_path = os.path.join(os.path.dirname(__file__), "state.json")
    if os.path.exists(state_path):
        with open(state_path) as f:
            return json.load(f)
    return {"notified": {}, "known_pdfs": {}}


def save_state(state):
    state_path = os.path.join(os.path.dirname(__file__), "state.json")
    with open(state_path, "w") as f:
        json.dump(state, f, indent=2)


def send_notification(message, title="Lines Dropped"):
    topic = os.environ["NTFY_TOPIC"]
    requests.post(
        f"https://ntfy.sh/{topic}",
        data=message.encode("utf-8"),
        headers={"Title": title},
    )


def check_dropbox(browser, config, state):
    """Check Dropbox for new or updated PGA PDFs. Runs regardless of schedule."""
    try:
        current_pdfs = get_dropbox_pdfs(browser, config)
    except Exception as e:
        print(f"[dropbox] scrape failed: {e}")
        return

    if not current_pdfs:
        print("[dropbox] no PDFs found — possible scrape failure, keeping existing state")
        return

    print(f"[dropbox] found {len(current_pdfs)} PDFs: {list(current_pdfs.keys())}")
    known_pdfs = state.get("known_pdfs", {})

    for name, size in current_pdfs.items():
        if name not in known_pdfs:
            send_notification(f"New PDF: {name} ({size})", title="New PDF Uploaded")
            print(f"[dropbox] notified: new PDF {name}")
        elif known_pdfs[name] != size:
            send_notification(
                f"PDF updated: {name} ({known_pdfs[name]} → {size})",
                title="PDF Updated",
            )
            print(f"[dropbox] notified: updated PDF {name}")

    state["known_pdfs"] = current_pdfs


def main():
    config = load_config()

    p, browser = launch_browser()

    try:
        state = load_state()
        today = datetime.now(ZoneInfo(config["timezone"])).strftime("%Y-%m-%d")

        # Dropbox PDF check — always runs (no schedule gate)
        check_dropbox(browser, config, state)

        # Odds check — only during active window
        if is_active_window(config) and config.get("odds_enabled", True):
            found_odds = check_odds(browser, config)
            for term in found_odds:
                state_key = f"{today}|{term}"
                if state_key in state["notified"]:
                    continue
                send_notification(f"Lines dropped: {term.upper()} - {config['url']}")
                state["notified"][state_key] = datetime.now().isoformat()

        if len(state["notified"]) > 50:
            entries = sorted(state["notified"].items(), key=lambda x: x[1], reverse=True)
            state["notified"] = dict(entries[:50])

        save_state(state)
    finally:
        browser.close()
        p.stop()


if __name__ == "__main__":
    main()
