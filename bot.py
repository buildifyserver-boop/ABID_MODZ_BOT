"""
Telegram Bot - License Buy System (DPMods_Security schema)
------------------------------------------------------------
Deploy target: Python bot hosting (Render, direct Python process, Telegram
long polling). No webhook, Flask server, public URL, PORT variable, or
environment variables are required or used. Every setting is hardcoded
directly below in the Configuration section.

Firebase structure:

    DPMods_Security/
        Keys/{keyId}
            -> {Username, CreatorChatId, DeviceLimit, ExpiryDate,
                ExpiresAt, PlanCode, PlanLabel, Devices, Banned}

        Bot_Sessions/{chat_id}
            -> {Pending?: {...}}   # only used to remember the current
                                    # multi-step Buy Key wizard state

        Users/{chat_id}
            -> {Balance: int}       # in Taka (৳)

        Payments/{paymentId}
            -> {ChatId, Username, PlanCode, PlanLabel, Price, DeviceLimit,
                KeyType, CustomKey, Method, TransactionId, Status, CreatedAt}

Features
========
1. Bot is OPEN for everyone. No referral key / activation is required.
   /start goes straight to the Main Menu.
2. 🛒 Buy Key — user picks Auto Generate or Custom Name, then a
   duration + price, then a device limit, then confirms.
     - If wallet balance covers the price -> key is created instantly.
     - If not -> user picks বিকাশ/নগদ, sends payment to the admin
       number, submits the Transaction ID, and the request is sent
       to the Admin chat for Approve / Reject.
     - When Admin approves, the price is added to that user's wallet
       balance (Users/{chat_id}/Balance) and the user can then Buy Key
       any time using that balance.
3. 💰 Balance — shows the user's current wallet balance.
4. 🗂 My Keys — shows only keys created by this Telegram chat ID, with
   working Delete / Ban / Unban buttons (unchanged from before).
5. /removekey KEY — owner-only permanent key removal (unchanged).
6. Telegram long polling via getUpdates; no webhook or Flask server.
"""

import json
import random
import string
import time
from datetime import datetime, timedelta, timezone

import requests


# --------------------------------------------------------------------------
# Configuration — EDIT THESE VALUES DIRECTLY IN THIS FILE (no env vars used)
# --------------------------------------------------------------------------

# Paste the Telegram bot token from @BotFather between the quotes.
BOT_TOKEN = "9215247421:AAF8_aMTCus6oKGF9b5u9wKee3DFqUPps1c"

# Firebase settings (Firebase Auth email/password for a service-style user).
FIREBASE_DB_URL = "https://rfxaim-default-rtdb.firebaseio.com"
FIREBASE_API_KEY = "AIzaSyAZDle1IozrEpOdVE9nggFB_j1ZnEzrdxE"
FIREBASE_ADMIN_EMAIL = "ufbfahimyt250@gmail.com"
FIREBASE_ADMIN_PASSWORD = "fahim@2507713"

TELEGRAM_API = f"https://api.telegram.org/bot{BOT_TOKEN}"
ROOT = "DPMods_Security"

# Branding — edit these whenever you want to change the public links/name.
BOT_BRAND = "ABID MODZ"
ADMIN_USERNAME = "@carrom_beast_officials"
GROUP_LINK = "https://t.me/carrom_beast_official"
KEY_PREFIX = "ABID"

# --------------------------------------------------------------------------
# ADMIN CHAT ID — REQUIRED for the Buy Key payment-approval system.
# This must be your own numeric Telegram chat id (NOT your @username).
# Open a chat with @userinfobot (or similar) on Telegram and send it any
# message; it will reply with your numeric "Id". Paste that number below.
# Every "send payment request" message and every Approve/Reject button
# will be sent to / only accepted from this chat id.
# --------------------------------------------------------------------------
ADMIN_CHAT_ID = 6292615879

# Manual payment numbers shown to the user when their balance is not enough.
BKASH_NUMBER = "01300846704"
NAGAD_NUMBER = "01300846704"

# Telegram long-polling settings.
POLLING_TIMEOUT = 50       # Telegram server-side long-poll timeout (seconds)
REQUEST_TIMEOUT = 65       # Must be longer than POLLING_TIMEOUT
RETRY_DELAY = 5            # Reconnect delay after network/API errors

# --------------------------------------------------------------------------
# Buy Key plans — duration, price (৳) and how long the key stays valid.
# "delta": None means the key never expires (Lifetime).
# Edit the prices/durations here any time.
# --------------------------------------------------------------------------

BUY_PLANS = {
    "1d": {"label": "1 Day", "delta": timedelta(days=1), "price": 20},
    "3d": {"label": "3 Days", "delta": timedelta(days=3), "price": 50},
    "7d": {"label": "7 Days", "delta": timedelta(days=7), "price": 100},
    "30d": {"label": "30 Days", "delta": timedelta(days=30), "price": 200},
    "lifetime": {"label": "Lifetime", "delta": None, "price": 500},
}


# --------------------------------------------------------------------------
# Firebase Auth
# --------------------------------------------------------------------------

_token_cache = {
    "id_token": "",
    "refresh_token": "",
    "expires_at": 0,
}


def _firebase_sign_in():
    r = requests.post(
        "https://identitytoolkit.googleapis.com/v1/accounts:signInWithPassword",
        params={"key": FIREBASE_API_KEY},
        json={
            "email": FIREBASE_ADMIN_EMAIL,
            "password": FIREBASE_ADMIN_PASSWORD,
            "returnSecureToken": True,
        },
        timeout=10,
    )
    r.raise_for_status()
    data = r.json()
    _token_cache["id_token"] = data["idToken"]
    _token_cache["refresh_token"] = data["refreshToken"]
    _token_cache["expires_at"] = time.time() + int(data["expiresIn"]) - 60
    return _token_cache["id_token"]


def _firebase_refresh():
    r = requests.post(
        "https://securetoken.googleapis.com/v1/token",
        params={"key": FIREBASE_API_KEY},
        data={
            "grant_type": "refresh_token",
            "refresh_token": _token_cache["refresh_token"],
        },
        timeout=10,
    )
    r.raise_for_status()
    data = r.json()
    _token_cache["id_token"] = data["id_token"]
    _token_cache["refresh_token"] = data["refresh_token"]
    _token_cache["expires_at"] = time.time() + int(data["expires_in"]) - 60
    return _token_cache["id_token"]


def _get_id_token():
    if not _token_cache["id_token"]:
        return _firebase_sign_in()
    if time.time() >= _token_cache["expires_at"]:
        try:
            return _firebase_refresh()
        except requests.RequestException:
            return _firebase_sign_in()
    return _token_cache["id_token"]


