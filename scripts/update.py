"""Robot de collecte : récupère les matchs du jour et du lendemain, les cotes et les
statistiques, puis écrit docs/data.json pour la page.

Sources :
  - The Odds API (cotes de nombreux bookmakers)      -> secret ODDS_API_KEY
  - API-Football (forme, prédictions, blessés)        -> secret API_FOOTBALL_KEY

Lancer en local :  python scripts/update.py           (vraies données)
                   python scripts/update.py --demo    (données d'exemple)
"""
import calendar
import json
import os
import random
import re
import sys
import unicodedata
from datetime import datetime, timedelta, timezone
from difflib import SequenceMatcher
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "data.json"
PARIS = ZoneInfo("Europe/Paris")

# Championnats suivis : nom affiché, id API-Football, clé The Odds API
LEAGUES = [
    ("Ligue 1", 61, "soccer_france_ligue_one"),
    ("Premier League", 39, "soccer_epl"),
    ("Liga", 140, "soccer_spain_la_liga"),
    ("Serie A", 135, "soccer_italy_serie_a"),
    ("Bundesliga", 78, "soccer_germany_bundesliga"),
    ("Ligue des champions", 2, "soccer_uefa_champs_league"),
    ("Ligue Europa", 3, "soccer_uefa_europa_league"),
    ("Ligue 2", 62, "soccer_france_ligue_two"),
    ("Championship", 40, "soccer_efl_champ"),
    ("FA Cup", 45, "soccer_fa_cup"),
    ("Coupe de France", 66, None),
    ("Copa del Rey", 143, None),
    ("Coupe d'Italie", 137, None),
    ("Coupe d'Allemagne", 81, None),
    ("Liga Portugal", 94, "soccer_portugal_primeira_liga"),
    ("Eredivisie", 88, "soccer_netherlands_eredivisie"),
    ("Belgique", 144, "soccer_belgium_first_div"),
    ("Turquie", 203, "soccer_turkey_super_league"),
    ("Arabie saoudite", 307, "soccer_saudi_arabia_pro_league"),
]
DAYS = int(os.environ.get("DAYS") or 4)   # aujourd'hui + 3 jours
ODDS_REGIONS = os.environ.get("ODDS_REGIONS") or "eu"
ODDS_MARKETS = os.environ.get("ODDS_MARKETS") or "h2h"   # "h2h,totals" avec un plan payant
MAX_PREDICTIONS = int(os.environ.get("MAX_PREDICTIONS") or 40)  # API-Football gratuit : 100 req/jour
TENNIS = (os.environ.get("TENNIS") or "1") != "0"
MAX_INJURIES = int(os.environ.get("MAX_INJURIES") or 15)
AF_ODDS = (os.environ.get("AF_ODDS") or "1") != "0"   # cotes via API-Football (utile sans clé The Odds API)

ODDS_BASE = "https://api.the-odds-api.com/v4"
AF_BASE = "https://v3.football.api-sports.io"


# ---------------------------------------------------------------- outils
def norm(name):
    s = unicodedata.normalize("NFD", name or "").encode("ascii", "ignore").decode().lower()
    s = re.sub(r"\b(fc|cf|ac|as|sc|afc|ssc|ss|us|rc|ogc|losc|club|de|calcio|1\.)\b", " ", s)
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def similar(a, b):
    a, b = norm(a), norm(b)
    if not a or not b:
        return 0.0
    if a in b or b in a:
        return 0.95
    ta, tb = set(a.split()), set(b.split())
    jac = len(ta & tb) / max(1, len(ta | tb))
    return max(SequenceMatcher(None, a, b).ratio(), jac)


def iso(dt):
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def window():
    """De maintenant jusqu'à la fin de demain (heure de Paris)."""
    now = datetime.now(timezone.utc)
    end_local = datetime.now(PARIS).replace(hour=23, minute=59, second=0, microsecond=0) + timedelta(days=DAYS - 1)
    return now, end_local.astimezone(timezone.utc)


def load_previous():
    try:
        return json.loads(OUT.read_text(encoding="utf-8"))
    except Exception:
        return {}


