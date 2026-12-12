#!/usr/bin/env python3
"""Refresh nakiska/status.json and norquay/status.json from the resorts' own websites.

Runs on GitHub Actions (see .github/workflows/update-status.yml). Standard library only.
Every part of a report falls back to the previous file's value when it can't be read,
so a website hiccup never blanks the map.

Usage: python3 scripts/update_status.py [--from-dir DIR]   (DIR = saved HTML, for testing)
Prints "changed" or "unchanged" for each resort.
"""
import datetime as dt
import html
import json
import os
import re
import sys
import urllib.request
from zoneinfo import ZoneInfo

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MT = ZoneInfo("America/Edmonton")
UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/124.0 Safari/537.36")
# Re-stamp an unchanged report this often, so the map's "updated" time stays fresh.
RESTAMP_AFTER = dt.timedelta(hours=3)

FROM_DIR = None


def get(url, saved_name):
    if FROM_DIR:
        with open(os.path.join(FROM_DIR, saved_name), encoding="utf-8", errors="replace") as f:
            return f.read()
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "text/html,*/*"})
    with urllib.request.urlopen(req, timeout=40) as r:
        return r.read().decode("utf-8", errors="replace")


def text_of(fragment):
    t = re.sub(r"<[^>]+>", " ", fragment)
    return re.sub(r"\s+", " ", html.unescape(t)).strip()


def to_lines(page):
    """Page -> list of visible text lines; run status icons become [[...]] marker lines."""
    s = re.sub(r"(?is)<(script|style|noscript|svg)\b.*?</\1>", " ", page)
    s = re.sub(r'<span class="(run-status [^"]*|run-groomed [^"]*)"[^>]*>',
               lambda m: "\n[[" + m.group(1) + "]]\n", s)
    s = re.sub(r"(?i)<(br|/p|/div|/h\d|/li|/tr|/td|/th|/button|/a|/span)\b[^>]*>", "\n", s)
    s = html.unescape(re.sub(r"<[^>]+>", " ", s))
    out = []
    for line in s.split("\n"):
        line = re.sub(r"\s+", " ", line).strip()
        if line and (not out or out[-1] != line):
            out.append(line)
    return out


def num(v):
    m = re.search(r"-?\d+(?:\.\d+)?", str(v).replace("−", "-"))
    if not m:
        raise ValueError("no number in %r" % v)
    f = float(m.group(0))
    return int(f) if f.is_integer() else f


def load(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def now_utc():
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0)