# --------------------------------------------------------------------------
# Firebase REST helpers
# --------------------------------------------------------------------------

def fb_get(path):
    r = requests.get(
        f"{FIREBASE_DB_URL}/{path}.json",
        params={"auth": _get_id_token()},
        timeout=10,
    )
    r.raise_for_status()
    return r.json()


def fb_set(path, data):
    r = requests.put(
        f"{FIREBASE_DB_URL}/{path}.json",
        params={"auth": _get_id_token()},
        json=data,
        timeout=10,
    )
    r.raise_for_status()
    return r.json()


def fb_delete(path):
    r = requests.delete(
        f"{FIREBASE_DB_URL}/{path}.json",
        params={"auth": _get_id_token()},
        timeout=10,
    )
    r.raise_for_status()
    return r.json()


def fb_patch(path, data):
    r = requests.patch(
        f"{FIREBASE_DB_URL}/{path}.json",
        params={"auth": _get_id_token()},
        json=data,
        timeout=10,
    )
    r.raise_for_status()
    return r.json()


# --------------------------------------------------------------------------
# Telegram helpers
# --------------------------------------------------------------------------

def tg_call(method, payload):
    """Call a Telegram Bot API method and return its JSON response."""
    try:
        response = requests.post(
            f"{TELEGRAM_API}/{method}",
            json=payload,
            timeout=REQUEST_TIMEOUT,
        )
        response.raise_for_status()
        result = response.json()
        if not result.get("ok"):
            print(f"[telegram] {method} API error: {result.get('description', 'Unknown error')}")
        return result
    except (requests.RequestException, ValueError) as exc:
        print(f"[telegram] {method} request failed: {exc}")
        return {}


def send_message(chat_id, text, reply_markup=None, parse_mode="Markdown"):
    payload = {"chat_id": chat_id, "text": text, "parse_mode": parse_mode}
    if reply_markup is not None:
        payload["reply_markup"] = reply_markup
    return tg_call("sendMessage", payload)


def edit_message(chat_id, message_id, text, reply_markup=None, parse_mode="Markdown"):
    payload = {
        "chat_id": chat_id,
        "message_id": message_id,
        "text": text,
        "parse_mode": parse_mode,
    }
    if reply_markup is not None:
        payload["reply_markup"] = reply_markup
    return tg_call("editMessageText", payload)


def delete_telegram_message(chat_id, message_id):
    return tg_call("deleteMessage", {"chat_id": chat_id, "message_id": message_id})


def answer_callback(callback_id, text=None, show_alert=False):
    payload = {"callback_query_id": callback_id}
    if text:
        payload["text"] = text
        payload["show_alert"] = show_alert
    return tg_call("answerCallbackQuery", payload)


# --------------------------------------------------------------------------
# Main keyboards — visual labels are intentionally easy to customize.
# --------------------------------------------------------------------------

MAIN_MENU_KB = {
    "keyboard": [
        [
            {"text": "🛒 Buy Key"},
            {"text": "🗂 My Keys"},
        ],
        [
            {"text": "💰 Balance"},
            {"text": "ℹ️ Help & Commands"},
        ],
    ],
    "resize_keyboard": True,
    "is_persistent": True,
    "input_field_placeholder": "Choose an option or send a command…",
}


def key_type_inline_kb():
    return {
        "inline_keyboard": [
            [
                {"text": "⚡ Auto Generate", "callback_data": "type:manual"},
                {"text": "✍️ Custom Name", "callback_data": "type:name"},
            ]
        ]
    }


def buy_plan_inline_kb():
    buttons = [
        {
            "text": f"🗓 {plan['label']} — ৳{plan['price']}",
            "callback_data": f"buydur:{code}",
        }
        for code, plan in BUY_PLANS.items()
    ]
    rows = [[button] for button in buttons]
    return {"inline_keyboard": rows}


def confirm_purchase_kb():
    return {
        "inline_keyboard": [[
            {"text": "✅ Confirm & Buy", "callback_data": "buyconfirm"},
            {"text": "❌ Cancel", "callback_data": "buycancel"},
        ]]
    }


def payment_method_kb():
    return {
        "inline_keyboard": [[
            {"text": "📱 বিকাশ (bKash)", "callback_data": "paymethod:bkash"},
            {"text": "📱 নগদ (Nagad)", "callback_data": "paymethod:nagad"},
        ]]
    }


def admin_approval_kb(payment_id):
    return {
        "inline_keyboard": [[
            {"text": "✅ Approve", "callback_data": f"payapprove:{payment_id}"},
            {"text": "❌ Reject", "callback_data": f"payreject:{payment_id}"},
        ]]
    }


def owned_action_kb(key_id, banned):
    return {
        "inline_keyboard": [[
            {"text": "🗑 Delete", "callback_data": f"own_delete:{key_id}"},
            {"text": "🔓 Unban" if banned else "🔒 Ban", "callback_data": f"own_{'unban' if banned else 'ban'}:{key_id}"},
        ]]
    }


# --------------------------------------------------------------------------
# Date / time helpers
# --------------------------------------------------------------------------

def utc_now():
    return datetime.now(timezone.utc)


def parse_datetime(value):
    if value is None:
        return None
    value = str(value).strip()
    formats = ["%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"]
    for fmt in formats:
        try:
            dt = datetime.strptime(value, fmt)
            return dt.replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


# --------------------------------------------------------------------------
# Key status
# --------------------------------------------------------------------------

def get_key_status(key_data):
    if not isinstance(key_data, dict):
        return "UNKNOWN"
    if key_data.get("Banned") is True:
        return "BANNED"
    expires_at = parse_datetime(key_data.get("ExpiresAt"))
    if expires_at:
        if expires_at <= utc_now():
            return "EXPIRED"
        return "ACTIVE"
    expiry_date = parse_datetime(key_data.get("ExpiryDate"))
    if expiry_date:
        if expiry_date.date() < utc_now().date():
            return "EXPIRED"
        return "ACTIVE"
    return "UNKNOWN"


# --------------------------------------------------------------------------
# Device count
# --------------------------------------------------------------------------

def get_used_device_count(key_data):
    devices = key_data.get("Devices")
    if not isinstance(devices, dict):
        return 0
    count = 0
    for device_id in devices.keys():
        if device_id == "dummy":
            continue
        count += 1
    return count


# --------------------------------------------------------------------------
# Pending wizard state (per chat) — replaces the old referral "session"
# --------------------------------------------------------------------------

def get_pending(chat_id):
    data = fb_get(f"{ROOT}/Bot_Sessions/{chat_id}/Pending")
    return data if isinstance(data, dict) else {}


