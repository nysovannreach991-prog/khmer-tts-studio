// 🤖 Reach's Cashier — Telegram bot លក់ License លើ Cloudflare Worker (ដើរ 24 ម៉ោង មិនបាច់បើកកុំព្យូទ័រ)
// ម្ចាស់តែប៉ុណ្ណោះ (Folder relay មិនផ្ញើទៅអតិថិជន) · ដូច license_bot.py តែរត់លើ Cloudflare
//
// អតិថិជន chat ជាមួយ bot → ជ្រើសកញ្ចប់ (+ Coupon) → ផ្ញើ Machine Code → បង់តាម link ABA
// bot ABA ប្រកាសក្នុង group → Worker នេះអានសារ → ទឹកប្រាក់ត្រូវនឹង order → ចុះហត្ថលេខា License → ផ្ញើ key ទៅអតិថិជន
//
// ការកំណត់ក្នុង Cloudflare (Worker → Settings):
//   KV binding   STATE            (KV namespace ណាមួយ — រក្សា order / coupon / បញ្ជី License)
//   Secret       BOT_TOKEN        token ពី @BotFather
//   Secret       PRIVATE_KEY      អក្សរក្នុង %APPDATA%\AITeam1\private.key (hex 64 តួ)
//   Secret       WEBHOOK_SECRET   អក្សរចៃដន្យណាមួយ (A-Z a-z 0-9 _ -)
//   Text         GROUP_ID         id របស់ group ដែល bot ABA ប្រកាស
//   Text         ADMIN_IDS        Telegram user id របស់ Admin (បំបែកដោយ ,)
//   Text         PAY_LINK         link បង់ប្រាក់ ABA          Text  ADMIN_CONTACT  link Telegram របស់ Admin
//   Text         PLANS            (ស្រេចចិត្ត) JSON — បើទទេ ប្រើតម្លៃខាងក្រោម
//   Text         UNIQUE_CENTS     (ស្រេចចិត្ត) "always" = បន្ថែមសេនជានិច្ច · ទទេ = តម្លៃគត់ បើគ្មានអ្នកផ្សេងកំពុងបង់ចំនួនដដែល
// Telegram: bot ត្រូវ បើក Bot-to-Bot Mode · បិទ Group Privacy · ជា Admin ក្នុង group
const DEFAULT_PLANS = [
  { id: "1m", label: "1 ខែ", days: 30, usd: 20 },
  { id: "3m", label: "3 ខែ", days: 90, usd: 60 },
  { id: "1y", label: "1 ឆ្នាំ", days: 365, usd: 200 },
];
const ORDER_MINUTES = 30;
const EPOCH = Date.UTC(2024, 0, 1);
const TZ_MS = 7 * 3600e3; // ម៉ោងកម្ពុជា (ថ្ងៃចេញ / ផុតកំណត់ ដូច license_admin លើកុំព្យូទ័រ)
const B32 = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";

// ---------------- License (ទម្រង់ដូច licensing.py) ----------------
const unhex = (h) => Uint8Array.from(h.trim().match(/../g).map((x) => parseInt(x, 16)));
const hex = (b) => [...b].map((x) => x.toString(16).padStart(2, "0")).join("");

function b32decode(code) {
  let bits = "";
  for (const ch of code) bits += B32.indexOf(ch).toString(2).padStart(5, "0");
  const out = [];
  for (let i = 0; i + 8 <= bits.length; i += 8) out.push(parseInt(bits.slice(i, i + 8), 2));
  return Uint8Array.from(out);
}

function b32encode(bytes) {
  let bits = "", out = "";
  for (const b of bytes) bits += b.toString(2).padStart(8, "0");
  for (let i = 0; i < bits.length; i += 5) out += B32[parseInt(bits.slice(i, i + 5).padEnd(5, "0"), 2)];
  return out;
}

// "K4ZQM-2XH7A" → 6 bytes ឬ null
function parseMachine(text) {
  const code = (text || "").toUpperCase().replace(/[^A-Z0-9]/g, "");
  if (code.length !== 10 || [...code].some((c) => !B32.includes(c))) return null;
  const raw = b32decode(code);
  return raw.length === 6 && raw.some((b) => b) ? raw : null;
}
const machineCode = (raw) => { const c = b32encode(raw); return `${c.slice(0, 5)}-${c.slice(5)}`; };
const today = () => Math.floor((Date.now() + TZ_MS - EPOCH) / 86400000);
const isoDay = (days) => new Date(EPOCH + days * 86400000).toISOString().slice(0, 10);