# ---------------------------------------------------------------- The Odds API
def odds_fetch(session, key, warnings):
    """Renvoie (événements, crédits restants)."""
    start, end = window()
    sports = []
    try:
        r = session.get(f"{ODDS_BASE}/sports", params={"apiKey": key}, timeout=30)
        r.raise_for_status()
        active = {s["key"]: s for s in r.json() if s.get("active")}
    except Exception as e:  # la liste des sports est gratuite ; si elle échoue, la clé est sans doute fausse
        warnings.append(f"The Odds API : impossible de lire la liste des sports ({e}). Vérifie le secret ODDS_API_KEY.")
        return [], None
    for name, _, sk in LEAGUES:
        if sk and sk in active:
            sports.append((sk, name, "foot"))
    if TENNIS:
        for sk, s in active.items():
            if sk.startswith("tennis_"):
                sports.append((sk, s.get("title") or "Tennis", "tennis"))

    events, remaining = [], None
    for sk, label, sport in sports:
        try:
            r = session.get(
                f"{ODDS_BASE}/sports/{sk}/odds",
                params={
                    "apiKey": key, "regions": ODDS_REGIONS, "markets": ODDS_MARKETS,
                    "oddsFormat": "decimal", "dateFormat": "iso",
                    "commenceTimeFrom": iso(start), "commenceTimeTo": iso(end),
                },
                timeout=30,
            )
            if r.headers.get("x-requests-remaining") is not None:
                remaining = float(r.headers["x-requests-remaining"])
            if r.status_code == 401 or r.status_code == 429:
                warnings.append(f"The Odds API : quota épuisé ou clé refusée ({r.status_code}). Les cotes reviendront au renouvellement du quota.")
                break
            r.raise_for_status()
            for ev in r.json():
                events.append(convert_odds_event(ev, label, sport))
        except Exception as e:
            warnings.append(f"The Odds API : erreur sur {label} ({e}).")
    return events, remaining


def convert_odds_event(ev, label, sport):
    home, away = ev["home_team"], ev["away_team"]
    books = {}
    for bk in ev.get("bookmakers", []):
        entry = {"t": bk.get("title") or bk["key"]}
        for m in bk.get("markets", []):
            if m["key"] == "h2h":
                o = {}
                for out in m["outcomes"]:
                    if out["name"] == home:
                        o["home"] = out["price"]
                    elif out["name"] == away:
                        o["away"] = out["price"]
                    elif out["name"].lower() == "draw":
                        o["draw"] = out["price"]
                need = {"home", "away"} | ({"draw"} if sport == "foot" else set())
                if need <= o.keys():
                    entry["h2h"] = o
            elif m["key"] == "totals":
                o = {}
                for out in m["outcomes"]:
                    if out.get("point") == 2.5:
                        o[out["name"].lower()] = out["price"]
                if {"over", "under"} <= o.keys():
                    entry["ou25"] = o
        if len(entry) > 1:
            books[bk["key"]] = entry
    return {
        "id": ev["id"], "sport": sport, "league": label, "start": ev["commence_time"],
        "home": home, "away": away, "books": books,
    }


# ---------------------------------------------------------------- API-Football
def af_get(session, key, path, params, warnings, counter):
    counter[0] += 1
    r = session.get(f"{AF_BASE}/{path}", params=params, headers={"x-apisports-key": key}, timeout=30)
    r.raise_for_status()
    js = r.json()
    errs = js.get("errors")
    if errs:
        msg = "; ".join(f"{k}: {v}" for k, v in errs.items()) if isinstance(errs, dict) else str(errs)
        raise RuntimeError(msg)
    return js.get("response") or []


def last5(form):
    """Forme de championnat 'WWDLW…' (ancien -> récent) -> 5 derniers, récent d'abord, en français."""
    f = (form or "")[-5:][::-1]
    return [{"W": "V", "D": "N", "L": "D"}.get(c, "?") for c in f]


def pct(v):
    try:
        return round(float(str(v).strip("%")) / 100, 3)
    except Exception:
        return None