def set_pending(chat_id, pending):
    fb_patch(f"{ROOT}/Bot_Sessions/{chat_id}", {"Pending": pending})


def clear_pending(chat_id):
    fb_delete(f"{ROOT}/Bot_Sessions/{chat_id}/Pending")


# --------------------------------------------------------------------------
# Wallet balance
# --------------------------------------------------------------------------

def get_balance(chat_id):
    data = fb_get(f"{ROOT}/Users/{chat_id}/Balance")
    try:
        return int(data)
    except (TypeError, ValueError):
        return 0


def add_balance(chat_id, amount):
    new_balance = get_balance(chat_id) + int(amount)
    fb_set(f"{ROOT}/Users/{chat_id}/Balance", new_balance)
    return new_balance


def deduct_balance(chat_id, amount):
    current = get_balance(chat_id)
    if current < amount:
        return None
    new_balance = current - int(amount)
    fb_set(f"{ROOT}/Users/{chat_id}/Balance", new_balance)
    return new_balance


# --------------------------------------------------------------------------
# License key generation
# --------------------------------------------------------------------------

def gen_license_key():
    # ABID_1234_5678 — each block is exactly 4 random digits.
    alphabet = string.digits
    while True:
        first = "".join(random.choice(alphabet) for _ in range(4))
        second = "".join(random.choice(alphabet) for _ in range(4))
        return f"{KEY_PREFIX}_{first}_{second}"


def valid_custom_key(key):
    if not key:
        return False
    if len(key) < 3 or len(key) > 40:
        return False
    allowed = string.ascii_letters + string.digits + "-_"
    return all(char in allowed for char in key)


def gen_payment_id():
    return "PAY" + "".join(random.choices(string.ascii_uppercase + string.digits, k=10))


def display_name(from_user):
    if not isinstance(from_user, dict):
        return None
    tg_username = from_user.get("username")
    if tg_username:
        return f"@{tg_username}"
    return from_user.get("first_name") or None


def create_license(chat_id, from_user, plan_code, device_limit, custom_key=None):
    plan = BUY_PLANS[plan_code]
    label = plan["label"]
    delta = plan["delta"]

    if delta is None:
        # Lifetime — set expiry far in the future so status logic keeps working.
        expires_at = datetime.utcnow() + timedelta(days=36500)
    else:
        expires_at = datetime.utcnow() + delta

    if not custom_key:
        key_id = gen_license_key()
        for _ in range(10):
            if not fb_get(f"{ROOT}/Keys/{key_id}"):
                break
            key_id = gen_license_key()
    else:
        key_id = custom_key.strip()
        if fb_get(f"{ROOT}/Keys/{key_id}"):
            raise ValueError("KEY_ALREADY_EXISTS")

    username = display_name(from_user) or f"tg_{chat_id}"

    payload = {
        "Username": username,
        "CreatorChatId": str(chat_id),
        "DeviceLimit": device_limit,
        "ExpiryDate": "Lifetime" if delta is None else expires_at.strftime("%Y-%m-%d"),
        "ExpiresAt": expires_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "PlanCode": plan_code,
        "PlanLabel": label,
        "Devices": {},
        "Banned": False,
    }

    fb_set(f"{ROOT}/Keys/{key_id}", payload)
    return key_id, label, expires_at


# --------------------------------------------------------------------------
# Key ownership helpers
# --------------------------------------------------------------------------

def key_owned_by_chat(key_data, chat_id):
    return isinstance(key_data, dict) and str(key_data.get("CreatorChatId", "")) == str(chat_id)


def get_all_keys():
    data = fb_get(f"{ROOT}/Keys")
    if not data:
        return []
    result = []
    for key_id, key_data in data.items():
        if not isinstance(key_data, dict):
            continue
        result.append((key_id, key_data))
    return result


def get_owned_keys(chat_id):
    """Return only this Telegram chat's keys; no login/referral required."""
    all_keys = get_all_keys()
    return [
        (key_id, key_data)
        for key_id, key_data in all_keys
        if key_owned_by_chat(key_data, chat_id)
    ]


def send_owned_keys_list(chat_id):
    owned = get_owned_keys(chat_id)

    if not owned:
        send_message(
            chat_id,
            "🗂 *YOUR LICENSE LIBRARY*\n"
            "━━━━━━━━━━━━━━━━━━━━\n\n"
            "এখনো তোমার অ্যাকাউন্ট থেকে কোনো License Key কেনা হয়নি।\n\n"
            "🛒 নতুন Key কিনতে নিচের *Buy Key* বাটনে চাপ দাও।",
            MAIN_MENU_KB,
        )
        return

    send_message(
        chat_id,
        "🗂 *YOUR LICENSE LIBRARY*\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        f"📦 Total keys: *{len(owned)}*\n\n"
        "প্রতিটি Key-এর নিচের বাটন দিয়ে Ban, Unban অথবা Delete করতে পারবে।",
        MAIN_MENU_KB,
    )

    status_icons = {"ACTIVE": "🟢", "EXPIRED": "⌛", "BANNED": "🔴", "UNKNOWN": "⚪"}

    for index, (key_id, data) in enumerate(owned, start=1):
        status = get_key_status(data)
        used = get_used_device_count(data)
        limit = data.get("DeviceLimit", 0)
        plan_code = data.get("PlanCode")
        expiry = "Lifetime ♾️" if plan_code == "lifetime" else data.get("ExpiryDate", "Not set")
        send_message(
            chat_id,
            "━━━━━━━━━━━━━━━━━━━━\n"
            f"🔑 *LICENSE KEY #{index}*\n\n"
            f"`{key_id}`\n\n"
            f"⏳ *Plan:* `{data.get('PlanLabel', 'N/A')}`\n"
            f"📱 *Devices:* `{used}/{limit}`\n"
            f"📊 *Status:* {status_icons.get(status, '⚪')} `{status}`\n"
            f"📅 *Expiry:* `{expiry}`",
            owned_action_kb(key_id, data.get("Banned") is True),
        )

    send_message(
        chat_id,
        "✅ *That's everything!*\n"
        "তোমার সব License Key উপরে দেখানো হয়েছে।",
        MAIN_MENU_KB,
    )


def find_owned_key(chat_id, key_id):
    data = fb_get(f"{ROOT}/Keys/{key_id}")
    return data if key_owned_by_chat(data, chat_id) else None


def owner_delete_key(chat_id, key_id):
    data = find_owned_key(chat_id, key_id)
    if not data:
        return False
    fb_delete(f"{ROOT}/Keys/{key_id}")
    return True


