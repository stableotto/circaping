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


def fetch_page(config):
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page()
        page.goto(config["url"], wait_until="networkidle", timeout=60000)
        content = page.content()
        browser.close()
    return content


def section_has_odds(content, section_name):
    """Check if a section has odds numbers (e.g. -126, +104) populated."""
    lower = content.lower()
    idx = lower.find(section_name.lower())
    if idx < 0:
        return False

    # Find the next section boundary or take a large chunk
    next_section = len(content)
    for other in ["round 1 matchups", "round 2 matchups", "round 3 matchups",
                   "round 4 matchups", "tournament matchups"]:
        other_idx = lower.find(other.lower(), idx + len(section_name))
        if other_idx > idx and other_idx < next_section:
            next_section = other_idx

    section_html = content[idx:next_section]
    odds = re.findall(r'[+-]\d{3,4}', section_html)
    return len(odds) > 0


def check_page(config):
    content = fetch_page(config)
    found = []

    for term in config["search_terms"]:
        if section_has_odds(content, term):
            found.append(term)

    return found


def load_state():
    state_path = os.path.join(os.path.dirname(__file__), "state.json")
    if os.path.exists(state_path):
        with open(state_path) as f:
            return json.load(f)
    return {"notified": {}}


def save_state(state):
    state_path = os.path.join(os.path.dirname(__file__), "state.json")
    with open(state_path, "w") as f:
        json.dump(state, f, indent=2)


def send_notification(message):
    topic = os.environ["NTFY_TOPIC"]
    requests.post(
        f"https://ntfy.sh/{topic}",
        data=message.encode("utf-8"),
        headers={"Title": "Lines Dropped"},
    )


def main():
    config = load_config()

    if not is_active_window(config):
        return

    found = check_page(config)

    if not found:
        return

    state = load_state()

    today = datetime.now(ZoneInfo(config["timezone"])).strftime("%Y-%m-%d")

    for term in found:
        state_key = f"{today}|{term}"

        if state_key in state["notified"]:
            continue

        send_notification(f"Lines dropped: {term.upper()} - {config['url']}")
        state["notified"][state_key] = datetime.now().isoformat()

    if len(state["notified"]) > 50:
        entries = sorted(state["notified"].items(), key=lambda x: x[1], reverse=True)
        state["notified"] = dict(entries[:50])

    save_state(state)


if __name__ == "__main__":
    main()