def af_fetch(session, key, warnings, prev=None):
    league_ids = {lid: name for name, lid, _ in LEAGUES}
    counter = [0]
    fixtures = []
    today = datetime.now(PARIS).date()
    ok_days = 0
    for d in (today + timedelta(days=i) for i in range(DAYS)):
        try:
            res = af_get(session, key, "fixtures", {"date": d.isoformat(), "timezone": "Europe/Paris"}, warnings, counter)
        except Exception as e:
            if "do not have access to this date" in str(e):
                break  # plan gratuit : seulement jusqu'à demain
            warnings.append(f"API-Football : matchs du {d.isoformat()} indisponibles ({e}).")
            continue
        ok_days += 1
        for f in res:
            if f["league"]["id"] in league_ids and f["fixture"]["status"]["short"] in ("NS", "TBD"):
                fixtures.append(f)
    if not ok_days:
        return {}, counter[0]

    prio = {lid: i for i, (_, lid, _) in enumerate(LEAGUES)}
    fixtures.sort(key=lambda f: (prio.get(f["league"]["id"], 99), f["fixture"]["date"]))
    out = {}
    for f in fixtures:
        fid = f["fixture"]["id"]
        out[fid] = {
            "fid": fid, "league": league_ids[f["league"]["id"]], "start": f["fixture"]["date"],
            "home": f["teams"]["home"]["name"], "away": f["teams"]["away"]["name"], "injuries": {"home": [], "away": []},
            "books": {}, "_lid": f["league"]["id"], "_season": f["league"]["season"], "_day": f["fixture"]["date"][:10],
        }

    # l'après-midi : on garde les stats du matin (quota gratuit de 100 requêtes/jour)
    afternoon = datetime.now(timezone.utc).hour >= 12
    prev_af = {e["af"]["fid"]: e["af"] for e in (prev or {}).get("events", []) if isinstance(e.get("af"), dict) and e["af"].get("fid")}
    if afternoon and prev_af:
        for fid, fx in out.items():
            if fid in prev_af:
                fx.update({k: v for k, v in prev_af[fid].items() if k != "books"})
    pred_ids = [] if (afternoon and prev_af) else list(out)[:MAX_PREDICTIONS]

    pred_errors = 0
    for fid in pred_ids:
        try:
            res = af_get(session, key, "predictions", {"fixture": fid}, warnings, counter)
        except Exception as e:
            pred_errors += 1
            if pred_errors == 1:
                warnings.append(f"API-Football : prédictions indisponibles ({e}).")
            if pred_errors >= 3:
                break
            continue
        if not res:
            continue
        p = res[0]
        pr, th, ta = p.get("predictions", {}), p["teams"]["home"], p["teams"]["away"]
        cmp_ = p.get("comparison", {})

        def team(t):
            l5 = t.get("last_5", {})
            lg = t.get("league", {})
            g = lg.get("goals", {})
            return {
                "form": last5(lg.get("form")),
                "gf": (g.get("for", {}).get("average") or {}).get("total"),
                "ga": (g.get("against", {}).get("average") or {}).get("total"),
                "att5": l5.get("att"), "def5": l5.get("def"),
            }

        out[fid].update({
            "pct": {"home": pct(pr.get("percent", {}).get("home")), "draw": pct(pr.get("percent", {}).get("draw")),
                    "away": pct(pr.get("percent", {}).get("away"))},
            "advice": pr.get("advice"),
            "winner": (pr.get("winner") or {}).get("name"),
            "uo": pr.get("under_over"),
            "th": team(th), "ta": team(ta),
            "cmp": {k: cmp_.get(k) for k in ("form", "att", "def", "h2h", "goals", "total") if cmp_.get(k)},
            "h2h": [
                {"d": h["fixture"]["date"][:10], "h": h["teams"]["home"]["name"], "a": h["teams"]["away"]["name"],
                 "s": f'{h["goals"]["home"]}-{h["goals"]["away"]}'}
                for h in (p.get("h2h") or [])[-5:][::-1] if h["goals"]["home"] is not None
            ],
        })

    # cotes API-Football (plusieurs bookmakers) : une requête par championnat et par jour
    if AF_ODDS:
        for lid, season, d in sorted({(f["_lid"], f["_season"], f["_day"]) for f in out.values()}):
            page, total = 1, 1
            while page <= min(total, 3):
                try:
                    counter[0] += 1
                    r = session.get(f"{AF_BASE}/odds", params={"league": lid, "season": season, "date": d, "timezone": "Europe/Paris", "page": page},
                                    headers={"x-apisports-key": key}, timeout=30)
                    r.raise_for_status()
                    js = r.json()
                    if js.get("errors"):
                        raise RuntimeError(js["errors"])
                except Exception as e:
                    if "Free plans" not in str(e):  # plan gratuit : cotes non incluses, déjà signalé
                        warnings.append(f"API-Football : cotes indisponibles ({e}).")
                    page = 99
                    break
                total = (js.get("paging") or {}).get("total") or 1
                for it in js.get("response") or []:
                    fx = out.get(it["fixture"]["id"])
                    if fx:
                        fx["books"] = af_books(it.get("bookmakers") or [])
                page += 1
            if page == 99:
                break

    # blessés / suspendus : 20 matchs par requête
    ids = [] if (afternoon and prev_af) else list(out)[:MAX_INJURIES]
    for fid in ids:  # le plan gratuit refuse le paramètre « ids » : une requête par match
        try:
            res = af_get(session, key, "injuries", {"fixture": fid}, warnings, counter)
        except Exception as e:
            warnings.append(f"API-Football : absents indisponibles ({e}).")
            break
        for it in res:
            fx = out.get(it["fixture"]["id"])
            if not fx:
                continue
            side = "home" if similar(it["team"]["name"], fx["home"]) >= similar(it["team"]["name"], fx["away"]) else "away"
            fx["injuries"][side].append({"n": it["player"]["name"], "r": it["player"].get("reason") or it["player"].get("type")})
    for fx in out.values():
        for k in ("_lid", "_season", "_day"):
            fx.pop(k, None)
    return out, counter[0]