def owner_toggle_ban(chat_id, key_id, banned):
    data = find_owned_key(chat_id, key_id)
    if not data:
        return None
    fb_patch(f"{ROOT}/Keys/{key_id}", {"Banned": bool(banned)})
    data["Banned"] = bool(banned)
    return data


# --------------------------------------------------------------------------
# Remove License Key (/removekey) — owner-only, unchanged behaviour
# --------------------------------------------------------------------------

def remove_license_key(chat_id, key):
    key = (key or "").strip()
    if not key:
        send_message(
            chat_id,
            "📝 *Command format*\n`/removekey ABID_1234_5678`\n\n"
            "যে Key-টি কিনেছ, শুধু সেটিই Remove করতে পারবে।",
            MAIN_MENU_KB,
        )
        return
    data = fb_get(f"{ROOT}/Keys/{key}")
    if not data:
        send_message(chat_id, f"🔎 *Key Not Found*\n\n`{key}` নামে কোনো License Key পাওয়া যায়নি।", MAIN_MENU_KB)
        return
    if not key_owned_by_chat(data, chat_id):
        send_message(chat_id, "⛔ *Permission Denied*\n\nশুধু নিজের কেনা License Key Remove করতে পারবে।", MAIN_MENU_KB)
        return
    fb_delete(f"{ROOT}/Keys/{key}")
    send_message(chat_id, f"🗑 *Key Removed Successfully*\n\n`{key}`\n\nএই License Key Firebase থেকে Remove করা হয়েছে।", MAIN_MENU_KB)


# --------------------------------------------------------------------------
# Payment requests (manual bKash / Nagad approval)
# --------------------------------------------------------------------------