async function makeKey(env, name, machine, days, until) { // until = ថ្ងៃផុតកំណត់ជាក់លាក់ (ប្តូរកុំព្យូទ័រ → រក្សាថ្ងៃដើម)
  const seed = unhex(env.PRIVATE_KEY);
  const pkcs8 = new Uint8Array([...unhex("302e020100300506032b657004220420"), ...seed]);
  const key = await crypto.subtle.importKey("pkcs8", pkcs8, { name: "Ed25519" }, false, ["sign"]);
  const id = crypto.getRandomValues(new Uint8Array(4));
  let nameB = new TextEncoder().encode(name.trim());
  if (nameB.length > 48) nameB = new TextEncoder().encode(new TextDecoder().decode(nameB.slice(0, 48)).replace(/�+$/, ""));
  const issued = today(), expires = until !== undefined ? until : days ? issued + days : 0;
  const payload = new Uint8Array(15 + nameB.length);
  const dv = new DataView(payload.buffer);
  payload[0] = 1;
  payload.set(id, 1);
  payload.set(machine, 5);
  dv.setUint16(11, issued);
  dv.setUint16(13, expires);
  payload.set(nameB, 15);
  const sig = new Uint8Array(await crypto.subtle.sign({ name: "Ed25519" }, key, payload));
  const blob = new Uint8Array([...payload, ...sig]);
  let bin = "";
  for (const b of blob) bin += String.fromCharCode(b);
  const text = btoa(bin).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  return { key: "AT1-" + text, id: hex(id), issued: isoDay(issued), expires: expires ? isoDay(expires) : "" };
}

