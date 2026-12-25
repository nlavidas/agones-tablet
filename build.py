"""Daily page of matches on MagentaTV satellite, in priority order, with a channel switch plan."""

import argparse
import datetime as dt
import html
import json
import re
import sys
import unicodedata
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
CONFIG = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
TZ = ZoneInfo(CONFIG["timezone"])
UA = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "el-GR,el;q=0.9",
    "Referer": "https://www.gazzetta.gr/tv-program",
}
DAYS = ["Δευτέρα", "Τρίτη", "Τετάρτη", "Πέμπτη", "Παρασκευή", "Σάββατο", "Κυριακή"]
MONTHS_GEN = ["Ιανουαρίου", "Φεβρουαρίου", "Μαρτίου", "Απριλίου", "Μαΐου", "Ιουνίου",
              "Ιουλίου", "Αυγούστου", "Σεπτεμβρίου", "Οκτωβρίου", "Νοεμβρίου", "Δεκεμβρίου"]
LABELS = {c["id"]: c["label"] for c in CONFIG["categories"]}
CHANNELS = [dict(c, rx=re.compile(c["pattern"], re.I)) for c in CONFIG["channels"]]
OTHER = [dict(c, rx=re.compile(c["pattern"], re.I)) for c in CONFIG.get("other_channels", [])]
INTERNET = re.compile(CONFIG.get("internet_channels", r"^(?:ΣΠΟΡ|SPORT)\s*FM"), re.I)


