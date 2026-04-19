import requests
import smtplib
import json
import os
from email.mime.text import MIMEText
from datetime import datetime
from zoneinfo import ZoneInfo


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


def check_page(config):
    url = config["url"]
    headers = {
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"
    }
    resp = requests.get(url, headers=headers, timeout=30)
    resp.raise_for_status()

    content = resp.text.lower()
    found = []

    for term in config["search_terms"]:
        if term.lower() in content:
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


def send_sms(message, config):
    phone = os.environ["PHONE_NUMBER"]
    gmail_user = os.environ["GMAIL_USER"]
    gmail_pass = os.environ["GMAIL_APP_PASSWORD"]
    carrier = config.get("carrier_gateway", os.environ.get("CARRIER_GATEWAY", "tmomail.net"))

    to_addr = f"{phone}@{carrier}"
    msg = MIMEText(message)
    msg["Subject"] = ""
    msg["From"] = gmail_user
    msg["To"] = to_addr

    with smtplib.SMTP_SSL("smtp.gmail.com", 465) as server:
        server.login(gmail_user, gmail_pass)
        server.send_message(msg)


def main():
    config = load_config()

    if not is_active_window(config):
        return

    found = check_page(config)

    if not found:
        return

    state = load_state()

    # Use today's date as part of the key so alerts reset daily
    today = datetime.now(ZoneInfo(config["timezone"])).strftime("%Y-%m-%d")

    for term in found:
        state_key = f"{today}|{term}"

        if state_key in state["notified"]:
            continue

        send_sms(f"{term.upper()} detected - {config['url']}", config)
        state["notified"][state_key] = datetime.now().isoformat()

    # Keep only last 20 entries
    if len(state["notified"]) > 20:
        entries = sorted(state["notified"].items(), key=lambda x: x[1], reverse=True)
        state["notified"] = dict(entries[:20])

    save_state(state)


if __name__ == "__main__":
    main()
