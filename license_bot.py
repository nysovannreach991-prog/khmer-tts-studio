"""🤖 Telegram bot លក់ License ដោយស្វ័យប្រវត្តិ — ឧបករណ៍ម្ចាស់ (រត់លើកុំព្យូទ័រ Admin · មិនផ្ញើទៅអតិថិជន)។

របៀបដំណើរការ
  1. អតិថិជន chat ជាមួយ bot → ជ្រើសកញ្ចប់ → ផ្ញើ Machine Code (ពីផ្ទាំង License ក្នុងកម្មវិធី)
  2. bot ប្រាប់ចំនួនទឹកប្រាក់ "ពិសេស" (ឧ. $10.03 — សេនជាលេខសម្គាល់ order) + link បង់ប្រាក់ ABA
  3. អតិថិជនបង់ → bot របស់ ABA (PayWay) ប្រកាសក្នុង Telegram group របស់ម្ចាស់
  4. bot នេះអានសារនោះ → ទឹកប្រាក់ត្រូវនឹង order → បង្កើត License (ចុះហត្ថលេខាដោយ private.key លើកុំព្យូទ័រនេះ)
     → ផ្ញើ key ទៅអតិថិជន + កត់ក្នុង issued.json (ឃើញក្នុង license_admin)

តម្រូវការ (BotFather): bot នេះត្រូវ • បើក Bot-to-Bot Communication Mode • បិទ Group Privacy
                        • ជា Admin ក្នុង group ដែល bot ABA ប្រកាស  (បើមិនដូច្នេះ Telegram មិនផ្ញើសាររបស់ bot ផ្សេងមកទេ)

ការកំណត់: %APPDATA%\\AITeam1\\license_bot.json (token · កញ្ចប់ · link បង់ប្រាក់) — មិននៅក្នុង repo
    python license_bot.py --init      បង្កើតឯកសារការកំណត់គំរូ
    python license_bot.py --check     សាក token + បង្ហាញស្ថានភាព
    python license_bot.py             រត់ bot (ទុកឱ្យបើក)
    python license_bot.py --parse "សារ ABA"   សាកអានសារ notification

🎟 Coupon (Admin វាយក្នុង group ឬ chat ផ្ទាល់ជាមួយ bot):
    /coupon VIP10 1m 10        កញ្ចប់ 1 ខែ តម្លៃពិសេស $10 (ប្រើបាន 1 ដង)
    /coupon FRIEND 20%         បញ្ចុះ 20% គ្រប់កញ្ចប់ (1 ដង)
    /coupon TEAM 3m 45 x5      ប្រើបាន 5 ដង   ·   តម្លៃ 0 = ឥតគិតថ្លៃ (ចេញ key ភ្លាម)
    /coupons                   បញ្ជី coupon   ·   /delcoupon VIP10   លុប
"""
import datetime
import json
import os
import random
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

import licensing as lic

CONFIG_FILE = os.path.join(lic.DATA_DIR, "license_bot.json")
STATE_FILE = os.path.join(lic.DATA_DIR, "license_bot_state.json")
ISSUED_FILE = os.path.join(lic.DATA_DIR, "issued.json")
LOG_FILE = os.path.join(lic.DATA_DIR, "license_bot.log")
API = "https://api.telegram.org/bot{token}/{method}"

TEMPLATE = {
    "token": "",                      # ពី @BotFather
    "group_id": 0,                    # 0 = ចងចាំ group ដំបូងដែល Admin វាយ /here
    "admin_ids": [],                  # Telegram user id របស់ Admin (ទទេ = អ្នកវាយ /here ដំបូង)
    "aba_bot": "",                    # (ស្រេចចិត្ត) username របស់ bot ABA — ដាក់ដើម្បីទទួលតែពី bot នោះ
    "pay_link": "",                   # ឧ. https://link.payway.com.kh/ABAPAY...
    "admin_contact": "",              # link Telegram របស់ Admin (បង្ហាញឱ្យអតិថិជនពេលត្រូវការជំនួយ)
    "unique_cents": "auto",           # "auto" = តម្លៃគត់ បើគ្មានអ្នកផ្សេងកំពុងបង់ចំនួនដដែល · "always" = បន្ថែមសេនជានិច្ច
    "order_minutes": 30,            # order ផុតកំណត់ក្រោយប៉ុន្មាននាទី
    "plans": [                        # usd = តម្លៃ (bot បន្ថែម 0.01–0.30 ជាលេខសម្គាល់ order)
        {"id": "1m", "label": "1 ខែ", "days": 30, "usd": 20.0},
        {"id": "3m", "label": "3 ខែ", "days": 90, "usd": 60.0},
        {"id": "1y", "label": "1 ឆ្នាំ", "days": 365, "usd": 200.0},
    ],
}