def norm(text):
    text = unicodedata.normalize("NFD", text or "")
    text = "".join(c for c in text if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", text.casefold().replace("ς", "σ")).strip()


GREEK = [norm(x) for x in CONFIG["greek_clubs"]]
NOT_GREEK = [norm(x) for x in CONFIG["not_greek"]]


def channel_info(name, table=None):
    name = (name or "").strip()
    for c in (table or CHANNELS):
        m = c["rx"].search(name)
        if not m:
            continue
        if "base" in c:
            n = int(next(g for g in m.groups() if g))
            return {"number": c["base"] + n, "name": c["name"].format(n=n)}
        return {"number": c.get("number"), "name": name}
    return None


def is_greek_club(team):
    t = norm(team)
    if any(x in t for x in NOT_GREEK):
        return False
    return any(t == g or t.startswith(g + " ") for g in GREEK)


def is_team(team, name):
    t, n = norm(team), norm(name)
    return (t == n or t.startswith(n + " ")) and not any(x in t for x in NOT_GREEK)


def any_team(teams, names):
    return any(is_team(t, n) for t in teams for n in names)


def fix_mislabel(ev):
    """The feed sometimes tags a football cup tie as basketball; its own live link tells the truth."""
    url = (ev.get("live_url") or "").lower()
    for slug, league in (("europa-league", "Europa League"), ("conference-league", "Conference League"),
                         ("champions-league", "Champions League")):
        if url.startswith(f"/football/{slug}/"):
            return dict(ev, sport_name="Ποδόσφαιρο", league={"name": league})
    return ev


def category(ev):
    """Only the chosen selection, in this order:
    1 Greece national football, 2 Panathinaikos football, 3 Greek football,
    4 Panathinaikos basketball, 5 English football, 6 Olympiacos Euroleague basketball,
    7 Spanish football (Real, Barcelona, Atletico only), 8 Super League 2,
    9 Greek teams basketball, 10 a match asked for on one day, 11 Italian, Portuguese, English and
    Spanish football (always, last), 12 Giannis in the NBA (only as the last option)."""
    league = (ev.get("league") or {}).get("name", "").strip()
    sport = norm(ev.get("sport_name"))
    p1 = (ev.get("participant1") or {}).get("name", "")
    p2 = (ev.get("participant2") or {}).get("name", "")
    teams = [p1, p2]
    if any(x.lower() in league.lower() for x in CONFIG["exclude_league"]):
        return None
    football = sport.startswith("ποδοσφ")
    basketball = sport.startswith("μπασκ")
    greece = any(is_team(t, "ΕΛΛΑΔΑ") for t in teams)
    lg = norm(league)
    euro_cup = any(k in lg for k in ("champions league", "europa league", "conference league"))
    if football:
        if greece:
            return 1
        greek_comp = (lg in ("super league", "stoiximan super league") or
                      ("κυπελλο" in lg and not any(k in lg for k in ("ισπαν", "αγγλ", "ιταλ", "γερμαν", "γαλλ", "fa cup", "copa"))))
        # The feed sometimes gives a foreign match the Super League name (20/12: Arsenal - Man United),
        # so a Greek competition needs a Greek club in it.
        greek_comp = greek_comp and any(is_greek_club(t) for t in teams)
        if any(is_team(t, "ΠΑΝΑΘΗΝΑΙΚΟΣ") for t in teams) and (greek_comp or euro_cup):
            return 2
        if greek_comp or (euro_cup and any(is_greek_club(t) for t in teams)):
            return 3
        if lg in ("super league 2", "superbet league 2"):
            return 8
        english = (lg == "premier league" or "fa cup" in lg or "κυπελλο αγγλιασ" in lg or
                   all(any_team([t], CONFIG["english_clubs"]) for t in teams))
        # English football: only the big clubs (config english_big_clubs).
        if (english or euro_cup) and any_team(teams, CONFIG.get("english_big_clubs", CONFIG["english_clubs"])):
            return 5
        if any_team(teams, CONFIG["spanish_clubs"]) and not english:
            return 7
        # Italian, Portuguese, English and Spanish football always: the last choice, it fills what
        # the better games leave (config "other_football_keys").
        if any(k in lg for k in CONFIG.get("other_football_keys", [])):
            return 11
        return None
    if basketball:
        if any(is_team(t, "ΠΑΝΑΘΗΝΑΙΚΟΣ") for t in teams):
            return 4
        if "euroleague" in lg and any(is_team(t, "ΟΛΥΜΠΙΑΚΟΣ") for t in teams):
            return 6
        if greece or lg in ("gbl", "basket league") or any_team(teams, CONFIG["greek_basketball_clubs"]):
            return 9
        # Giannis (Miami Heat): the last option, see last_option().
        if lg == "nba" and any_team(teams, CONFIG["last_option"]["teams"]):
            return CONFIG["last_option"]["category"]
        return None
    return None


def one_off(ev, key):
    """A match Nikos asked for on one named day only (config "one_off"); never a standing choice."""
    teams = [norm((ev.get(p) or {}).get("name", "")) for p in ("participant1", "participant2")]
    for item in CONFIG.get("one_off", []):
        if item["day"] == key and any(norm(item["team"]) in t for t in teams):
            return item["category"]
    return None


def last_option(games):
    """Giannis's game stays only if it starts in the evening or at night, before midnight (config
    last_option "from"), and no other game of the list is on at the same time."""
    rule = CONFIG["last_option"]
    first = dt.time(*map(int, rule["from"].split(":")))
    others = [g for g in games if g["priority"] != rule["category"]]
    return [g for g in games if g["priority"] != rule["category"]
            or (g["start"].time() >= first
                and not any(o["start"] < g["end"] and g["start"] < o["end"] for o in others))]


def comp_greek(name):
    """Competition name in Greek where the feed gives an English one (config competition_greek)."""
    return CONFIG.get("competition_greek", {}).get(name, name)


def events_for(feed, day):
    key = f"{day.day:02d}/{day.month:02d}"
    alt = f"{day.day}/{day.month}"
    block = feed.get("dates", {}).get(key) or feed.get("dates", {}).get(alt) or {}
    games = []
    for ev in block.get("events", []):
        ev = fix_mislabel(ev)
        cat = one_off(ev, key) or category(ev)
        if cat is None:
            continue
        names = [(c or {}).get("name") for c in (ev.get("channel1"), ev.get("channel2"))]
        chans = []
        for n in names:
            info = channel_info(n)
            if info and all(x["name"] != info["name"] for x in chans):
                chans.append(info)
        if not chans and cat in CONFIG.get("any_channel_categories", []):
            for n in names:
                info = channel_info(n, OTHER)
                if info and all(x["name"] != info["name"] for x in chans):
                    chans.append(info)
        internet = False
        if not chans:
            # Internet-only games (ΣΠΟΡ FM TV): listed, never switched to, and only when
            # the game is on no TV channel at all.
            real = [n.strip() for n in names if n and n.strip()]
            if real and all(INTERNET.search(n) for n in real) and cat in CONFIG.get("internet_categories", [2, 4]):
                chans = [{"number": None, "name": "Internet"}]
                internet = True
            else:
                continue
        ts = ev.get("timestamp")
        if ts:
            start = dt.datetime.fromtimestamp(int(ts), TZ)
        else:
            hh, mm = map(int, ev["plainTime"].split(":"))
            start = dt.datetime.combine(day, dt.time(hh, mm), TZ)
        sport_raw = (ev.get("sport_name") or "").strip()
        sport = "basketball" if norm(sport_raw).startswith("μπασκ") else (
            "football" if (not sport_raw or norm(sport_raw).startswith("ποδοσφ")) else "other")
        end = start + dt.timedelta(minutes=CONFIG["minutes"].get(sport, 120))
        p1 = (ev.get("participant1") or {}).get("name", "").strip()
        p2 = (ev.get("participant2") or {}).get("name", "").strip()
        match = f"{p1} - {p2}" if p1 and p2 else (ev.get("event_text") or p1 or p2).strip()
        comp = comp_greek((ev.get("league") or {}).get("name", "").strip())
        if cat == 5 and "super league" in comp.lower():
            comp = "Αγγλικό Πρωτάθλημα"  # the feed's wrong league name for an English match
        games.append({
            "start": start, "end": end, "priority": cat, "category": LABELS[cat],
            "match": match, "competition": comp,
            "sport": "Μπάσκετ" if sport == "basketball" else ("Ποδόσφαιρο" if sport == "football" else sport_raw),
            "channels": chans, "internet": internet,
        })
    # Hide an internet game when a TV game of the list starts at (almost) the same time.
    clash = dt.timedelta(minutes=CONFIG.get("internet_clash_minutes", 30))
    tv = [g for g in games if not g["internet"]]
    games = [g for g in games if not g["internet"]
             or not any(abs(o["start"] - g["start"]) <= clash for o in tv)]
    games = last_option(games)
    games.sort(key=lambda g: (g["start"], g["priority"]))
    return games


def all_for(feed, day):
    """Every match of the day for the morning message: time, sport, competition, teams, channel.
    Studio shows of the Gazzetta channel are not matches and stay out."""
    key = f"{day.day:02d}/{day.month:02d}"
    alt = f"{day.day}/{day.month}"
    block = feed.get("dates", {}).get(key) or feed.get("dates", {}).get(alt) or {}
    out, seen = [], set()
    for ev in block.get("events", []):
        ev = fix_mislabel(ev)
        names = [((ev.get(c) or {}).get("name") or "").strip() for c in ("channel1", "channel2")]
        names = [n for n in names if n]
        if not names or all(re.match(r"(?i)^gazzetta", n) for n in names):
            continue
        p1 = (ev.get("participant1") or {}).get("name", "").strip()
        p2 = (ev.get("participant2") or {}).get("name", "").strip()
        match = f"{p1} - {p2}" if p1 and p2 else (ev.get("event_text") or p1 or p2 or "").strip()
        if not match:
            continue
        chans = []
        for n in names:
            info = channel_info(n) or channel_info(n, OTHER)
            chans.append({"number": info["number"] if info else None, "name": info["name"] if info else n})
        item = {"at": ev.get("plainTime", ""), "sport": (ev.get("sport_name") or "").strip(),
                "competition": comp_greek((ev.get("league") or {}).get("name", "").strip()),
                "match": match, "channels": chans}
        sig = (item["at"], norm(match))
        if sig in seen:
            continue
        seen.add(sig)
        out.append(item)
    out.sort(key=lambda i: i["at"])
    return out


def club_rank(g):
    ranks = [i for i, club in enumerate(CONFIG.get("club_order", []))
             for t in g["match"].split(" - ") if is_team(t, club)]
    return min(ranks, default=99)


def rank(g):
    """Same priority: a game of a big club (config club_order) comes before a game of
    smaller clubs, even one that started earlier (20/12: Άρης - ΑΕΚ before ΟΦΗ - Καλαμάτα)."""
    return (g["priority"], club_rank(g) == 99, g["start"], club_rank(g))


def plan(games):
    """Switch after the current game ends, to the best game still on.
    If a better game starts soon, wait for it; a gap before it is filled with a game
    that ends before it starts. Between games (not at the start of the day), if no such
    game exists, the gap is filled with the best game already on, and the TV switches
    away from it the moment the better game starts (e.g. 19:00 AEK until 19:30 PAOK - PAO)."""
    wait = dt.timedelta(minutes=CONFIG["start_wait_minutes"])
    overrun = dt.timedelta(minutes=CONFIG["filler_overrun_minutes"])
    min_fill = dt.timedelta(minutes=CONFIG.get("min_fill_minutes", 15))
    pending = [g for g in games if g["channels"][0]["number"] is not None]
    steps = []
    t = min((g["start"] for g in pending), default=None)
    while pending and t is not None:
        live = [g for g in pending if g["end"] > t]
        if not live:
            break
        best = min(live, key=rank)
        cut = False
        if best["start"] <= t + wait:
            pick = best
        else:
            fill = [g for g in live if g is not best and g["start"] < best["start"]
                    and g["end"] <= best["start"] + overrun]
            if fill:
                pick = min(fill, key=rank)
            else:
                # Between games any game already on fills the gap; at the start of the day only a
                # Greek Super League game does (20/12: Ολυμπιακός 17:00 until ΠΑΟ at 17:30).
                part = [g for g in live if g is not best and (steps or g["priority"] in (2, 3))
                        and best["start"] - max(t, g["start"]) >= min_fill]
                pick = min(part, key=rank) if part else best
                cut = pick is not best
        at = max(t, pick["start"])
        steps.append({"at": at, "game": pick})
        pending = [g for g in live if g is not pick]
        t = best["start"] if cut else pick["end"]
    return steps


def fetch_feed():
    import requests
    r = requests.get(CONFIG["feed"], headers=UA, timeout=30)
    r.raise_for_status()
    return r.json()


SECOND_URL = "https://www.sport-fm.gr/tv"
SECOND_ROW = re.compile(r'class="tv_logos"[^>]*>(?P<channel>[^<]*)</div>.*?<h3[^>]*>(?P<title>.*?)</h3>'
                        r'\s*<p[^>]*>(?P<league>.*?)</p>.*?<time>(?P<time>\d{1,2}:\d{2})</time>', re.S)


def second_events():
    """Each day's list from the second site (sport-fm.gr), in the shape of the main feed:
    {"dd/mm": [events]}."""
    import requests
    r = requests.get(SECOND_URL, headers={"User-Agent": "Mozilla/5.0"}, timeout=30)
    r.raise_for_status()
    r.encoding = "utf-8"
    days = {}
    parts = re.split(r'<h2 class="section-heading">([^<]*)</h2>', r.text)
    for heading, body in zip(parts[1::2], parts[2::2]):
        date = re.search(r"\d{2}/\d{2}", heading)
        if date:
            days[date.group()] = second_rows(body)
    return days


def second_rows(text):
    out = []
    for m in SECOND_ROW.finditer(text):
        title, league, channel = (re.sub(r"\s+", " ", html.unescape(m[k])).strip(" |\n\t")
                                  for k in ("title", "league", "channel"))
        teams = [t.strip() for t in title.split(" - ")]
        if len(teams) != 2:
            continue
        lg = norm(league)
        if any(k in lg for k in ("euroleague", "eurocup", "basket", "gbl", "nba", "μπασκ", "fiba")):
            sport = "Μπάσκετ"
        elif any(k in lg for k in ("league", "κυπελλο", "serie a", "la liga", "bundesliga", "ligue 1",
                                   "premier", "μουντιαλ", "euro 20")):
            sport = "Ποδόσφαιρο"
        else:
            continue
        out.append({"sport_name": sport, "plainTime": m["time"], "league": {"name": league},
                    "participant1": {"name": teams[0]}, "participant2": {"name": teams[1]},
                    "channel1": {"name": channel}, "channel2": {"name": ""}})
    return out


def add_second_source(feed, day, extra):
    """Check the main feed against the second site and add the games the main one lacks."""
    key = f"{day.day:02d}/{day.month:02d}"
    block = feed.setdefault("dates", {}).setdefault(key, {"events": []})
    events = [fix_mislabel(e) for e in block.setdefault("events", [])]

    def minutes(e):
        h, m = map(int, e["plainTime"].split(":"))
        return h * 60 + m

    def numbers(e):
        found = (channel_info((e.get(c) or {}).get("name")) for c in ("channel1", "channel2"))
        return {f["number"] for f in found if f and f["number"] is not None}

    def teams(e):
        return {norm((e.get(p) or {}).get("name")) for p in ("participant1", "participant2")} - {""}

    added = 0
    for x in extra:
        same = [e for e in events if e.get("plainTime") and abs(minutes(e) - minutes(x)) <= 30
                and (teams(e) & teams(x) or numbers(e) & numbers(x))]
        if same:
            if numbers(x) and not any(numbers(e) & numbers(x) for e in same):
                print(f"check: channel differs for {sorted(teams(x))}: second site {sorted(numbers(x))}")
        elif category(x) is not None:
            block["events"].append(x)
            added += 1
            print(f'check: only on second site, added: {x["plainTime"]} {sorted(teams(x))}')
        else:
            block["events"].append(x)  # kept for the full list only; events_for skips it
    print(f"check {key}: second site {len(extra)} games read, {added} added")
    return len(extra)


def esc(s):
    return html.escape(s or "", quote=True)


def h12(t):
    """12-hour time with πμ/μμ: 18:00 -> ("6:00", "μμ"), 09:30 -> ("9:30", "πμ")."""
    h = t.hour % 12 or 12
    return f"{h}:{t.minute:02d}", ("πμ" if t.hour < 12 else "μμ")


def render_day(games, steps, day):
    date_label = f"{DAYS[day.weekday()]} {day.day} {MONTHS_GEN[day.month - 1]}"
    planned = {id(s["game"]): s["at"] for s in steps}
    body = [f'<div class="day" data-date="{day.isoformat()}">', f"<h1>{esc(date_label)}</h1>"]
    if steps:
        parts = [f'{s["at"]:%H:%M} <b>{s["game"]["channels"][0]["number"]}</b>' for s in steps]
        body.append('<p class="plan" style="display:none">Αυτόματες αλλαγές: ' + " · ".join(parts) + "</p>")
        shown = [f'{" ".join(h12(s["at"]))} <b>{s["game"]["channels"][0]["number"]}</b>' for s in steps]
        body.append('<p class="plan">Αλλαγές καναλιού: ' + " · ".join(shown) + "</p>")
    if not games:
        body.append('<p class="empty">Σήμερα δεν υπάρχει αγώνας από τη λίστα στα κανάλια Magenta.</p>')
    else:
        body.append('<table class="games" cellspacing="0" cellpadding="0">')
        for g in games:
            nums = []
            for c in g["channels"]:
                if c["number"] is not None:
                    nums.append(f'<span class="num">{c["number"]}</span>')
                else:
                    cls = "net" if g.get("internet") else "unknown"
                    nums.append(f'<span class="{cls}">{esc(c["name"])}</span>')
            cls = "auto" if id(g) in planned else "other"
            at = planned.get(id(g))
            note = ""
            if at is not None and at > g["start"]:
                note = f'<span class="switch">αλλαγή {" ".join(h12(at))}</span>'
            bask = g["sport"] == "Μπάσκετ"
            label = '<span class="bask">ΜΠΑΣΚΕΤ</span> ' if bask else ""
            meta = " · ".join(x for x in (("" if bask else g["sport"]), g["competition"]) if x)
            body.append(
                f'<tr class="{cls}" data-t="{g["start"]:%H:%M}" data-e="{g["end"]:%H:%M}">'
                f'<td class="time">{h12(g["start"])[0]}<span class="ampm">{h12(g["start"])[1]}</span></td>'
                f'<td class="ch">{" ".join(nums)}</td>'
                f'<td class="what"><span class="match">{esc(g["match"])}</span><br>'
                f'{label}<span class="meta">{esc(meta)}</span> {note}</td></tr>')
        body.append("</table>")
        body.append('<p class="done">Οι σημερινοί αγώνες τελείωσαν.</p>')
    body.append("</div>")
    return "\n".join(body)


def render(days_html, updated, ok):
    if not ok:
        days_html = ['<p class="empty">Το πρόγραμμα δεν είναι διαθέσιμο αυτή τη στιγμή. '
                     'Η σελίδα θα ενημερωθεί μόνη της.</p>']
    tpl = (ROOT / "template.html").read_text(encoding="utf-8")
    return (tpl.replace("{{DAYS}}", "\n".join(days_html))
               .replace("{{FOOTER}}", f"Ενημέρωση {updated} · Πηγές: gazzetta.gr, sport-fm.gr"))


def day_json(games, steps):
    def g2j(g):
        return {"start": g["start"].strftime("%H:%M"), "end": g["end"].strftime("%H:%M"),
                "priority": g["priority"], "category": g["category"], "match": g["match"],
                "competition": g["competition"], "sport": g["sport"], "channels": g["channels"]}
    return {"games": [g2j(g) for g in games],
            "plan": [{"at": s["at"].strftime("%H:%M"), "number": s["game"]["channels"][0]["number"],
                      "match": s["game"]["match"],
                      "start": s["game"]["start"].strftime("%H:%M")} for s in steps]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / "site"))
    ap.add_argument("--feed-file", help="saved feed JSON, instead of fetching")
    ap.add_argument("--date", help="YYYY-MM-DD, default today in Athens")
    ap.add_argument("--now", help="HH:MM, clock time for the update stamp")
    args = ap.parse_args()

    now = dt.datetime.now(TZ)
    day = dt.date.fromisoformat(args.date) if args.date else now.date()
    try:
        feed = json.loads(Path(args.feed_file).read_text(encoding="utf-8")) if args.feed_file else fetch_feed()
        ok = True
    except Exception as e:
        print(f"feed: {e.__class__.__name__}: {e}")
        feed, ok = {}, False
    if ok and not args.feed_file:
        try:
            second = second_events()
            for i in range(CONFIG.get("days_ahead", 7)):
                d = day + dt.timedelta(days=i)
                key = f"{d.day:02d}/{d.month:02d}"
                if second.get(key):
                    add_second_source(feed, d, second[key])
        except Exception as e:
            print(f"check: second site failed: {e.__class__.__name__}: {e}")
    days, days_html = {}, []
    for i in range(CONFIG.get("days_ahead", 7)):
        d = day + dt.timedelta(days=i)
        g = events_for(feed, d) if ok else []
        st = plan(g)
        days[d.isoformat()] = day_json(g, st)
        days[d.isoformat()]["all"] = all_for(feed, d) if ok else []
        days_html.append(render_day(g, st, d))
        if i == 0:
            games, steps = g, st
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    stamp = args.now or now.strftime("%H:%M")
    (out / "index.html").write_text(render(days_html, stamp, ok), encoding="utf-8")
    first = days[day.isoformat()]
    (out / "today.json").write_text(json.dumps({
        "date": day.isoformat(), "updated": now.isoformat(timespec="minutes"), "found": ok,
        "games": first["games"], "plan": first["plan"], "all": first["all"], "days": days},
        ensure_ascii=False, indent=1), encoding="utf-8")
    for g in games:
        mark = "*" if any(s["game"] is g for s in steps) else " "
        print(f'{mark} {g["start"]:%H:%M} {g["priority"]:>2} {",".join(str(c["number"]) for c in g["channels"])} '
              f'{g["match"]} | {g["competition"]}')
    for s in steps:
        print(f'  -> {s["at"]:%H:%M} {s["game"]["channels"][0]["number"]} {s["game"]["match"]}')
    if not ok:
        sys.exit(1)


if __name__ == "__main__":
    main()