def af_books(bookmakers):
    books = {}
    for bk in bookmakers:
        entry = {"t": bk.get("name") or str(bk.get("id"))}
        for bet in bk.get("bets") or []:
            vals = {str(v.get("value")): v.get("odd") for v in bet.get("values") or []}
            try:
                if bet.get("name") == "Match Winner" and {"Home", "Draw", "Away"} <= vals.keys():
                    entry["h2h"] = {"home": float(vals["Home"]), "draw": float(vals["Draw"]), "away": float(vals["Away"])}
                elif bet.get("name") == "Goals Over/Under" and {"Over 2.5", "Under 2.5"} <= vals.keys():
                    entry["ou25"] = {"over": float(vals["Over 2.5"]), "under": float(vals["Under 2.5"])}
            except (TypeError, ValueError):
                pass
        if len(entry) > 1:
            books[re.sub(r"[^a-z0-9]+", "_", entry["t"].lower()).strip("_")] = entry
    return books


# ---------------------------------------------------------------- fusion
def merge(odds_events, af):
    used = set()
    for ev in odds_events:
        if ev["sport"] != "foot":
            continue
        t = datetime.fromisoformat(ev["start"].replace("Z", "+00:00"))
        best, best_s = None, 0.0
        for fid, fx in af.items():
            if fid in used:
                continue
            ft = datetime.fromisoformat(fx["start"])
            if abs((ft - t).total_seconds()) > 3 * 3600:
                continue
            s = (similar(ev["home"], fx["home"]) + similar(ev["away"], fx["away"])) / 2
            if s > best_s:
                best, best_s = fid, s
        if best is not None and best_s >= 0.6:
            used.add(best)
            ev["af"] = {k: v for k, v in af[best].items() if k not in ("home", "away", "start", "league", "books")}
            if not ev["books"]:
                ev["books"] = af[best]["books"]
    # matchs sans cotes : on les garde pour la forme et les prédictions
    extra = []
    for fid, fx in af.items():
        if fid not in used:
            extra.append({
                "id": f"af{fid}", "sport": "foot", "league": fx["league"],
                "start": datetime.fromisoformat(fx["start"]).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "home": fx["home"], "away": fx["away"], "books": fx["books"],
                "af": {k: v for k, v in fx.items() if k not in ("home", "away", "start", "league", "books")},
            })
    return odds_events + extra


# ---------------------------------------------------------------- budget des crédits de cotes
def odds_allowed(prev):
    """Le run de l'après-midi ne recharge les cotes que si le quota du mois le permet."""
    now = datetime.now(timezone.utc)
    if now.hour < 12:
        return True
    left = prev.get("credits_left")
    per_run = prev.get("credits_per_run") or 12
    if left is None or not str(prev.get("updated", "")).startswith(now.strftime("%Y-%m")):
        return True
    days_left = calendar.monthrange(now.year, now.month)[1] - now.day + 1
    return left > days_left * per_run * 2