def iso(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def part(prev, key, fn, problems):
    """Run fn(); on any failure keep the previous value and note the problem."""
    try:
        return fn()
    except Exception as e:  # noqa: BLE001
        problems.append("%s: %s" % (key, e))
        return prev.get(key)


def clock(t):
    """'9:30 a.m.' / '4:30 pm' / '4:30 PM' -> '9:30 AM'"""
    m = re.search(r"(\d{1,2})(?::(\d{2}))?\s*([ap])\.?\s*m\.?", t, re.I)
    if not m:
        raise ValueError("no time in %r" % t)
    return "%d:%s %sM" % (int(m.group(1)), m.group(2) or "00", m.group(3).upper())


# ------------------------------------------------------------------ Nakiska
NAK_LIFTS = ["Olympic Chair", "Gold Chair", "Silver Chair", "Bronze Chair",
             "Monster Magic Carpet", "Ninja Magic Carpet"]
# refresh.php element id -> lift
NAK_LIVE_IDS = {
    "snowReportOplympicStatus": "Olympic Chair",
    "snowReportGoldStatus": "Gold Chair",
    "snowReportSliverStatus": "Silver Chair",
    "snowReportBronzeStatus": "Bronze Chair",
    "snowReportMagicCarpetStatus110": "Monster Magic Carpet",
    "snowReportMagicCarpetStatus100": "Ninja Magic Carpet",
}
MONTHS = {m: i for i, m in enumerate(
    ["january", "february", "march", "april", "may", "june", "july", "august",
     "september", "october", "november", "december"], 1)}


def nak_refresh_values(page):
    vals = {}
    pat = re.compile(r"""getElementById\('([^']+)'\)\.innerHTML=\s*("(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')""")
    for m in pat.finditer(page):
        vals[m.group(1)] = text_of(m.group(2)[1:-1])
    if "runsOpenHeader" not in vals:
        raise ValueError("refresh.php had no values")
    return vals


def nak_run_tables(page, heading):
    """Run lists from the report section that starts at `heading`."""
    i = page.find(heading)
    if i < 0:
        raise ValueError("heading %r not found" % heading)
    s = page[i:]
    end = re.search(r'<div style="clear:both;"></div>|SIGNUP FOR THE LATEST', s)
    s = s[:end.start()] if end else s[:200000]
    runs = []
    for tm in re.finditer(r"(?is)<table[^>]*class='[^']*table-groom[^']*'[^>]*>(.*?)</table>", s):
        tbl = tm.group(1)
        title_m = re.search(r"(?is)class='bowl-title'>(.*?)</div>", tbl)
        title = text_of(title_m.group(1)) if title_m else ""
        rows = re.findall(r"(?is)<td[^>]*>(.*?)</td>", tbl)
        found = []
        for row in rows:
            name_m = re.search(r"(?is)class='run-name'>(.*?)</span>", row)
            if not name_m:
                continue
            ref_m = re.search(r"(?is)class='groomrunnum'>(.*?)</div>", row)
            ref = text_of(ref_m.group(1)).lstrip("#").strip() if ref_m else ""
            found.append({"ref": ref, "name": text_of(name_m.group(1))})
        # Nakiska lists the Monster Glades as their own section of the open-runs report.
        # The section only appears when the glades are open; it usually has no runs under it
        # (the whole area is open). If individual glade runs are ever listed, keep those instead.
        if found:
            runs.extend(found)
        elif title and title.lower() != "nakiska":
            runs.append({"ref": "", "name": title})
    return runs


def nak_groom_stamp(page):
    i = page.find("GROOMING REPORT")
    m = re.search(r"(?is)<div style='float:right[^']*'>(.*?)</div>", page[i:i + 5000])
    if i < 0 or not m:
        raise ValueError("grooming stamp not found")
    return text_of(m.group(1))


def nak_schedule(page):
    rows = {}
    for tr in re.findall(r"(?is)<tr>(.*?)</tr>", page):
        cells = re.findall(r'(?is)<td[^>]*data-label="([^"]*)"[^>]*>(.*?)</td>', tr)
        if len(cells) < 4:
            continue
        name = text_of(cells[0][1])
        if name in NAK_LIFTS:
            rows[name] = {"schedule": text_of(cells[1][1]), "open": text_of(cells[2][1]),
                          "close": text_of(cells[3][1])}
    if not rows:
        raise ValueError("lift schedule table not found")
    return rows


def schedule_open(text, today):
    t = text.strip().lower()
    if t.startswith("open daily"):
        return True
    if t.startswith("open"):
        m = re.search(r"(january|february|march|april|may|june|july|august|september|"
                      r"october|november|december)\s+(\d{1,2})", t)
        if m:
            mon, day = MONTHS[m.group(1)], int(m.group(2))
            year = today.year
            # a December date read in January belongs to last year, and vice versa
            if mon - today.month > 6:
                year -= 1
            elif today.month - mon > 6:
                year += 1
            return dt.date(year, mon, day) <= today
        return True
    return False


def build_nakiska(prev, problems):
    today = dt.datetime.now(MT).date()
    pages = {}
    for key, url, saved in [
        ("refresh", "https://skinakiska.com/refresh/refresh.php", "nak_refresh.html"),
        ("open", "https://skinakiska.com/conditions/open-runs-report/", "nak_open.html"),
        ("groom", "https://skinakiska.com/conditions/grooming-report/", "nak_groom.html"),
        ("snow", "https://skinakiska.com/conditions/snow-report/", "nak_snow.html"),
    ]:
        try:
            pages[key] = get(url, saved)
        except Exception as e:  # noqa: BLE001
            problems.append("nakiska %s fetch: %s" % (key, e))
            pages[key] = ""
    if not any(pages.values()):
        raise RuntimeError("couldn't reach skinakiska.com")

    live =part({}, "refresh", lambda: nak_refresh_values(pages["refresh"]), problems) or {}
    pc, ps, pt = prev.get("counts") or {}, prev.get("snow") or {}, prev.get("temps") or {}

    def lv(key, fallback):
        try:
            return num(live[key])
        except Exception:
            return fallback

    open_runs = part(prev, "openRuns", lambda: nak_run_tables(pages["open"], "Open Runs Report</h3>"), problems)
    groomed = part(prev, "groomedRuns", lambda: nak_run_tables(pages["groom"], "GROOMING REPORT"), problems)
    groom_stamp = part(prev, "groomStamp", lambda: nak_groom_stamp(pages["groom"]), problems)
    sched = part({}, "schedule", lambda: nak_schedule(pages["snow"]), problems) or {}
    prev_lifts = {l.get("name"): l for l in prev.get("lifts") or []}
    alert = part({}, "alert", lambda: nak_alert(pages["snow"]), problems) or ""
    comments = part({}, "comments", lambda: nak_comments(pages["snow"]), problems) or []
    holds = find_holds([alert] + comments, NAK_HOLD_ALIASES)

    lifts = []
    for name in NAK_LIFTS:
        old = prev_lifts.get(name, {})
        row = sched.get(name) or {k: old.get(k, "") for k in ("schedule", "open", "close")}
        state, is_live = None, False
        for lid, lname in NAK_LIVE_IDS.items():
            if lname == name and live.get(lid):
                m = re.search(r":\s*(OPEN|CLOSED)\b", live[lid], re.I)
                if m:
                    state, is_live = m.group(1).lower(), True
        if state is None and name in ("Gold Chair", "Silver Chair"):
            hid = "chair1StatusHeader" if name == "Gold Chair" else "chair2StatusHeader"
            m = re.search(r"\b(OPEN|CLOSED)\b", live.get(hid, ""), re.I)
            if m:
                state, is_live = m.group(1).lower(), True
        if state is None:
            if row.get("schedule"):
                state = "open" if schedule_open(row["schedule"], today) else "closed"
            else:
                state = old.get("state", "closed")
        lift = {"name": name, "state": state, "schedule": row.get("schedule", ""),
                "open": row.get("open", ""), "close": row.get("close", ""), "live": is_live}
        if state == "open" and name in holds:
            lift["hold"], lift["holdNote"] = True, holds[name]
        lifts.append(lift)

    lifts_open = sum(1 for l in lifts if l["state"] == "open")
    return {
        "updatedAt": None,
        "source": "skinakiska.com",
        "alert": alert,
        "reportStamp": live.get("snowReportTH_SnowreportTodaySaveDate") or prev.get("reportStamp", ""),
        "groomStamp": groom_stamp or "",
        "counts": {
            "runsOpen": lv("runsOpenHeader", pc.get("runsOpen", len(open_runs or []))),
            "runsTotal": 79,
            "runsGroomed": lv("runsGroomedHeader", pc.get("runsGroomed", len(groomed or []))),
            "groomTotal": 70,
            "liftsOpen": lv("liftOpenCountHeader", lifts_open),
            "liftsTotal": 6,
        },
        "snow": {
            "overnight": lv("newSnowOvernightHeader", ps.get("overnight")),
            "h24": lv("newSnow24Header", ps.get("h24")),
            "h48": lv("newSnow48Header", ps.get("h48")),
            "d7": lv("newSnow7daysHeader", ps.get("d7")),
            "season": lv("newSnowYTDHeader", ps.get("season")),
        },
        "temps": {
            "upperHigh": lv("upperMtnHighHeader", pt.get("upperHigh")),
            "upperLow": lv("upperMtnLowHeader", pt.get("upperLow")),
            "lowerHigh": lv("lowerMtnHighHeader", pt.get("lowerHigh")),
            "lowerLow": lv("lowerMtnLowHeader", pt.get("lowerLow")),
        },
        "lifts": lifts,
        "openRuns": open_runs or [],
        "groomedRuns": groomed or [],
        "parks": {
            "tube": live.get("snowReportTubeParkStatus") or (prev.get("parks") or {}).get("tube", ""),
            "rail": live.get("snowReportRailParksStatus") or (prev.get("parks") or {}).get("rail", ""),
        },
    }


# ------------------------------------------------------------------ holds
# Lift holds (avalanche control, wind) are not reflected in the resorts' live lift flags.
# When a resort's alert box or daily update names a lift together with hold words,
# that lift is marked "hold" with the sentence that said so.
HOLD_WORDS = re.compile(r"\b(on hold|holds?|delay(?:ed|s)?|avalanche control|wind(?:y)? hold|standby|"
                        r"until further notice|not (?:yet )?(?:be )?(?:open|opening|operating|running|spinning)|"
                        r"closed (?:today|for now|this morning|this afternoon|due))\b", re.I)
REOPEN_WORDS = re.compile(r"\b(re-?open(?:ed|s|ing)?|now open|is open|are open|back (?:open|up|running|in operation)|"
                          r"has opened|have opened|resumed)\b", re.I)


def find_holds(texts, aliases):
    """aliases: {lift name: regex}. Returns {lift name: sentence}."""
    holds = {}
    for t in texts:
        for sent in re.split(r"(?<=[.!?])\s+|\n+", t or ""):
            sent = sent.strip()
            if not sent or not HOLD_WORDS.search(sent) or REOPEN_WORDS.search(sent):
                continue
            for name, pat in aliases.items():
                if re.search(pat, sent, re.I) and name not in holds:
                    holds[name] = sent[:240]
    return holds


NAK_HOLD_ALIASES = {
    "Gold Chair": r"\bgold (?:chair|express|lift)\b|\bupper (?:mountain|mtn|slopes?)\b|\balpine\b",
    "Silver Chair": r"\bsilver (?:chair|lift)\b",
    "Olympic Chair": r"\bolympic (?:chair|lift)\b",
    "Bronze Chair": r"\bbronze (?:chair|lift)\b",
    "Monster Magic Carpet": r"\bmonster (?:magic )?carpet\b",
    "Ninja Magic Carpet": r"\bninja (?:magic )?carpet\b",
}
NOR_HOLD_ALIASES = {
    "North American Chair": r"\bnorth american (?:chair|lift)\b",
    "Spirit Chair": r"\bspirit (?:chair|lift)\b",
    "Cascade Chair": r"\bcascade (?:chair|lift)\b",
    "Mystic Chair": r"\bmystic (?:chair|express|lift)\b",
    "Sundance Carpet": r"\bsundance carpet\b",
    "Rundle Carpet": r"\brundle carpet\b",
}


def nak_alert(page):
    """Text of the site-wide 'Notification Alert' box, '' when empty."""
    i = page.find("Notification Alert")
    if i < 0:
        return ""
    j = page.find("</table>", i)
    seg = page[i:j if j > 0 else i + 4000]
    lines = [l for l in to_lines(seg)[1:] if l not in ("×", "x")]
    return " ".join(lines)[:500]


def nak_comments(page):
    """Paragraphs under 'SNOW REPORT COMMENTS & UPDATES' (stops before the Instagram feed / forecast)."""
    i = page.find("COMMENTS &amp; UPDATES")
    if i < 0:
        i = page.find("COMMENTS & UPDATES")
    if i < 0:
        return []
    low = page.lower()
    ends = [k for k in (low.find("instagram", i), page.find("SNOW FORECAST", i)) if k > 0]
    end = min(ends) if ends else i + 20000
    lt = page.rfind("<", i, end)  # don't cut a tag in half
    seg = page[i:lt if lt > i else end]
    lines = to_lines(seg)[1:]
    if lines and re.match(r"[A-Z]+ \d{1,2}, \d{4}", lines[0]):
        lines = lines[1:]
    return lines[:30]


# ------------------------------------------------------------------ Norquay
NOR_LIFTS = ["North American Chair", "Spirit Chair", "Cascade Chair", "Mystic Chair",
             "Sundance Carpet", "Rundle Carpet", "Tube Park"]


def before(lines, label, start=0):
    i = lines.index(label, start)
    return num(lines[i - 1]), i


def build_norquay(prev, problems):
    page = get("https://banffnorquay.com/conditions/", "nor_cond.html")
    L = to_lines(page)
    ps, pt, pc = prev.get("snow") or {}, prev.get("temps") or {}, prev.get("counts") or {}

    def stamp():
        return next(l for l in L if l.startswith("Conditions update for"))

    report_stamp = part(prev, "reportStamp", stamp, problems)

    def daily_paras():
        i = L.index(report_stamp)
        j = L.index("Current Temperature", i)
        return L[i + 1:j]

    paras = part({}, "daily", daily_paras, problems) or []
    nor_holds = find_holds(paras, NOR_HOLD_ALIASES)

    def note():
        keep = [p for p in paras if re.search(r"\b\d+ runs?\b.*\blifts?\b.*\bopen\b", p, re.I)
                or re.match(r"lifts? (run|open|operate)", p, re.I)]
        if not keep:
            raise ValueError("no run/lift sentence in the daily update")
        return " ".join(keep[:2])

    def snow():
        i = L.index("Current Snowfall")
        overnight, _ = before(L, "Overnight", i)
        h24, _ = before(L, "Last 24 Hours", i)
        d7, _ = before(L, "Last 7 Days", i)
        base_lower, k = before(L, "Lower Mountain", i)
        base_upper, k = before(L, "Upper Mountain", k)
        season, _ = before(L, "Year to Date Snowfall", k)
        return {"overnight": overnight, "h24": h24, "d7": d7, "baseLower": base_lower,
                "baseUpper": base_upper, "season": season}

    def temps():
        cur = num(L[L.index("Current Temperature") + 1])
        i = L.index("High & Low")
        high, k = before(L, "High", i)
        low, _ = before(L, "Low", k)
        return {"current": cur, "high": high, "low": low}

    def lifts_and_runs():
        i = L.index("Lift and Run Status")
        runs_open = num(L[L.index("Runs Open:", i) + 1])
        total = num(L[L.index("Runs Open:", i) + 2])
        states, open_runs, groomed = {}, [], []
        lift = None
        k = i
        while k < len(L):
            line = L[k]
            m = re.match(r"^(%s) (Open|Closed)$" % "|".join(map(re.escape, NOR_LIFTS)), line)
            if m:
                lift = m.group(1)
                states[lift] = m.group(2).lower()
                if lift == "Tube Park":
                    break
            elif lift and not line.startswith("[[") and k + 1 < len(L) and L[k + 1].startswith("[[run-status"):
                is_open = "status-open" in L[k + 1]
                is_groomed = k + 2 < len(L) and "groomed-groomed" in L[k + 2]
                if is_open:
                    open_runs.append({"name": line, "lift": lift})
                if is_groomed:
                    groomed.append({"name": line, "lift": lift})
            k += 1
        if len(states) < 6:
            raise ValueError("only found lifts %s" % sorted(states))
        if len(open_runs) != runs_open:
            problems.append("norquay: %d open runs listed but page says %s" % (len(open_runs), runs_open))
        return states, open_runs, groomed, runs_open, total

    lr = part({}, "lifts", lifts_and_runs, problems)

    # hours from the daily update, else previous
    prev_lifts = {l.get("name"): l for l in prev.get("lifts") or []}
    hours = {}
    text = " ".join(paras)
    m = re.search(r"Lifts run ([0-9:]+\s*[ap]\.?\s*m\.?)\s*[–—-]+\s*([0-9:]+\s*[ap]\.?\s*m\.?)", text, re.I)
    if m:
        try:
            hours["*"] = (clock(m.group(1)), clock(m.group(2)))
        except ValueError:
            pass
    for name in NOR_LIFTS:
        m2 = re.search(re.escape(name) + r" opens at ([0-9:]+\s*[ap]\.?\s*m\.?)", text, re.I)
        if m2:
            try:
                hours[name] = clock(m2.group(1))
            except ValueError:
                pass

    lifts = []
    for name in NOR_LIFTS:
        old = prev_lifts.get(name, {})
        state = lr[0].get(name) if lr else None
        state = state or old.get("state", "closed")
        if name == "Tube Park":
            o, c = old.get("open", ""), old.get("close", "")
        elif "*" in hours:
            o, c = hours.get(name, hours["*"][0]), hours["*"][1]
        else:
            o, c = old.get("open", ""), old.get("close", "")
        lift = {"name": name, "state": state, "schedule": state.capitalize(), "open": o, "close": c}
        if state == "open" and name in nor_holds:
            lift["hold"], lift["holdNote"] = True, nor_holds[name]
        lifts.append(lift)

    if lr:
        _, open_runs, groomed, runs_open, total = lr
    else:
        # lift table unreadable: keep previous runs, but only for lifts still open
        open_names = {l["name"] for l in lifts if l["state"] == "open"}
        open_runs = [r for r in prev.get("openRuns") or [] if r.get("lift") in open_names]
        groomed = [r for r in prev.get("groomedRuns") or [] if r.get("lift") in open_names]
        runs_open, total = pc.get("runsOpen", len(open_runs)), pc.get("runsTotal", 80)

    return {
        "updatedAt": None,
        "source": "banffnorquay.com",
        "reportStamp": report_stamp or "",
        "note": part(prev, "note", note, problems) or "",
        "counts": {"runsOpen": runs_open, "runsTotal": total, "runsGroomed": len(groomed),
                   "liftsOpen": sum(1 for l in lifts if l["state"] == "open" and l["name"] != "Tube Park"),
                   "liftsTotal": 6},
        "snow": part({"snow": ps}, "snow", snow, problems),
        "temps": part({"temps": pt}, "temps", temps, problems),
        "lifts": lifts,
        "openRuns": open_runs,
        "groomedRuns": groomed,
    }


# ------------------------------------------------------------------ main
def save(resort, builder):
    path = os.path.join(ROOT, resort, "status.json")
    prev = load(path)
    problems = []
    try:
        new = builder(prev, problems)
    except Exception as e:  # noqa: BLE001
        print("%s: FAILED, file left unchanged (%s)" % (resort, e))
        return False
    for p in problems:
        print("%s: warning: %s" % (resort, p))
    strip = lambda d: {k: v for k, v in d.items() if k != "updatedAt"}  # noqa: E731
    now = now_utc()
    try:
        last = dt.datetime.fromisoformat(prev["updatedAt"].replace("Z", "+00:00"))
    except Exception:
        last = None
    stale = last is None or now - last >= RESTAMP_AFTER or \
        last.astimezone(MT).date() != now.astimezone(MT).date()
    if strip(new) == strip(prev) and not stale:
        print("%s: unchanged" % resort)
        return False
    new["updatedAt"] = iso(now)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(new, f, ensure_ascii=False, indent=1)
        f.write("\n")
    print("%s: changed" % resort)
    return True


if __name__ == "__main__":
    if "--from-dir" in sys.argv:
        FROM_DIR = sys.argv[sys.argv.index("--from-dir") + 1]
    save("nakiska", build_nakiska)
    save("norquay", build_norquay)