def log(text):
    line = f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {text}"
    print(line, flush=True)
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def load(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def save(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


# ---------------- អានសារ notification របស់ ABA ----------------
_AMOUNT = [
    (re.compile(r"(?:USD|\$)\s*([0-9][0-9,]*(?:\.[0-9]{1,2})?)", re.I), "USD"),
    (re.compile(r"([0-9][0-9,]*(?:\.[0-9]{1,2})?)\s*(?:USD|\$)", re.I), "USD"),
    (re.compile(r"(?:KHR|៛)\s*([0-9][0-9,]*)", re.I), "KHR"),
    (re.compile(r"([0-9][0-9,]*)\s*(?:KHR|៛|រៀល)", re.I), "KHR"),
]
_TRX = re.compile(r"(?:Trx\.?\s*ID|Transaction\s*ID|Ref(?:erence)?(?:\s*No)?\.?|លេខប្រតិបត្តិការ)\s*[:#]?\s*([A-Za-z0-9\-]{5,40})", re.I)
_PAID = re.compile(r"paid|received|payment|បានទទួល|បង់|ទូទាត់", re.I)


def parse_payment(text):
    """សារ ABA → {"amount": 10.03, "currency": "USD", "trx": "…", "payer": "…"} ឬ None
    ទម្រង់ដែលស្គាល់: "$10.03 paid by SOK DARA (*1234) on Dec 05, 10:21 AM via ABA PAY at SHOP. Trx. ID: 1733…, APV: 123456." """
    text = text or ""
    if not _PAID.search(text):
        return None
    for rx, cur in _AMOUNT:
        m = rx.search(text)
        if m:
            amount = float(m.group(1).replace(",", ""))
            trx = _TRX.search(text)
            payer = re.search(r"paid by\s+(.+?)\s*(?:\(|on\s|via\s|$)", text, re.I)
            return {"amount": round(amount, 2), "currency": cur, "trx": trx.group(1) if trx else "",
                    "payer": payer.group(1).strip() if payer else ""}
    return None


# ---------------- License ----------------
def issue(name, machine_code, days):
    """បង្កើត key ដោយ private.key របស់ម្ចាស់ ហើយកត់ក្នុង issued.json (ដូច license_admin)"""
    with open(lic.PRIVATE_FILE, encoding="utf-8") as f:
        secret = bytes.fromhex(f.read().strip())
    machine = lic.parse_machine_code(machine_code)
    expires = datetime.date.today() + datetime.timedelta(days=days) if days else None
    key = lic.make_key(secret, name, machine, expires)
    info = lic.decode(key)
    issued = load(ISSUED_FILE, [])
    issued.append({"id": info["id"], "name": name, "machine": "" if machine == lic.ANY_MACHINE else lic.machine_code(machine),
                   "issued": info["issued"].isoformat(), "expires": expires.isoformat() if expires else "", "key": key})
    save(ISSUED_FILE, issued)
    return key, info


class Bot:
    def __init__(self, cfg, call=None):
        self.cfg = cfg
        self.state = load(STATE_FILE, {})
        for k, v in (("offset", 0), ("orders", {}), ("users", {}), ("trx", []), ("group_id", 0), ("admins", []), ("coupons", {})):
            self.state.setdefault(k, v)
        self._call = call or self._http

    # ---- Telegram ----
    def _http(self, method, **params):
        url = API.format(token=self.cfg["token"], method=method)
        data = json.dumps(params).encode("utf-8")
        req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=params.get("timeout", 0) + 20) as resp:
                out = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            out = json.loads(e.read().decode("utf-8", "replace") or "{}")
        if not out.get("ok"):
            raise RuntimeError(f"Telegram {method}: {out.get('description', out)}")
        return out["result"]

    def say(self, chat, text, **kw):
        try:
            return self._call("sendMessage", chat_id=chat, text=text, disable_web_page_preview=True, **kw)
        except RuntimeError as e:
            log(f"send to {chat} failed: {e}")

    # ---- helpers ----
    def contact(self):
        link = self.cfg.get("admin_contact", "")
        return f"\n\n💬 ត្រូវការជំនួយ? ទាក់ទង Admin: {link}" if link else ""

    @property
    def group(self):
        return self.cfg.get("group_id") or self.state["group_id"]

    def admins(self):
        return set(self.cfg.get("admin_ids") or []) | set(self.state["admins"])

    def plan(self, pid):
        return next((p for p in self.cfg["plans"] if p["id"] == pid), None)

    def pending(self):
        now = time.time()
        for code, o in list(self.state["orders"].items()):
            if o["status"] == "wait" and o["expires"] < now:
                o["status"] = "expired"
                self.say(o["chat"], f"⌛ Order {code} ផុតកំណត់ហើយ (មិនឃើញការបង់ប្រាក់)។ វាយ /start ដើម្បីចាប់ផ្តើមម្តងទៀត។" + self.contact())
        return {c: o for c, o in self.state["orders"].items() if o["status"] == "wait"}

    def new_order(self, chat, user, plan, machine, price=None, coupon=""):
        price = plan["usd"] if price is None else price
        busy = {o["amount"] for o in self.pending().values()}
        # "auto": តម្លៃគត់ ($20.00) បើគ្មានអ្នកផ្សេងកំពុងរង់ចាំបង់ចំនួនដដែល · មាន → បន្ថែម 0.01, 0.02 … ដើម្បីបែងចែកអ្នកបង់
        # "always": បន្ថែមសេនចៃដន្យជានិច្ច (សុវត្ថិភាពជាង បើហាងទទួលប្រាក់ចំនួនដដែលពីអ្នកដែលមិនមែនទិញ License)
        first = 1 if self.cfg.get("unique_cents", "auto") == "always" else 0
        free = [round(price + n / 100, 2) for n in range(first, 31) if round(price + n / 100, 2) not in busy]
        if first == 0:
            free = free[:1]
        if price <= 0:
            free = [0.0]
        if not free:
            return None
        for code, o in self.pending().items():  # អតិថិជនម្នាក់ = order រង់ចាំតែមួយ
            if o["chat"] == chat:
                o["status"] = "replaced"
        code = "".join(random.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(5))
        self.state["orders"][code] = {
            "chat": chat, "name": user, "plan": plan["id"], "days": plan["days"], "machine": machine,
            "amount": random.choice(free), "coupon": coupon, "created": time.time(),
            "expires": time.time() + 60 * self.cfg.get("order_minutes", 30), "status": "wait"}
        return code

    def fulfil(self, code, pay=None):
        o = self.state["orders"][code]
        key, info = issue(f"{o['name']} (TG {o['chat']})"[:48], o["machine"], o["days"])
        o.update(status="paid", key_id=info["id"], paid=time.time(), trx=(pay or {}).get("trx", ""))
        if o.get("coupon") in self.state["coupons"]:
            self.state["coupons"][o["coupon"]]["used"] += 1
        exp = info["expires"].isoformat() if info["expires"] else "♾"
        self.say(o["chat"], ("✅ បានទទួលប្រាក់ហើយ អរគុណ!" if o["amount"] > 0 else "🎁 Coupon ឥតគិតថ្លៃ — អរគុណ!") + "\n\n🔑 License របស់អ្នក (ចុចលើវាដើម្បី Copy):")
        self.say(o["chat"], f"<code>{key}</code>", parse_mode="HTML")
        self.say(o["chat"], f"📌 ប្រើបានដល់: {exp}\nបើកកម្មវិធី → ផ្ទាំង License → Paste key នេះ → ចុច Activate។" + self.contact())
        if self.group:
            self.say(self.group, f"✅ ចេញ License {info['id']} ឱ្យ {o['name']} · {o['plan']} · ${o['amount']:.2f} · ដល់ {exp}"
                     + (f" · 🎟 {o['coupon']}" if o.get("coupon") else ""))
        log(f"issued {info['id']} order {code} {o['name']} {o['plan']} ${o['amount']:.2f}")
        return key

    # ---- 🎟 coupon ----
    def coupon_left(self, code):
        """ចំនួនដងដែល coupon នៅប្រើបាន (រាប់ទាំង order ដែលកំពុងរង់ចាំបង់)"""
        c = self.state["coupons"].get(code)
        if not c:
            return 0
        held = sum(1 for o in self.pending().values() if o.get("coupon") == code)
        return c["uses"] - c["used"] - held

    def price(self, plan, code=""):
        """តម្លៃកញ្ចប់បន្ទាប់ពីដាក់ coupon (គ្មាន / មិនត្រូវកញ្ចប់ → តម្លៃធម្មតា)"""
        c = self.state["coupons"].get(code or "")
        if not c or (c.get("plan") and c["plan"] != plan["id"]):
            return plan["usd"]
        if c.get("percent"):
            return round(plan["usd"] * (100 - c["percent"]) / 100, 2)
        return float(c["usd"])

    def admin_cmd(self, chat, sender, text):
        """ពាក្យបញ្ជា Admin (ក្នុង group ឬ chat ផ្ទាល់) — True បើបានដោះស្រាយ"""
        parts = text.split()
        cmd = parts[0].split("@")[0].lower() if parts and parts[0].startswith("/") else ""
        if cmd not in ("/coupon", "/coupons", "/delcoupon", "/orders", "/approve"):
            return False
        if sender.get("id") not in self.admins():  # កុំនៅស្ងៀម — ប្រាប់មូលហេតុ
            self.say(chat, "⛔ ពាក្យបញ្ជានេះសម្រាប់ Admin ប៉ុណ្ណោះ។" if self.admins() else
                     "⚠ bot មិនទាន់ស្គាល់ Admin — សូមវាយ /here ក្នុង group ABA ជាមុនសិន។")
            return True
        coupons = self.state["coupons"]
        if cmd == "/orders":
            rows = [f"{c} · {o['name']} · {o['plan']} · ${o['amount']:.2f}" + (f" · 🎟 {o['coupon']}" if o.get("coupon") else "")
                    for c, o in self.pending().items()]
            self.say(chat, "📋 Order កំពុងរង់ចាំ:\n" + "\n".join(rows) if rows else "គ្មាន order កំពុងរង់ចាំ")
        elif cmd == "/approve":
            code = (parts + [""])[1].upper()
            if code in self.pending():
                self.fulfil(code)
            else:
                self.say(chat, f"រកមិនឃើញ order {code or '?'} (វាយ /orders)")
        elif cmd == "/coupons":
            rows = []
            for k, c in coupons.items():
                what = f"-{c['percent']}%" if c.get("percent") else f"${c['usd']:.2f}"
                rows.append(f"🎟 {k} · {c.get('plan') or 'គ្រប់កញ្ចប់'} · {what} · ប្រើ {c['used']}/{c['uses']}")
            self.say(chat, "\n".join(rows) or "មិនទាន់មាន coupon — ឧ. /coupon VIP10 1m 10")
        elif cmd == "/delcoupon":
            code = (parts + [""])[1].upper()
            self.say(chat, f"🗑 បានលុប {code}" if coupons.pop(code, None) else f"រកមិនឃើញ coupon {code or '?'}")
        else:  # /coupon CODE [plan] <price | N%> [xUSES]
            args, uses, plan, percent, usd = parts[1:], 1, "", 0, None
            code = args[0].upper() if args else ""
            for a in args[1:]:
                low = a.lower()
                if re.fullmatch(r"x\d+", low):
                    uses = int(low[1:])
                elif self.plan(low):
                    plan = low
                elif re.fullmatch(r"\d+(\.\d+)?%", low):
                    percent = float(low[:-1])
                elif re.fullmatch(r"\$?\d+(\.\d+)?", low):
                    usd = float(low.lstrip("$"))
            ok = re.fullmatch(r"[A-Z0-9_-]{3,20}", code) and uses >= 1 and (
                (0 < percent <= 100 and usd is None) or (usd is not None and plan and not percent))
            if not ok:
                self.say(chat, "ទម្រង់: /coupon CODE 1m 10  (តម្លៃពិសេស $10 សម្រាប់កញ្ចប់ 1m)\n"
                               "ឬ /coupon CODE 20%  (បញ្ចុះ 20% គ្រប់កញ្ចប់) · បន្ថែម x5 = ប្រើបាន 5 ដង\n"
                               f"កញ្ចប់: {', '.join(p['id'] for p in self.cfg['plans'])}")
                return True
            coupons[code] = {"plan": plan, "percent": percent, "usd": usd, "uses": uses, "used": 0,
                             "by": sender.get("id"), "created": time.time()}
            what = f"បញ្ចុះ {percent:g}% គ្រប់កញ្ចប់" if percent else f"{self.plan(plan)['label']} = ${usd:.2f}"
            self.say(chat, f"🎟 Coupon {code} រួចរាល់ — {what} · ប្រើបាន {uses} ដង\nប្រាប់អតិថិជនឱ្យចុច \"🎟 ដាក់ Coupon Code\" ក្នុង bot ហើយវាយ {code}")
        return True

    def menu(self, chat, u, head):
        code = u.get("coupon", "")
        rows = []
        for p in self.cfg["plans"]:
            price = self.price(p, code)
            label = f"{p['label']} — ${price:.2f}" + (f"  (ធម្មតា ${p['usd']:.2f})" if price != p["usd"] else "")
            rows.append([{"text": label, "callback_data": "plan:" + p["id"]}])
        rows.append([{"text": f"🎟 Coupon: {code} ✔ (ប្តូរ)" if code else "🎟 ដាក់ Coupon Code", "callback_data": "coupon"}])
        self.say(chat, head, reply_markup={"inline_keyboard": rows})

    # ---- updates ----
    def handle(self, upd):
        msg = upd.get("message") or upd.get("channel_post")
        cb = upd.get("callback_query")
        if cb:
            return self.on_button(cb)
        if not msg:
            return
        chat, text = msg["chat"], msg.get("text") or msg.get("caption") or ""
        sender = msg.get("from") or {}
        if chat["type"] in ("group", "supergroup", "channel"):
            return self.on_group(chat["id"], sender, text)
        if chat["type"] == "private" and not sender.get("is_bot"):
            return self.on_private(chat["id"], sender, text.strip())

    def on_group(self, gid, sender, text):
        cmd = text.split("@")[0].split()[0] if text.startswith("/") else ""
        if cmd == "/here" and not sender.get("is_bot"):
            if not self.group or sender.get("id") in self.admins():
                self.state["group_id"] = gid
                if sender.get("id") not in self.state["admins"]:
                    self.state["admins"].append(sender["id"])
                return self.say(gid, "✅ Group នេះត្រូវបានកំណត់ជាកន្លែងទទួល notification របស់ ABA។\n"
                                     "បើ bot នេះជា Admin + បិទ Group Privacy + បើក Bot-to-Bot Mode → វានឹងអានសារបង់ប្រាក់ដោយស្វ័យប្រវត្តិ។")
            return
        if gid != self.group:
            return
        if not sender.get("is_bot") and self.admin_cmd(gid, sender, text):
            return
        # ទទួលយកតែសាររបស់ bot (ABA) — សមាជិក group វាយ "paid $10" ដោយដៃ មិនអាចបោកយក License បានទេ
        want = (self.cfg.get("aba_bot") or "").lstrip("@").lower()
        if not sender.get("is_bot") or (want and (sender.get("username") or "").lower() != want):
            return
        pay = parse_payment(text)
        if not pay:
            return
        if pay["trx"] and pay["trx"] in self.state["trx"]:
            return  # សារដដែល (កែ / ផ្ញើជាន់)
        if pay["trx"]:
            self.state["trx"] = (self.state["trx"] + [pay["trx"]])[-2000:]
        log(f"payment seen: {pay} from {'bot' if sender.get('is_bot') else 'user'} {sender.get('username', '')}")
        if pay["currency"] != "USD":
            return self.say(gid, f"⚠ បានទទួល {pay['amount']:,.0f} {pay['currency']} — bot ស្គាល់តែ USD · សូម /approve ដោយដៃ")
        match = [c for c, o in self.pending().items() if abs(o["amount"] - pay["amount"]) < 0.005]
        if len(match) == 1:
            return self.fulfil(match[0], pay)
        self.say(gid, f"⚠ បានទទួល ${pay['amount']:.2f}" + (f" ពី {pay['payer']}" if pay["payer"] else "") +
                 " តែមិនត្រូវនឹង order ណាទេ — វាយ /orders រួច /approve <កូដ> បើជាអតិថិជន License")

    def on_private(self, chat, sender, text):
        u = self.state["users"].setdefault(str(chat), {})
        name = " ".join(x for x in (sender.get("first_name"), sender.get("last_name")) if x) or sender.get("username") or str(chat)
        if self.admin_cmd(chat, sender, text):
            return
        if text.startswith("/start") or text.startswith("/buy") or not u.get("step"):
            u.clear()
            u["step"] = "plan"
            return self.menu(chat, u, "សួស្តី! 👋 នេះជា bot ទិញ License កម្មវិធី Mr.Reach Dubber Ultimate។\n\nសូមជ្រើសកញ្ចប់:")
        if u.get("step") == "coupon":
            code = text.upper().strip()
            u["step"] = "plan"
            if self.coupon_left(code) <= 0:
                u.pop("coupon", None)
                return self.menu(chat, u, f"❌ Coupon \"{code[:20]}\" មិនត្រឹមត្រូវ ឬប្រើអស់ហើយ។\n\nសូមជ្រើសកញ្ចប់:")
            u["coupon"] = code
            return self.menu(chat, u, f"🎟 Coupon {code} ប្រើបាន ✔ — តម្លៃពិសេសបង្ហាញខាងក្រោម។\n\nសូមជ្រើសកញ្ចប់:")
        if u.get("step") == "machine":
            try:
                raw = lic.parse_machine_code(text)
                if raw == lic.ANY_MACHINE:
                    raise lic.LicenseError("ទទេ")
            except lic.LicenseError:
                return self.say(chat, "❌ Machine Code មិនត្រឹមត្រូវ។\nបើកកម្មវិធី → ផ្ទាំង License → Copy \"Machine Code\" (ឧ. K4ZQM-2XH7A) មក Paste ទីនេះ។")
            plan = self.plan(u["plan"])
            coupon = u.get("coupon", "")
            if coupon and (self.coupon_left(coupon) <= 0 or self.price(plan, coupon) == plan["usd"]):
                coupon = ""  # ប្រើអស់ហើយ ឬមិនមែនសម្រាប់កញ្ចប់នេះ → តម្លៃធម្មតា
            code = self.new_order(chat, name, plan, lic.machine_code(raw), self.price(plan, coupon), coupon)
            if code and self.state["orders"][code]["amount"] <= 0:  # coupon ឥតគិតថ្លៃ → ចេញ key ភ្លាម
                u["step"] = "pay"
                return self.fulfil(code)
            if not code:
                return self.say(chat, "⏳ មានអ្នកកំពុងបង់ច្រើនពេក — សូមសាកម្តងទៀតក្នុង 5 នាទី។")
            o = self.state["orders"][code]
            u["step"] = "pay"
            self.say(chat, f"🧾 Order {code} — {plan['label']}" + (f" · 🎟 {coupon}" if coupon else "") + f"\n\n💵 សូមបង់ <b>${o['amount']:.2f}</b> ឱ្យត្រូវចំនួននេះ "
                           f"(bot ស្គាល់អ្នកតាមចំនួនទឹកប្រាក់)\n\n👉 {self.cfg.get('pay_link') or '(ម្ចាស់មិនទាន់ដាក់ link បង់ប្រាក់)'}\n\n"
                           f"⏱ ក្នុង {self.cfg.get('order_minutes', 30)} នាទី · បង់រួច License នឹងផ្ញើមកទីនេះដោយស្វ័យប្រវត្តិ។" + self.contact(),
                     parse_mode="HTML")
            if self.group:
                self.say(self.group, f"🧾 Order ថ្មី {code} · {name} · {plan['label']} · ${o['amount']:.2f}" + (f" · 🎟 {coupon}" if coupon else ""))
            return
        if u.get("step") == "pay":
            return self.say(chat, "⏳ កំពុងរង់ចាំការបង់ប្រាក់របស់អ្នក... បើបង់រួចយូរហើយមិនទាន់បាន key (/start = ចាប់ផ្តើមឡើងវិញ)" + self.contact())
        self.say(chat, "សូមចុចជ្រើសកញ្ចប់ខាងលើ ឬវាយ /start")

    def on_button(self, cb):
        chat = cb["message"]["chat"]["id"]
        try:
            self._call("answerCallbackQuery", callback_query_id=cb["id"])
        except RuntimeError:
            pass
        data = cb.get("data", "")
        if data == "coupon":
            self.state["users"].setdefault(str(chat), {})["step"] = "coupon"
            return self.say(chat, "🎟 សូមវាយ Coupon Code របស់អ្នក:")
        if data.startswith("plan:") and self.plan(data[5:]):
            u = self.state["users"].setdefault(str(chat), {})
            u.update(step="machine", plan=data[5:])
            self.say(chat, f"បានជ្រើស: {self.plan(data[5:])['label']} — ${self.price(self.plan(data[5:]), u.get('coupon', '')):.2f} ✔\n\nឥឡូវសូមផ្ញើ <b>Machine Code</b> របស់កុំព្យូទ័រអ្នក\n"
                           "(បើកកម្មវិធី → ផ្ទាំង License → Copy Machine Code ឧ. K4ZQM-2XH7A)", parse_mode="HTML")

    def run(self):
        me = self._call("getMe")
        log(f"bot @{me['username']} started · group {self.group or 'មិនទាន់កំណត់ (វាយ /here ក្នុង group)'} · {len(self.pending())} order រង់ចាំ")
        while True:
            try:
                updates = self._call("getUpdates", offset=self.state["offset"], timeout=50,
                                     allowed_updates=["message", "channel_post", "callback_query"])
            except (RuntimeError, OSError) as e:
                log(f"getUpdates: {e}")
                time.sleep(5)
                continue
            for upd in updates:
                self.state["offset"] = upd["update_id"] + 1
                try:
                    self.handle(upd)
                except Exception as e:  # noqa: BLE001 — សារមួយខូច មិនគួរបញ្ឈប់ bot
                    log(f"update {upd.get('update_id')}: {e!r}")
            self.pending()
            save(STATE_FILE, self.state)


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    if "--init" in sys.argv:
        if os.path.exists(CONFIG_FILE):
            print("មានរួចហើយ:", CONFIG_FILE)
        else:
            save(CONFIG_FILE, TEMPLATE)
            print("បានបង្កើត:", CONFIG_FILE, "\nដាក់ token · pay_link · កែ plans រួចរត់ម្តងទៀត")
        return 0
    if "--parse" in sys.argv:
        print(parse_payment(sys.argv[sys.argv.index("--parse") + 1]))
        return 0
    cfg = {**TEMPLATE, **load(CONFIG_FILE, {})}
    if not cfg["token"]:
        print("មិនទាន់មាន token —", CONFIG_FILE, "(python license_bot.py --init)")
        return 1
    if not lic.is_owner():
        print("រកមិនឃើញ private.key — bot នេះរត់បានតែលើកុំព្យូទ័រ Admin")
        return 1
    bot = Bot(cfg)
    if "--webhook" in sys.argv:  # ប្តូរទៅ Cloudflare Worker (relay/cashier.js): --webhook https://xxx.workers.dev  ·  --webhook off = ត្រឡប់មកកុំព្យូទ័រ
        target = (sys.argv[sys.argv.index("--webhook") + 1:] + [""])[0]
        if target in ("", "off"):
            bot._call("deleteWebhook")
            print("webhook បិទ — bot ត្រឡប់មករត់លើកុំព្យូទ័រនេះវិញ (license_bot.bat)")
            return 0
        url = target.rstrip("/") + "/tg"
        bot._call("setWebhook", url=url, secret_token=cfg["webhook_secret"],
                  allowed_updates=["message", "channel_post", "callback_query"])
        info = bot._call("getWebhookInfo")
        print(f"webhook → {info.get('url')} · រង់ចាំ {info.get('pending_update_count')} · កំហុសចុងក្រោយ: {info.get('last_error_message', 'គ្មាន')}")
        return 0
    if "--check" in sys.argv:
        me = bot._call("getMe")
        print(f"bot: @{me['username']} · អានសារក្នុង group បាន (privacy off): {me.get('can_read_all_group_messages')}")
        print(f"group: {bot.group or 'មិនទាន់កំណត់'} · plans: {[(p['label'], p['usd']) for p in cfg['plans']]} · pay_link: {bool(cfg['pay_link'])}")
        return 0
    hook = bot._call("getWebhookInfo").get("url")
    if hook:  # bot កំពុងដើរលើ Cloudflare — រត់ពីរកន្លែងមិនបាន
        print(f"bot នេះកំពុងដើរលើ Cloudflare ({hook}) — មិនចាំបាច់បើកលើកុំព្យូទ័រទេ។ "
              "ចង់ត្រឡប់មកកុំព្យូទ័រវិញ: python license_bot.py --webhook off")
        time.sleep(30)
        return 0
    bot.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