// ---------------- សារ notification របស់ ABA ----------------
const AMOUNT = [
  [/(?:USD|\$)\s*([0-9][0-9,]*(?:\.[0-9]{1,2})?)/i, "USD"],
  [/([0-9][0-9,]*(?:\.[0-9]{1,2})?)\s*(?:USD|\$)/i, "USD"],
  [/(?:KHR|៛)\s*([0-9][0-9,]*)/i, "KHR"],
  [/([0-9][0-9,]*)\s*(?:KHR|៛|រៀល)/i, "KHR"],
];
const TRX = /(?:Trx\.?\s*ID|Transaction\s*ID|Ref(?:erence)?(?:\s*No)?\.?|លេខប្រតិបត្តិការ)\s*[:#]?\s*([A-Za-z0-9-]{5,40})/i;
const PAID = /paid|received|payment|បានទទួល|បង់|ទូទាត់/i;

function parsePayment(text) {
  text = text || "";
  if (!PAID.test(text)) return null;
  for (const [rx, currency] of AMOUNT) {
    const m = text.match(rx);
    if (m) {
      const trx = text.match(TRX), payer = text.match(/paid by\s+(.+?)\s*(?:\(|on\s|via\s|$)/i);
      return { amount: Math.round(parseFloat(m[1].replace(/,/g, "")) * 100) / 100, currency,
               trx: trx ? trx[1] : "", payer: payer ? payer[1].trim() : "" };
    }
  }
  return null;
}

// key ដែលចេញដោយ license_admin.py (មិនមែន bot លក់) → បញ្ចូលក្នុង s.issued · ត្រឡប់ចំនួនដែលបន្ថែមថ្មី
function importKeys(s, keys) {
  const str = (v, n) => String(v == null ? "" : v).slice(0, n);
  const have = new Set(s.issued.map((k) => k.id));
  let added = 0;
  for (const k of (Array.isArray(keys) ? keys : []).slice(0, 500)) {
    const id = str(k && k.id, 16).toLowerCase();
    if (!/^[0-9a-f]{8}$/.test(id) || have.has(id) || !str(k.key, 600)) continue;
    const date = (v) => (/^\d{4}-\d{2}-\d{2}$/.test(str(v, 10)) ? str(v, 10) : "");
    s.issued.push({ id, name: str(k.name, 80) || "?", machine: str(k.machine, 16), issued: date(k.issued), expires: date(k.expires),
                    key: str(k.key, 600), plan: "admin", usd: 0, coupon: "", chat: 0 });
    have.add(id);
    added++;
  }
  if (added) {
    s.issued.sort((a, b) => (a.issued < b.issued ? -1 : a.issued > b.issued ? 1 : 0)); // ស្ថិរភាព: ថ្ងៃដូចគ្នា → លំដាប់ដើម
    s.issued = s.issued.slice(-500);
  }
  return added;
}

// ---------------- Bot ----------------
class Bot {
  constructor(env, state) {
    this.env = env;
    this.s = Object.assign({ orders: {}, users: {}, coupons: {}, trx: [], issued: [], revoked: [], group: 0, admins: [] }, state || {});
    try { this.plans = env.PLANS ? JSON.parse(env.PLANS) : DEFAULT_PLANS; } catch { this.plans = DEFAULT_PLANS; }
    this.out = []; // សារដែលត្រូវផ្ញើ (ផ្ញើក្រោយរក្សាទុក state)
  }
  get group() { return Number(this.env.GROUP_ID || 0) || this.s.group; }
  admins() { return new Set([...(this.env.ADMIN_IDS || "").split(/[\s,]+/).filter(Boolean).map(Number), ...this.s.admins]); }
  plan(id) { return this.plans.find((p) => p.id === id); }
  say(chat, text, extra = {}) { this.out.push({ chat_id: chat, text, disable_web_page_preview: true, ...extra }); }
  contact() { return this.env.ADMIN_CONTACT ? `\n\n💬 ត្រូវការជំនួយ? ទាក់ទង Admin: ${this.env.ADMIN_CONTACT}` : ""; }
  money(n) { return "$" + n.toFixed(2); }

  pending() {
    const now = Date.now(), out = {};
    for (const [code, o] of Object.entries(this.s.orders)) {
      if (o.status === "wait" && o.expires < now) {
        o.status = "expired";
        this.say(o.chat, `⌛ Order ${code} ផុតកំណត់ហើយ (មិនឃើញការបង់ប្រាក់)។ វាយ /start ដើម្បីចាប់ផ្តើមម្តងទៀត។` + this.contact());
      }
      if (o.status === "wait") out[code] = o;
    }
    return out;
  }

  // ---- 🎟 coupon ----
  couponLeft(code) {
    const c = this.s.coupons[code];
    if (!c) return 0;
    const held = Object.values(this.pending()).filter((o) => o.coupon === code).length;
    return c.uses - c.used - held;
  }
  price(plan, code) {
    const c = this.s.coupons[code || ""];
    if (!c || (c.plan && c.plan !== plan.id)) return plan.usd;
    return c.percent ? Math.round(plan.usd * (100 - c.percent)) / 100 : Number(c.usd);
  }

  newOrder(chat, name, plan, machine, price, coupon) {
    const pend = this.pending(), busy = new Set(Object.values(pend).map((o) => o.amount));
    const first = this.env.UNIQUE_CENTS === "always" ? 1 : 0;
    let free = [];
    for (let n = first; n <= 30; n++) { const a = Math.round((price + n / 100) * 100) / 100; if (!busy.has(a)) free.push(a); }
    if (first === 0) free = free.slice(0, 1);
    if (price <= 0) free = [0];
    if (!free.length) return null;
    for (const o of Object.values(pend)) if (o.chat === chat) o.status = "replaced"; // អតិថិជនម្នាក់ = order រង់ចាំតែមួយ
    const pick = (n) => Array.from(crypto.getRandomValues(new Uint8Array(n)), (b) => "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"[b % 32]).join("");
    const code = pick(5);
    this.s.orders[code] = { chat, name, plan: plan.id, days: plan.days, machine, coupon: coupon || "",
                            amount: free[Math.floor(Math.random() * free.length)], created: Date.now(),
                            expires: Date.now() + ORDER_MINUTES * 60e3, status: "wait" };
    return code;
  }

  async fulfil(code, pay) {
    const o = this.s.orders[code];
    const lic = await makeKey(this.env, `${o.name} (TG ${o.chat})`, parseMachine(o.machine), o.days);
    Object.assign(o, { status: "paid", key_id: lic.id, paid: Date.now(), trx: (pay && pay.trx) || "" });
    if (this.s.coupons[o.coupon]) this.s.coupons[o.coupon].used += 1;
    this.s.issued.push({ id: lic.id, name: o.name, machine: o.machine, issued: lic.issued, expires: lic.expires, key: lic.key,
                         plan: o.plan, usd: o.amount, coupon: o.coupon, chat: o.chat });
    this.s.issued = this.s.issued.slice(-500);
    const exp = lic.expires || "♾";
    this.say(o.chat, (o.amount > 0 ? "✅ បានទទួលប្រាក់ហើយ អរគុណ!" : "🎁 Coupon ឥតគិតថ្លៃ — អរគុណ!") + "\n\n🔑 License របស់អ្នក (ចុចលើវាដើម្បី Copy):");
    this.say(o.chat, `<code>${lic.key}</code>`, { parse_mode: "HTML" });
    this.say(o.chat, `📌 ប្រើបានដល់: ${exp}\nបើកកម្មវិធី → ផ្ទាំង License → Paste key នេះ → ចុច Activate។` + this.contact());
    if (this.group) this.say(this.group, `✅ ចេញ License ${lic.id} ឱ្យ ${o.name} · ${o.plan} · ${this.money(o.amount)} · ដល់ ${exp}` + (o.coupon ? ` · 🎟 ${o.coupon}` : ""));
  }

  // ---- ពាក្យបញ្ជា Admin (group ឬ chat ផ្ទាល់) ----
  async adminCmd(chat, sender, text) {
    const parts = text.split(/\s+/).filter(Boolean);
    const cmd = parts[0] && parts[0].startsWith("/") ? parts[0].split("@")[0].toLowerCase() : "";
    if (!["/coupon", "/coupons", "/delcoupon", "/orders", "/approve", "/issued", "/move", "/revoked"].includes(cmd)) return false;
    if (!this.admins().has(sender.id)) {
      this.say(chat, this.admins().size ? "⛔ ពាក្យបញ្ជានេះសម្រាប់ Admin ប៉ុណ្ណោះ។" : "⚠ bot មិនទាន់ស្គាល់ Admin — សូមវាយ /here ក្នុង group ABA ជាមុនសិន។");
      return true;
    }
    const coupons = this.s.coupons;
    if (cmd === "/orders") {
      const rows = Object.entries(this.pending()).map(([c, o]) => `${c} · ${o.name} · ${o.plan} · ${this.money(o.amount)}` + (o.coupon ? ` · 🎟 ${o.coupon}` : ""));
      this.say(chat, rows.length ? "📋 Order កំពុងរង់ចាំ:\n" + rows.join("\n") : "គ្មាន order កំពុងរង់ចាំ");
    } else if (cmd === "/approve") {
      const code = (parts[1] || "").toUpperCase();
      if (this.pending()[code]) await this.fulfil(code);
      else this.say(chat, `រកមិនឃើញ order ${code || "?"} (វាយ /orders)`);
    } else if (cmd === "/issued") {
      const rows = this.s.issued.slice(-10).reverse().map((k) => `${k.issued} · ${k.id} · ${k.name} · ${k.plan} · ${this.money(k.usd)} → ${k.expires || "♾"}`);
      this.say(chat, rows.length ? "🔑 License ចុងក្រោយ:\n" + rows.join("\n") : "មិនទាន់មាន License ចេញដោយ bot");
    } else if (cmd === "/move") { // /move <លេខ key> <Machine Code ថ្មី> — អតិថិជនប្តូរកុំព្យូទ័រ
      const id = (parts[1] || "").toLowerCase(), raw = parseMachine(parts.slice(2).join(""));
      const old = this.s.issued.find((k) => k.id === id);
      if (!id || !raw) this.say(chat, "ទម្រង់: /move <លេខ key> <Machine Code ថ្មី>\nឧ. /move 1a2b3c4d K4ZQM-2XH7A · លេខ key មើលដោយ /issued");
      else if (!old) this.say(chat, `រកមិនឃើញ key ${id} ក្នុងបញ្ជីរបស់ bot (វាយ /issued) — key ដែលចេញដោយ license_admin ត្រូវប្តូរក្នុង license_admin។`);
      else if (this.s.revoked.includes(id)) this.say(chat, `key ${id} ត្រូវបានដកសិទ្ធិរួចហើយ — ប្រើលេខ key ថ្មីរបស់អតិថិជននេះ (វាយ /issued)។`);
      else if (old.machine === machineCode(raw)) this.say(chat, `key ${id} គឺសម្រាប់កុំព្យូទ័រនេះរួចហើយ (${old.machine})។`);
      else {
        const until = old.expires ? Math.round((Date.parse(old.expires) - EPOCH) / 86400000) : 0;
        if (until && until < today()) { this.say(chat, `key ${id} ផុតកំណត់ហើយ (${old.expires}) — អតិថិជនត្រូវទិញថ្មី។`); return true; }
        const lic = await makeKey(this.env, old.name, raw, 0, until);
        this.s.revoked.push(id);
        this.s.issued.push({ id: lic.id, name: old.name, machine: machineCode(raw), issued: lic.issued, expires: lic.expires, key: lic.key,
                             plan: old.plan, usd: 0, coupon: "", chat: old.chat, moved_from: id });
        this.s.issued = this.s.issued.slice(-500);
        const exp = lic.expires || "♾";
        this.say(chat, `🔁 ប្តូរកុំព្យូទ័រ៖ ${old.name}\n${old.machine} → ${machineCode(raw)}\nkey ថ្មី ${lic.id} · ប្រើបានដល់ ${exp} (ដូចដើម)\n⛔ key ចាស់ ${id} ត្រូវបានដកសិទ្ធិ`);
        this.say(chat, `<code>${lic.key}</code>`, { parse_mode: "HTML" });
        if (old.chat && old.chat !== chat) {
          this.say(old.chat, "🔁 License របស់អ្នកត្រូវបានប្តូរទៅកុំព្យូទ័រថ្មី។ key ចាស់លែងប្រើបានហើយ។\n\n🔑 key ថ្មី (ចុចលើវាដើម្បី Copy):");
          this.say(old.chat, `<code>${lic.key}</code>`, { parse_mode: "HTML" });
          this.say(old.chat, `📌 ប្រើបានដល់: ${exp}\nបើកកម្មវិធីលើកុំព្យូទ័រថ្មី → ផ្ទាំង License → Paste key នេះ → ចុច Activate។` + this.contact());
        }
      }
    } else if (cmd === "/revoked") {
      this.say(chat, this.s.revoked.length ? "⛔ key ដែលដកសិទ្ធិដោយ bot:\n" + this.s.revoked.join("\n") : "មិនទាន់មាន key ដែលដកសិទ្ធិដោយ bot");
    } else if (cmd === "/coupons") {
      const rows = Object.entries(coupons).map(([k, c]) => `🎟 ${k} · ${c.plan || "គ្រប់កញ្ចប់"} · ${c.percent ? `-${c.percent}%` : this.money(c.usd)} · ប្រើ ${c.used}/${c.uses}`);
      this.say(chat, rows.join("\n") || "មិនទាន់មាន coupon — ឧ. /coupon VIP10 1m 10");
    } else if (cmd === "/delcoupon") {
      const code = (parts[1] || "").toUpperCase(), had = code in coupons;
      delete coupons[code];
      this.say(chat, had ? `🗑 បានលុប ${code}` : `រកមិនឃើញ coupon ${code || "?"}`);
    } else { // /coupon CODE [plan] <price | N%> [xUSES]
      const code = (parts[1] || "").toUpperCase();
      let uses = 1, plan = "", percent = 0, usd = null;
      for (const a of parts.slice(2).map((x) => x.toLowerCase())) {
        if (/^x\d+$/.test(a)) uses = parseInt(a.slice(1), 10);
        else if (this.plan(a)) plan = a;
        else if (/^\d+(\.\d+)?%$/.test(a)) percent = parseFloat(a);
        else if (/^\$?\d+(\.\d+)?$/.test(a)) usd = parseFloat(a.replace("$", ""));
      }
      const ok = /^[A-Z0-9_-]{3,20}$/.test(code) && uses >= 1 && ((percent > 0 && percent <= 100 && usd === null) || (usd !== null && plan && !percent));
      if (!ok) {
        this.say(chat, "ទម្រង់: /coupon CODE 1m 10  (តម្លៃពិសេស $10 សម្រាប់កញ្ចប់ 1m)\nឬ /coupon CODE 20%  (បញ្ចុះ 20% គ្រប់កញ្ចប់) · បន្ថែម x5 = ប្រើបាន 5 ដង\n" +
                       `កញ្ចប់: ${this.plans.map((p) => p.id).join(", ")}`);
        return true;
      }
      coupons[code] = { plan, percent, usd, uses, used: 0, by: sender.id, created: Date.now() };
      const what = percent ? `បញ្ចុះ ${percent}% គ្រប់កញ្ចប់` : `${this.plan(plan).label} = ${this.money(usd)}`;
      this.say(chat, `🎟 Coupon ${code} រួចរាល់ — ${what} · ប្រើបាន ${uses} ដង\nប្រាប់អតិថិជនឱ្យចុច "🎟 ដាក់ Coupon Code" ក្នុង bot ហើយវាយ ${code}`);
    }
    return true;
  }

  menu(chat, u, head) {
    const code = u.coupon || "";
    const rows = this.plans.map((p) => {
      const price = this.price(p, code);
      return [{ text: `${p.label} — ${this.money(price)}` + (price !== p.usd ? `  (ធម្មតា ${this.money(p.usd)})` : ""), callback_data: "plan:" + p.id }];
    });
    rows.push([{ text: code ? `🎟 Coupon: ${code} ✔ (ប្តូរ)` : "🎟 ដាក់ Coupon Code", callback_data: "coupon" }]);
    this.say(chat, head, { reply_markup: { inline_keyboard: rows } });
  }

  async handle(upd) {
    if (upd.callback_query) return this.onButton(upd.callback_query);
    const msg = upd.message || upd.channel_post;
    if (!msg) return;
    const chat = msg.chat, text = msg.text || msg.caption || "", sender = msg.from || {};
    if (["group", "supergroup", "channel"].includes(chat.type)) return this.onGroup(chat.id, sender, text);
    if (chat.type === "private" && !sender.is_bot) return this.onPrivate(chat.id, sender, text.trim());
  }

  async onGroup(gid, sender, text) {
    const cmd = text.startsWith("/") ? text.split("@")[0].split(/\s+/)[0] : "";
    if (cmd === "/here" && !sender.is_bot) {
      if (!this.group || this.admins().has(sender.id)) {
        this.s.group = gid;
        if (!this.s.admins.includes(sender.id)) this.s.admins.push(sender.id);
        this.say(gid, "✅ Group នេះត្រូវបានកំណត់ជាកន្លែងទទួល notification របស់ ABA។");
      }
      return;
    }
    if (gid !== this.group) return;
    if (!sender.is_bot && await this.adminCmd(gid, sender, text)) return;
    // ទទួលយកតែសាររបស់ bot (ABA) — សមាជិក group វាយ "paid $20" ដោយដៃ មិនអាចបោកយក License បានទេ
    const want = (this.env.ABA_BOT || "").replace(/^@/, "").toLowerCase();
    if (!sender.is_bot || (want && (sender.username || "").toLowerCase() !== want)) return;
    const pay = parsePayment(text);
    if (!pay) return;
    if (pay.trx && this.s.trx.includes(pay.trx)) return; // សារដដែល
    if (pay.trx) this.s.trx = [...this.s.trx, pay.trx].slice(-1000);
    if (pay.currency !== "USD") return this.say(gid, `⚠ បានទទួល ${pay.amount.toLocaleString("en-US")} ${pay.currency} — bot ស្គាល់តែ USD · សូម /approve ដោយដៃ`);
    const match = Object.entries(this.pending()).filter(([, o]) => Math.abs(o.amount - pay.amount) < 0.005).map(([c]) => c);
    if (match.length === 1) return this.fulfil(match[0], pay);
    this.say(gid, `⚠ បានទទួល ${this.money(pay.amount)}` + (pay.payer ? ` ពី ${pay.payer}` : "") + " តែមិនត្រូវនឹង order ណាទេ — វាយ /orders រួច /approve <កូដ> បើជាអតិថិជន License");
  }

  async onPrivate(chat, sender, text) {
    const u = (this.s.users[chat] = this.s.users[chat] || {});
    const name = [sender.first_name, sender.last_name].filter(Boolean).join(" ") || sender.username || String(chat);
    if (await this.adminCmd(chat, sender, text)) return;
    if (text.startsWith("/start") || text.startsWith("/buy") || !u.step) {
      for (const k of Object.keys(u)) delete u[k];
      u.step = "plan";
      return this.menu(chat, u, "សួស្តី! 👋 នេះជា bot ទិញ License កម្មវិធី Mr.Reach Dubber Ultimate។\n\nសូមជ្រើសកញ្ចប់:");
    }
    if (u.step === "coupon") {
      const code = text.toUpperCase().trim();
      u.step = "plan";
      if (this.couponLeft(code) <= 0) {
        delete u.coupon;
        return this.menu(chat, u, `❌ Coupon "${code.slice(0, 20)}" មិនត្រឹមត្រូវ ឬប្រើអស់ហើយ។\n\nសូមជ្រើសកញ្ចប់:`);
      }
      u.coupon = code;
      return this.menu(chat, u, `🎟 Coupon ${code} ប្រើបាន ✔ — តម្លៃពិសេសបង្ហាញខាងក្រោម។\n\nសូមជ្រើសកញ្ចប់:`);
    }
    if (u.step === "machine") {
      const raw = parseMachine(text);
      if (!raw) return this.say(chat, "❌ Machine Code មិនត្រឹមត្រូវ។\nបើកកម្មវិធី → ផ្ទាំង License → Copy \"Machine Code\" (ឧ. K4ZQM-2XH7A) មក Paste ទីនេះ។");
      const plan = this.plan(u.plan);
      let coupon = u.coupon || "";
      if (coupon && (this.couponLeft(coupon) <= 0 || this.price(plan, coupon) === plan.usd)) coupon = ""; // ប្រើអស់ / មិនមែនកញ្ចប់នេះ
      const code = this.newOrder(chat, name, plan, machineCode(raw), this.price(plan, coupon), coupon);
      if (!code) return this.say(chat, "⏳ មានអ្នកកំពុងបង់ច្រើនពេក — សូមសាកម្តងទៀតក្នុង 5 នាទី។");
      const o = this.s.orders[code];
      u.step = "pay";
      if (o.amount <= 0) return this.fulfil(code); // coupon ឥតគិតថ្លៃ
      this.say(chat, `🧾 Order ${code} — ${plan.label}` + (coupon ? ` · 🎟 ${coupon}` : "") + `\n\n💵 សូមបង់ <b>${this.money(o.amount)}</b> ឱ្យត្រូវចំនួននេះ (bot ស្គាល់អ្នកតាមចំនួនទឹកប្រាក់)\n\n` +
                     `👉 ${this.env.PAY_LINK || "(ម្ចាស់មិនទាន់ដាក់ link បង់ប្រាក់)"}\n\n⏱ ក្នុង ${ORDER_MINUTES} នាទី · បង់រួច License នឹងផ្ញើមកទីនេះដោយស្វ័យប្រវត្តិ។` + this.contact(),
               { parse_mode: "HTML" });
      if (this.group) this.say(this.group, `🧾 Order ថ្មី ${code} · ${name} · ${plan.label} · ${this.money(o.amount)}` + (coupon ? ` · 🎟 ${coupon}` : ""));
      return;
    }
    if (u.step === "pay") return this.say(chat, "⏳ កំពុងរង់ចាំការបង់ប្រាក់របស់អ្នក... (/start = ចាប់ផ្តើមឡើងវិញ)" + this.contact());
    this.say(chat, "សូមចុចជ្រើសកញ្ចប់ខាងលើ ឬវាយ /start");
  }

  onButton(cb) {
    const chat = cb.message.chat.id, data = cb.data || "";
    this.answer = cb.id;
    const u = (this.s.users[chat] = this.s.users[chat] || {});
    if (data === "coupon") {
      u.step = "coupon";
      return this.say(chat, "🎟 សូមវាយ Coupon Code របស់អ្នក:");
    }
    const plan = data.startsWith("plan:") && this.plan(data.slice(5));
    if (plan) {
      Object.assign(u, { step: "machine", plan: plan.id });
      this.say(chat, `បានជ្រើស: ${plan.label} — ${this.money(this.price(plan, u.coupon))} ✔\n\nឥឡូវសូមផ្ញើ <b>Machine Code</b> របស់កុំព្យូទ័រអ្នក\n` +
                     "(បើកកម្មវិធី → ផ្ទាំង License → Copy Machine Code ឧ. K4ZQM-2XH7A)", { parse_mode: "HTML" });
    }
  }
}

async function tg(env, method, body) {
  const r = await fetch(`https://api.telegram.org/bot${env.BOT_TOKEN}/${method}`, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  return r.ok;
}

async function run(env, upd) {
  const bot = new Bot(env, await env.STATE.get("state", "json"));
  let error = null;
  try { if (upd) await bot.handle(upd); else bot.pending(); } catch (e) { error = e; }
  await env.STATE.put("state", JSON.stringify(bot.s)); // រក្សាទុកមុនផ្ញើ → key មិនបាត់ទោះ Telegram យឺត
  if (bot.answer) await tg(env, "answerCallbackQuery", { callback_query_id: bot.answer });
  for (const m of bot.out) await tg(env, "sendMessage", m);
  if (error) {
    const gid = bot.group;
    if (gid) await tg(env, "sendMessage", { chat_id: gid, text: `⚠ bot error: ${String(error.message || error).slice(0, 300)}` });
  }
  return bot;
}

export default {
  async fetch(req, env) {
    const url = new URL(req.url);
    if (req.method === "POST" && url.pathname === "/tg") {
      if (!env.WEBHOOK_SECRET || req.headers.get("X-Telegram-Bot-Api-Secret-Token") !== env.WEBHOOK_SECRET)
        return new Response("forbidden", { status: 403 });
      try { await run(env, await req.json()); } catch (e) { console.log("update failed", e); }
      return new Response("ok"); // 200 ជានិច្ច → Telegram មិនផ្ញើសារដដែលម្តងទៀត
    }
    if (req.method === "GET" && url.pathname === "/revoked") { // កម្មវិធីអាន → key ចាស់ក្រោយប្តូរកុំព្យូទ័រ លែងប្រើបាន (មានតែលេខ key)
      const st = (env.STATE && await env.STATE.get("state", "json")) || {};
      return new Response(JSON.stringify({ revoked: st.revoked || [] }), { headers: { "Content-Type": "application/json", "Cache-Control": "no-store" } });
    }
    if (req.method === "POST" && url.pathname === "/import") { // license_admin.py → key ដែល Admin ចេញដោយដៃ ចូលបញ្ជី bot (/issued, /move)
      if (!env.WEBHOOK_SECRET || req.headers.get("X-Admin-Secret") !== env.WEBHOOK_SECRET)
        return new Response("forbidden", { status: 403 });
      let body;
      try { body = await req.json(); } catch { return new Response("bad json", { status: 400 }); }
      const bot = new Bot(env, await env.STATE.get("state", "json"));
      const added = importKeys(bot.s, body && body.keys);
      if (added) await env.STATE.put("state", JSON.stringify(bot.s));
      return new Response(JSON.stringify({ ok: true, added, total: bot.s.issued.length }), { headers: { "Content-Type": "application/json" } });
    }
    const ready = Boolean(env.BOT_TOKEN && env.PRIVATE_KEY && env.WEBHOOK_SECRET && env.STATE);
    return new Response(JSON.stringify({ ok: true, service: "Reach cashier bot", ready,
      missing: ["BOT_TOKEN", "PRIVATE_KEY", "WEBHOOK_SECRET", "STATE"].filter((k) => !env[k]) }),
      { headers: { "Content-Type": "application/json" } });
  },
  async scheduled(event, env) { // (ស្រេចចិត្ត) Cron Trigger រៀងរាល់ 5 នាទី → ប្រាប់អតិថិជនពេល order ផុតកំណត់
    await run(env, null);
  },
};