# ---------------------------------------------------------------- démo
def demo():
    random.seed(7)
    teams = {
        "Ligue 1": ["Paris Saint Germain", "Marseille", "Lyon", "Monaco", "Lille", "Nice", "Lens", "Rennes"],
        "Premier League": ["Arsenal", "Liverpool", "Manchester City", "Chelsea", "Tottenham", "Newcastle United"],
        "Liga": ["Real Madrid", "Barcelona", "Atletico Madrid", "Real Sociedad"],
    }
    books = [("pinnacle", "Pinnacle"), ("winamax_fr", "Winamax"), ("betclic", "Betclic"), ("unibet_eu", "Unibet"),
             ("williamhill", "William Hill"), ("marathonbet", "Marathon Bet"), ("betsson", "Betsson")]
    events = []
    base = datetime.now(PARIS).replace(minute=0, second=0, microsecond=0)
    n = 0
    for day in (0, 1):
        for league, ts in teams.items():
            random.shuffle(ts)
            for i in range(0, len(ts) - 1, 2):
                n += 1
                start = (base.replace(hour=random.choice([17, 19, 21])) + timedelta(days=day)).astimezone(timezone.utc)
                if start < datetime.now(timezone.utc):
                    start += timedelta(hours=6)
                ph = random.uniform(.25, .7)
                pd = random.uniform(.2, .3)
                pa = max(.05, 1 - ph - pd)
                bk = {}
                po = random.uniform(.42, .62)
                for k, t in books:
                    m = 1.03 if k == "pinnacle" else random.uniform(1.05, 1.09)
                    o = {s: round(max(1.02, 1 / (p * m) * random.uniform(.97, 1.04)), 2) for s, p in (("home", ph), ("draw", pd), ("away", pa))}
                    bk[k] = {"t": t, "h2h": o, "ou25": {"over": round(1 / (po * m) * random.uniform(.97, 1.04), 2),
                                                        "under": round(1 / ((1 - po) * m) * random.uniform(.97, 1.04), 2)}}
                if random.random() < .5:  # un bookmaker plus généreux, comme dans la réalité
                    k = random.choice([b[0] for b in books[1:]]); o = random.choice(['home', 'draw', 'away'])
                    bk[k]['h2h'][o] = round(bk[k]['h2h'][o] * 1.13, 2)
                form = lambda: [random.choice("VVNDV") for _ in range(5)]
                events.append({
                    "id": f"demo{n}", "sport": "foot", "league": league, "start": iso(start),
                    "home": ts[i], "away": ts[i + 1], "books": bk,
                    "af": {"pct": {"home": round(ph, 2), "draw": round(pd, 2), "away": round(1 - ph - pd, 2)},
                           "advice": f"Double chance : {ts[i]} ou nul", "winner": ts[i] if ph > pa else ts[i + 1],
                           "th": {"form": form(), "gf": "1.8", "ga": "1.1"}, "ta": {"form": form(), "gf": "1.3", "ga": "1.4"},
                           "cmp": {"form": {"home": "60%", "away": "40%"}, "att": {"home": "55%", "away": "45%"}},
                           "h2h": [], "injuries": {"home": [{"n": "Joueur exemple", "r": "Blessure musculaire"}], "away": []}},
                })
    return {"demo": True, "updated": iso(datetime.now(timezone.utc)), "events": events, "warnings": [],
            "credits_left": None, "af_calls": 0}


# ---------------------------------------------------------------- main
def main():
    if "--demo" in sys.argv:
        data = demo()
    else:
        import requests
        ok, fk = os.environ.get("ODDS_API_KEY"), os.environ.get("API_FOOTBALL_KEY")
        if not ok and not fk:
            print("Aucune clé API (ODDS_API_KEY / API_FOOTBALL_KEY) : rien à faire.")
            return
        prev = load_previous()
        if not odds_allowed(prev):
            print("Quota de cotes à économiser : mise à jour de l'après-midi sautée.")
            return
        s = requests.Session()
        warnings = []
        if not ok:
            warnings.append("Clé The Odds API manquante (secret ODDS_API_KEY) : sans elle, pas de cotes ni de meilleurs coups. Le plan gratuit d'API-Football ne donne pas les cotes.")
        if not fk:
            warnings.append("Secret API_FOOTBALL_KEY manquant : pas de forme ni de prédictions.")
        odds_events, left = odds_fetch(s, ok, warnings) if ok else ([], None)
        af, calls = af_fetch(s, fk, warnings, prev) if fk else ({}, 0)
        events = merge(odds_events, af)
        events.sort(key=lambda e: e["start"])
        used = None
        if left is not None and prev.get("credits_left") is not None and str(prev.get("updated", ""))[:7] == datetime.now(timezone.utc).strftime("%Y-%m"):
            used = max(0, prev["credits_left"] - left)
        data = {
            "demo": False, "updated": iso(datetime.now(timezone.utc)), "events": events, "warnings": warnings,
            "credits_left": left, "credits_per_run": used or prev.get("credits_per_run"), "af_calls": calls,
        }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"{len(data['events'])} matchs écrits dans {OUT}")
    for w in data.get("warnings", []):
        print("ATTENTION :", w)


if __name__ == "__main__":
    main()