def create_payment_request(chat_id, from_user, plan_code, device_limit, custom_key, method, transaction_id):
    plan = BUY_PLANS[plan_code]
    payment_id = gen_payment_id()
    payload = {
        "ChatId": str(chat_id),
        "Username": display_name(from_user) or f"tg_{chat_id}",
        "PlanCode": plan_code,
        "PlanLabel": plan["label"],
        "Price": plan["price"],
        "DeviceLimit": device_limit,
        "KeyType": "custom" if custom_key else "auto",
        "CustomKey": custom_key or "",
        "Method": method,
        "TransactionId": transaction_id,
        "Status": "PENDING",
        "CreatedAt": utc_now().strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    fb_set(f"{ROOT}/Payments/{payment_id}", payload)
    return payment_id, payload


def get_payment(payment_id):
    return fb_get(f"{ROOT}/Payments/{payment_id}")


def mark_payment_status(payment_id, status):
    fb_patch(f"{ROOT}/Payments/{payment_id}", {"Status": status})


def notify_admin_new_payment(payment_id, payload):
    method_label = "বিকাশ (bKash)" if payload["Method"] == "bkash" else "নগদ (Nagad)"
    key_type_label = f"Custom (`{payload['CustomKey']}`)" if payload["CustomKey"] else "Auto Generate"
    send_message(
        ADMIN_CHAT_ID,
        "🔔 *NEW PAYMENT REQUEST*\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        f"👤 *User:* {payload['Username']} (`{payload['ChatId']}`)\n"
        f"⏳ *Plan:* {payload['PlanLabel']}\n"
        f"💰 *Amount:* ৳{payload['Price']}\n"
        f"📱 *Device Limit:* `{payload['DeviceLimit']}`\n"
        f"🔑 *Key Type:* {key_type_label}\n"
        f"💳 *Method:* {method_label}\n"
        f"🧾 *Transaction ID:* `{payload['TransactionId']}`\n\n"
        f"🆔 *Payment ID:* `{payment_id}`\n\n"
        "নিচের বাটন দিয়ে Approve অথবা Reject করো।",
        admin_approval_kb(payment_id),
    )


# --------------------------------------------------------------------------
# /start, /help messages
# --------------------------------------------------------------------------

def plans_text_block():
    lines = []
    for plan in BUY_PLANS.values():
        lines.append(f"• {plan['label']} — ৳{plan['price']}")
    return "\n".join(lines)


START_MESSAGE = (
    f"👋 *Welcome to {BOT_BRAND}*\n"
    "━━━━━━━━━━━━━━━━━━━━\n\n"
    "এই বট এখন *সবার জন্য উন্মুক্ত* — কোনো Referral Key লাগবে না! 🎉\n\n"
    "🛒 *Buy Key* বাটনে চাপ দিয়ে তোমার পছন্দের মেয়াদের License Key কিনতে পারো:\n"
    f"{plans_text_block()}\n\n"
    "💰 ওয়ালেটে ব্যালেন্স থাকলে সাথে সাথে Key পেয়ে যাবে।\n"
    "ব্যালেন্স না থাকলে বিকাশ/নগদে পেমেন্ট করে Transaction ID দিলেই "
    "Admin অনুমোদনের পর ব্যালেন্স যোগ হয়ে যাবে।\n\n"
    f"👨‍💻 *Support Admin:* [{ADMIN_USERNAME}](https://t.me/{ADMIN_USERNAME.lstrip('@')})\n"
    f"🌐 *Official Community:* [Join our Telegram Group]({GROUP_LINK})\n\n"
    "নিচের Main Menu থেকে শুরু করো 👇"
)

HELP_MESSAGE = (
    "ℹ️ *HELP & COMMANDS*\n"
    "━━━━━━━━━━━━━━━━━━━━\n\n"
    "🛒 *Buy Key* — নতুন License Key কিনো (Auto অথবা Custom Name, যেকোনো মেয়াদ)।\n\n"
    "💰 *Balance* — তোমার ওয়ালেট ব্যালেন্স দেখো।\n\n"
    "🗂 *My Keys* — নিজের কেনা Key এবং Device usage দেখো।\n\n"
    "🔒 *Ban / Unban* — নিজের Key সাময়িকভাবে Block বা আবার চালু করো।\n\n"
    "🗑 *Delete* — নিজের Key স্থায়ীভাবে Remove করো।\n\n"
    "📌 *Available commands*\n"
    "`/start` — Bot শুরু বা পুনরায় চালু\n"
    "`/help` — এই Help মেসেজ\n"
    "`/cancel` — চলমান Buy Key প্রক্রিয়া বাতিল\n"
    "`/balance` — ওয়ালেট ব্যালেন্স দেখো\n"
    "`/removekey KEY_NAME` — নিজের Key Remove\n\n"
    "━━━━━━━━━━━━━━━━━━━━\n"
    "🔐 তোমার কেনা Key অন্য Telegram account দেখতে বা পরিবর্তন করতে পারবে না।"
)


# --------------------------------------------------------------------------
# Message handler
# --------------------------------------------------------------------------

def handle_message(message):
    chat_id = message["chat"]["id"]
    text = (message.get("text") or "").strip()

    command = text.split(maxsplit=1)[0].split("@", 1)[0].lower() if text.startswith("/") else ""

    # ------------------------------------------------------
    # /start — always open, no activation needed
    # ------------------------------------------------------

    if command == "/start":
        send_message(chat_id, START_MESSAGE, MAIN_MENU_KB)
        return

    # ------------------------------------------------------
    # /help
    # ------------------------------------------------------

    if command == "/help" or text.lower() in ("ℹ️ help & commands", "help"):
        send_message(chat_id, HELP_MESSAGE, MAIN_MENU_KB)
        return

    # ------------------------------------------------------
    # /cancel
    # ------------------------------------------------------

    if command == "/cancel":
        clear_pending(chat_id)
        send_message(
            chat_id,
            "↩️ *Operation Cancelled*\n\nচলমান Buy Key প্রক্রিয়া বাতিল করা হয়েছে। "
            "চাইলে Main Menu থেকে আবার শুরু করতে পারো।",
            MAIN_MENU_KB,
        )
        return

    # ------------------------------------------------------
    # /balance
    # ------------------------------------------------------

    if command == "/balance" or text in ("💰 Balance", "Balance"):
        balance = get_balance(chat_id)
        send_message(
            chat_id,
            "💰 *YOUR WALLET BALANCE*\n"
            "━━━━━━━━━━━━━━━━━━━━\n\n"
            f"ব্যালেন্স: `৳{balance}`\n\n"
            "Balance কম থাকলে 🛒 *Buy Key* চাপ দিয়ে বিকাশ/নগদে Top-up করতে পারো।",
            MAIN_MENU_KB,
        )
        return

    # ------------------------------------------------------
    # /removekey
    # ------------------------------------------------------

    if command == "/removekey":
        parts = text.split(maxsplit=1)
        remove_license_key(chat_id, parts[1] if len(parts) > 1 else "")
        return

    # ------------------------------------------------------
    # Pending wizard state
    # ------------------------------------------------------

    pending = get_pending(chat_id)
    pending_type = pending.get("Type")

    # --------------------------------------------------
    # Step: custom key name (Buy Key -> Custom Name)
    # --------------------------------------------------

    if pending_type == "awaiting_custom_key":
        custom_key = text.strip()

        if not valid_custom_key(custom_key):
            send_message(
                chat_id,
                "⚠️ *CUSTOM KEY NAME INVALID*\n\n"
                "শুধু English letter, number, hyphen (`-`) এবং underscore (`_`) ব্যবহার করো।\n"
                "📏 Length: *3–40 characters*\n\n"
                "একটি নতুন Key Name পাঠাও।",
            )
            return

        if fb_get(f"{ROOT}/Keys/{custom_key}"):
            send_message(
                chat_id,
                "⚠️ *THIS KEY NAME IS ALREADY TAKEN*\n\n"
                "এই নামে আগে থেকেই একটি License Key আছে।\n"
                "অন্য একটি unique নাম পাঠাও।",
            )
            return

        set_pending(
            chat_id,
            {
                "Type": "awaiting_devices",
                "PlanCode": pending.get("PlanCode"),
                "CustomKey": custom_key,
            },
        )

        send_message(
            chat_id,
            "✅ *CUSTOM KEY NAME ACCEPTED*\n"
            "━━━━━━━━━━━━━━━━━━━━\n\n"
            f"🔑 *Key Name:* `{custom_key}`\n\n"
            "📱 *DEVICE LIMIT*\n"
            "এই License Key সর্বোচ্চ কতটি device-এ ব্যবহার করা যাবে?\n\n"
            "একটি সংখ্যা পাঠাও। উদাহরণ: `1`, `2`, `5`\n"
            "সর্বোচ্চ limit: `100` devices.",
        )
        return

    # --------------------------------------------------
    # Step: device limit -> show confirmation + price
    # --------------------------------------------------

    if pending_type == "awaiting_devices":
        if not text.isdigit() or int(text) < 1:
            send_message(
                chat_id,
                "⚠️ *INVALID DEVICE LIMIT*\n\n"
                "১ থেকে ১০০-এর মধ্যে একটি পূর্ণসংখ্যা পাঠাও।\n"
                "উদাহরণ: `1`, `3`, `10`.",
            )
            return

        device_limit = min(int(text), 100)
        plan_code = pending.get("PlanCode")
        custom_key = pending.get("CustomKey")

        if plan_code not in BUY_PLANS:
            clear_pending(chat_id)
            send_message(
                chat_id,
                "⚠️ *BUY SESSION EXPIRED*\n\n"
                "এই ধাপের তথ্য পাওয়া যায়নি। Main Menu থেকে আবার Buy Key শুরু করো।",
                MAIN_MENU_KB,
            )
            return

        plan = BUY_PLANS[plan_code]

        set_pending(
            chat_id,
            {
                "Type": "awaiting_confirm",
                "PlanCode": plan_code,
                "CustomKey": custom_key,
                "DeviceLimit": device_limit,
            },
        )

        key_type_line = f"✍️ Custom Name — `{custom_key}`" if custom_key else "⚡ Auto Generate"

        send_message(
            chat_id,
            "🧾 *CONFIRM YOUR ORDER*\n"
            "━━━━━━━━━━━━━━━━━━━━\n\n"
            f"🔑 *Key Type:* {key_type_line}\n"
            f"⏳ *Duration:* {plan['label']}\n"
            f"📱 *Device Limit:* `{device_limit}`\n"
            f"💰 *Price:* `৳{plan['price']}`\n\n"
            "কনফার্ম করলে আগে ওয়ালেট ব্যালেন্স চেক হবে — ব্যালেন্স যথেষ্ট থাকলে "
            "সাথে সাথে Key পেয়ে যাবে, না থাকলে Payment অপশন দেখানো হবে।",
            confirm_purchase_kb(),
        )
        return

    # --------------------------------------------------
    # Step: transaction ID after choosing bKash/Nagad
    # --------------------------------------------------

    if pending_type == "awaiting_transaction_id":
        transaction_id = text.strip()

        if len(transaction_id) < 4 or len(transaction_id) > 40:
            send_message(
                chat_id,
                "⚠️ *INVALID TRANSACTION ID*\n\n"
                "সঠিক Transaction ID পাঠাও (৪–৪০ characters)।",
            )
            return

        plan_code = pending.get("PlanCode")
        if plan_code not in BUY_PLANS:
            clear_pending(chat_id)
            send_message(
                chat_id,
                "⚠️ *BUY SESSION EXPIRED*\n\nMain Menu থেকে আবার Buy Key শুরু করো।",
                MAIN_MENU_KB,
            )
            return

        payment_id, payload = create_payment_request(
            chat_id,
            message.get("from"),
            plan_code,
            pending.get("DeviceLimit"),
            pending.get("CustomKey"),
            pending.get("Method"),
            transaction_id,
        )

        clear_pending(chat_id)

        try:
            notify_admin_new_payment(payment_id, payload)
        except Exception as exc:
            print(f"[payment] Could not notify admin: {exc}")

        send_message(
            chat_id,
            "📨 *REQUEST SENT TO ADMIN*\n"
            "━━━━━━━━━━━━━━━━━━━━\n\n"
            f"🆔 *Payment ID:* `{payment_id}`\n"
            f"💰 *Amount:* `৳{payload['Price']}`\n"
            f"🧾 *Transaction ID:* `{transaction_id}`\n\n"
            "Admin অনুমোদন করলেই তোমার ওয়ালেটে ব্যালেন্স যোগ হয়ে যাবে। "
            "তারপর 🛒 *Buy Key* চেপে যেকোনো সময় কিনে নিতে পারবে।",
            MAIN_MENU_KB,
        )
        return

    # ------------------------------------------------------
    # Main menu
    # ------------------------------------------------------

    if text in ("🛒 Buy Key", "Buy Key"):
        send_message(
            chat_id,
            "🔑 *BUY A LICENSE KEY*\n"
            "━━━━━━━━━━━━━━━━━━━━\n\n"
            "কোন ধরনের License Key নিতে চাও?\n\n"
            "⚡ *Auto Generate* — বট নিজে unique Key তৈরি করবে।\n"
            "✍️ *Custom Name* — নিজের পছন্দমতো Key Name দিতে পারবে।",
            key_type_inline_kb(),
        )
        return

    if text in ("🗂 My Keys", "Keys List"):
        send_owned_keys_list(chat_id)
        return

    send_message(
        chat_id,
        "🤔 *I couldn't recognize that option.*\n\n"
        "নিচের Main Menu button ব্যবহার করো অথবা `/help` পাঠাও।",
        MAIN_MENU_KB,
    )


# --------------------------------------------------------------------------
# Callback handler
# --------------------------------------------------------------------------

def handle_callback(callback):
    chat_id = callback["message"]["chat"]["id"]
    message_id = callback["message"]["message_id"]
    data = callback.get("data", "")
    callback_id = callback["id"]
    from_user = callback.get("from")

    # ------------------------------------------------------
    # Owned key: Delete
    # ------------------------------------------------------

    if data.startswith("own_delete:"):
        key_id = data.split(":", 1)[1]
        if owner_delete_key(chat_id, key_id):
            edit_message(
                chat_id,
                message_id,
                f"🗑 *LICENSE KEY DELETED*\n"
                "━━━━━━━━━━━━━━━━━━━━\n\n"
                f"🔑 `{key_id}`\n\n"
                "Key-টি স্থায়ীভাবে Remove করা হয়েছে। এই কাজটি Undo করা যাবে না।",
            )
            answer_callback(callback_id, "Key deleted.")
        else:
            answer_callback(callback_id, "⛔ Permission denied অথবা Key পাওয়া যায়নি।", True)
        return

    # ------------------------------------------------------
    # Owned key: Ban / Unban
    # ------------------------------------------------------

    if data.startswith("own_ban:") or data.startswith("own_unban:"):
        banned = data.startswith("own_ban:")
        key_id = data.split(":", 1)[1]
        updated = owner_toggle_ban(chat_id, key_id, banned)

        if not updated:
            answer_callback(callback_id, "⛔ Permission denied অথবা Key পাওয়া যায়নি।", True)
            return

        status = get_key_status(updated)
        used = get_used_device_count(updated)
        limit = updated.get("DeviceLimit", 0)

        edit_message(
            chat_id,
            message_id,
            "🔄 *LICENSE KEY UPDATED*\n"
            "━━━━━━━━━━━━━━━━━━━━\n\n"
            f"🔑 *Key:* `{key_id}`\n"
            f"📱 *Devices:* `{used}/{limit}`\n"
            f"📊 *Status:* `{status}`",
            owned_action_kb(key_id, banned),
        )
        answer_callback(callback_id, "🔒 Key successfully banned." if banned else "🔓 Key successfully unbanned.")
        return

    # ------------------------------------------------------
    # Buy Key: choose Key Type
    # ------------------------------------------------------

    if data.startswith("type:"):
        key_type = data.split(":", 1)[1]

        if key_type == "manual":
            set_pending(chat_id, {"Type": "buy_awaiting_manual_duration"})
            edit_message(
                chat_id,
                message_id,
                "⚡ *AUTO KEY SELECTED*\n"
                "━━━━━━━━━━━━━━━━━━━━\n\n"
                "কত দিনের জন্য License Key কিনতে চাও? নিচ থেকে মেয়াদ ও দাম দেখে বেছে নাও:",
                buy_plan_inline_kb(),
            )
            answer_callback(callback_id, "Auto Generate selected")
            return

        if key_type == "name":
            set_pending(chat_id, {"Type": "buy_awaiting_name_duration"})
            edit_message(
                chat_id,
                message_id,
                "✍️ *CUSTOM NAME KEY SELECTED*\n"
                "━━━━━━━━━━━━━━━━━━━━\n\n"
                "প্রথমে মেয়াদ ও দাম বেছে নাও। এরপর নিজের Key Name দিতে পারবে:",
                buy_plan_inline_kb(),
            )
            answer_callback(callback_id, "Custom Name selected")
            return

        answer_callback(callback_id, "Unknown option.")
        return

    # ------------------------------------------------------
    # Buy Key: choose duration/price
    # ------------------------------------------------------

    if data.startswith("buydur:"):
        pending = get_pending(chat_id)
        pending_type = pending.get("Type")
        code = data.split(":", 1)[1]

        if code not in BUY_PLANS:
            answer_callback(callback_id, "⚠️ এই Plan আর পাওয়া যায়নি। আবার নির্বাচন করো।")
            return

        plan = BUY_PLANS[code]

        if pending_type == "buy_awaiting_manual_duration":
            set_pending(chat_id, {"Type": "awaiting_devices", "PlanCode": code})
            edit_message(
                chat_id,
                message_id,
                f"⏳ *SELECTED PLAN:* {plan['label']} — ৳{plan['price']}\n"
                "━━━━━━━━━━━━━━━━━━━━\n\n"
                "📱 *DEVICE LIMIT*\n"
                "এই License Key কতটি device support করবে?\n\n"
                "একটি সংখ্যা পাঠাও। উদাহরণ: `1`, `2`, `5`\n"
                "সর্বোচ্চ: `100` devices.",
            )
            answer_callback(callback_id, f"{plan['label']} selected")
            return

        if pending_type == "buy_awaiting_name_duration":
            set_pending(chat_id, {"Type": "awaiting_custom_key", "PlanCode": code})
            edit_message(
                chat_id,
                message_id,
                f"⏳ *SELECTED PLAN:* {plan['label']} — ৳{plan['price']}\n"
                "━━━━━━━━━━━━━━━━━━━━\n\n"
                "✍️ *CHOOSE YOUR KEY NAME*\n"
                "একটি unique নাম পাঠাও।\n\n"
                "*Examples:*\n"
                "`AKASHVIP`  •  `AKASH-7D`  •  `VIP_2026`\n\n"
                "শুধু letter, number, `-` ও `_` ব্যবহার করা যাবে (৩–৪০ অক্ষর)।",
            )
            answer_callback(callback_id, f"{plan['label']} selected")
            return

        answer_callback(callback_id, "এই creation step আর active নেই। Main Menu থেকে নতুন করে শুরু করো।", True)
        return

    # ------------------------------------------------------
    # Buy Key: confirm / cancel
    # ------------------------------------------------------

    if data == "buycancel":
        clear_pending(chat_id)
        edit_message(chat_id, message_id, "❌ *ORDER CANCELLED*\n\nতোমার Buy Key অনুরোধ বাতিল করা হয়েছে।")
        answer_callback(callback_id, "Cancelled.")
        return

    if data == "buyconfirm":
        pending = get_pending(chat_id)

        if pending.get("Type") != "awaiting_confirm":
            answer_callback(callback_id, "⚠️ এই অর্ডার আর active নেই। Main Menu থেকে আবার শুরু করো।", True)
            return

        plan_code = pending.get("PlanCode")
        custom_key = pending.get("CustomKey")
        device_limit = pending.get("DeviceLimit")

        if plan_code not in BUY_PLANS:
            clear_pending(chat_id)
            answer_callback(callback_id, "⚠️ Plan পাওয়া যায়নি।", True)
            return

        plan = BUY_PLANS[plan_code]
        price = plan["price"]
        balance = get_balance(chat_id)

        # ------------------------------------------------
        # Enough balance -> create the key immediately
        # ------------------------------------------------

        if balance >= price:
            try:
                key_id, label, expires_at = create_license(
                    chat_id, from_user, plan_code, device_limit, custom_key
                )
            except ValueError as e:
                if str(e) == "KEY_ALREADY_EXISTS":
                    answer_callback(callback_id, "⚠️ এই Key Name আগে থেকেই আছে। Main Menu থেকে আবার শুরু করো।", True)
                    clear_pending(chat_id)
                    return
                raise

            deduct_balance(chat_id, price)
            clear_pending(chat_id)

            expiry_line = "Lifetime ♾️" if plan_code == "lifetime" else expires_at.strftime("%Y-%m-%d %H:%M UTC")

            edit_message(
                chat_id,
                message_id,
                "🎉 *LICENSE KEY PURCHASED*\n"
                "━━━━━━━━━━━━━━━━━━━━\n\n"
                f"🔑 *Your License Key*\n`{key_id}`\n\n"
                f"⏳ *Validity:* {label}\n"
                f"📅 *Expires:* `{expiry_line}`\n"
                f"📱 *Device Limit:* `{device_limit}`\n"
                f"💰 *Paid from wallet:* `৳{price}` (remaining: `৳{balance - price}`)\n"
                "🟢 *Status:* `ACTIVE`\n\n"
                "━━━━━━━━━━━━━━━━━━━━\n"
                "💡 Key-টি কপি করে নিরাপদ জায়গায় সংরক্ষণ করো।",
            )
            answer_callback(callback_id, "✅ Purchased!")
            return

        # ------------------------------------------------
        # Not enough balance -> ask for payment method
        # ------------------------------------------------

        set_pending(
            chat_id,
            {
                "Type": "awaiting_payment_method",
                "PlanCode": plan_code,
                "CustomKey": custom_key,
                "DeviceLimit": device_limit,
            },
        )

        edit_message(
            chat_id,
            message_id,
            "💳 *INSUFFICIENT BALANCE*\n"
            "━━━━━━━━━━━━━━━━━━━━\n\n"
            f"তোমার ওয়ালেট ব্যালেন্স: `৳{balance}`\n"
            f"প্রয়োজন: `৳{price}`\n\n"
            "পেমেন্টের মাধ্যম বেছে নাও:",
            payment_method_kb(),
        )
        answer_callback(callback_id, "Choose a payment method")
        return

    # ------------------------------------------------------
    # Buy Key: payment method chosen
    # ------------------------------------------------------

    if data.startswith("paymethod:"):
        pending = get_pending(chat_id)

        if pending.get("Type") != "awaiting_payment_method":
            answer_callback(callback_id, "⚠️ এই অর্ডার আর active নেই। Main Menu থেকে আবার শুরু করো।", True)
            return

        method = data.split(":", 1)[1]  # "bkash" or "nagad"
        plan_code = pending.get("PlanCode")
        plan = BUY_PLANS.get(plan_code, {})
        number = BKASH_NUMBER if method == "bkash" else NAGAD_NUMBER
        method_label = "বিকাশ (bKash)" if method == "bkash" else "নগদ (Nagad)"

        pending["Method"] = method
        pending["Type"] = "awaiting_transaction_id"
        set_pending(chat_id, pending)

        edit_message(
            chat_id,
            message_id,
            f"📲 *PAY VIA {method_label}*\n"
            "━━━━━━━━━━━━━━━━━━━━\n\n"
            f"💰 *Amount:* `৳{plan.get('price', '')}`\n"
            f"📞 *Send Money to:* `{number}`\n\n"
            "পেমেন্ট সম্পন্ন করার পর, যে Transaction ID পেয়েছ সেটি এখানে পাঠাও।",
        )
        answer_callback(callback_id, f"{method_label} selected")
        return

    # ------------------------------------------------------
    # Admin: Approve / Reject a payment
    # ------------------------------------------------------

    if data.startswith("payapprove:") or data.startswith("payreject:"):
        if str(chat_id) != str(ADMIN_CHAT_ID):
            answer_callback(callback_id, "⛔ শুধুমাত্র Admin এই অ্যাকশন নিতে পারবে।", True)
            return

        approve = data.startswith("payapprove:")
        payment_id = data.split(":", 1)[1]
        payment = get_payment(payment_id)

        if not payment:
            answer_callback(callback_id, "⚠️ Payment record পাওয়া যায়নি।", True)
            return

        if payment.get("Status") != "PENDING":
            answer_callback(callback_id, f"ℹ️ ইতিমধ্যে processed: {payment.get('Status')}", True)
            return

        user_chat_id = payment.get("ChatId")
        price = payment.get("Price", 0)

        if approve:
            mark_payment_status(payment_id, "APPROVED")
            new_balance = add_balance(user_chat_id, price)

            send_message(
                user_chat_id,
                "✅ *PAYMENT APPROVED*\n"
                "━━━━━━━━━━━━━━━━━━━━\n\n"
                f"তোমার Payment (`{payment_id}`) Admin অনুমোদন করেছে।\n"
                f"💰 *Added:* `৳{price}`\n"
                f"💰 *New Balance:* `৳{new_balance}`\n\n"
                "এখন 🛒 *Buy Key* চেপে যেকোনো সময় কিনে নিতে পারবে।",
                MAIN_MENU_KB,
            )

            edit_message(
                chat_id,
                message_id,
                f"✅ *APPROVED* — Payment `{payment_id}`\n\n"
                f"👤 User: {payment.get('Username')} (`{user_chat_id}`)\n"
                f"💰 ৳{price} added to wallet.",
            )
            answer_callback(callback_id, "Approved.")
        else:
            mark_payment_status(payment_id, "REJECTED")

            send_message(
                user_chat_id,
                "❌ *PAYMENT REJECTED*\n"
                "━━━━━━━━━━━━━━━━━━━━\n\n"
                f"তোমার Payment (`{payment_id}`) Admin গ্রহণ করেনি।\n"
                "সঠিক তথ্য দিয়ে আবার চেষ্টা করো অথবা Support Admin-এর সঙ্গে যোগাযোগ করো।\n\n"
                f"👨‍💻 {ADMIN_USERNAME}",
                MAIN_MENU_KB,
            )

            edit_message(
                chat_id,
                message_id,
                f"❌ *REJECTED* — Payment `{payment_id}`\n\n"
                f"👤 User: {payment.get('Username')} (`{user_chat_id}`)",
            )
            answer_callback(callback_id, "Rejected.")

        return

    # ------------------------------------------------------
    # Unknown callback
    # ------------------------------------------------------

    answer_callback(callback_id)


# --------------------------------------------------------------------------
# Local health helper (not an HTTP endpoint; no web server is started)
# --------------------------------------------------------------------------

def health():
    return "Bot is running.", 200


# --------------------------------------------------------------------------
# Telegram Long Polling — Webhook / Flask completely removed
# --------------------------------------------------------------------------

def telegram_get_updates(offset=None):
    """Fetch pending Telegram updates using the official getUpdates method."""
    params = {
        "timeout": POLLING_TIMEOUT,
        "allowed_updates": json.dumps(["message", "callback_query"]),
    }
    if offset is not None:
        params["offset"] = offset

    response = requests.get(
        f"{TELEGRAM_API}/getUpdates",
        params=params,
        timeout=REQUEST_TIMEOUT,
    )
    response.raise_for_status()

    payload = response.json()
    if not payload.get("ok"):
        raise RuntimeError(payload.get("description", "Telegram getUpdates failed"))

    return payload.get("result", [])


def start_polling():
    """Start the bot directly; the hosting platform only needs to run this file."""
    if not BOT_TOKEN or BOT_TOKEN in ("PASTE_YOUR_TELEGRAM_BOT_TOKEN_HERE", "YOUR_BOT_TOKEN"):
        raise RuntimeError(
            "BOT_TOKEN is not set. Open bot_polling.py and replace the BOT_TOKEN value "
            "with the token from @BotFather."
        )

    if ADMIN_CHAT_ID == 123456789:
        print(
            "[startup] WARNING: ADMIN_CHAT_ID is still the placeholder value. "
            "Payment approval requests will NOT reach you until you set your real "
            "numeric Telegram chat id in the Configuration section."
        )

    me = tg_call("getMe", {})
    if not me.get("ok"):
        raise RuntimeError(
            "Telegram bot authentication failed. Check BOT_TOKEN in the Configuration section."
        )

    bot_user = me.get("result", {}).get("username", "unknown")
    print(f"[startup] @{bot_user} connected successfully.")
    print("[startup] Firebase configuration loaded; Firebase will be checked when a database operation is requested.")

    deleted = tg_call("deleteWebhook", {"drop_pending_updates": False})
    if not deleted.get("ok"):
        raise RuntimeError(
            "Could not disable the previous webhook: "
            + str(deleted.get("description", "Telegram API error"))
        )

    print("[startup] Webhook disabled. Long polling is now active.")
    print("[startup] Waiting for Telegram messages…")

    offset = None

    while True:
        try:
            updates = telegram_get_updates(offset)

            for update in updates:
                update_id = update.get("update_id")

                try:
                    if "message" in update:
                        handle_message(update["message"])
                    elif "callback_query" in update:
                        handle_callback(update["callback_query"])
                except Exception as exc:
                    print(f"[update] Error processing update {update_id}: {type(exc).__name__}: {exc}")
                    try:
                        if "message" in update:
                            failed_chat_id = update["message"].get("chat", {}).get("id")
                            if failed_chat_id is not None:
                                send_message(
                                    failed_chat_id,
                                    "⚠️ *SERVER / FIREBASE ERROR*\n\n"
                                    "এই কাজটি সম্পন্ন করা যায়নি। Hosting log-এ `[update]` বা `[firebase]` error দেখো।\n"
                                    "Admin-এর Firebase Email, Password ও Database Rules পরীক্ষা করা প্রয়োজন।",
                                )
                        elif "callback_query" in update:
                            answer_callback(
                                update["callback_query"].get("id", ""),
                                "Server/Firebase error. Admin should check hosting logs.",
                                True,
                            )
                    except Exception as notify_exc:
                        print(f"[notify] Could not send error notice: {notify_exc}")

                if update_id is not None:
                    offset = update_id + 1

        except KeyboardInterrupt:
            print("[shutdown] Polling stopped by the hosting process.")
            break
        except requests.RequestException as exc:
            print(f"[polling] Network error: {exc}. Reconnecting in {RETRY_DELAY}s…")
            time.sleep(RETRY_DELAY)
        except Exception as exc:
            print(f"[polling] Unexpected error: {exc}. Retrying in {RETRY_DELAY}s…")
            time.sleep(RETRY_DELAY)


# --------------------------------------------------------------------------
# Start bot process
# --------------------------------------------------------------------------

if __name__ == "__main__":
    start_polling()
