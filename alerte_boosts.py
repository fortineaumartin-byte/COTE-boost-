"""
Alerte cotes boostees : surveille les pages publiques de Winamax et Unibet
et previent un canal Telegram des qu'un nouveau boost apparait.
Sans compte ni identifiant de bookmaker. Il ne clique sur rien et ne mise jamais.

  python alerte_boosts.py             surveille en continu (PC, serveur)
  python alerte_boosts.py --une-fois  un seul passage
  python alerte_boosts.py --fin 22:30 surveille jusqu'a cette heure (Paris)

Pour Betclic, il lit sur X les posts de @Betclic et @JournalDuBet (acces officiel).

Variables d'environnement : TELEGRAM_TOKEN, TELEGRAM_CHAT et X_BEARER_TOKEN (facultatif)
"""
import html
import json
import os
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

# ---------------- Reglages ----------------
INTERVALLE = 30              # secondes entre deux passages
PAUSE_REFUS = 15 * 60        # si un site refuse la page, on le laisse tranquille 15 min
# Seulement les gros boosts, du type 1,50 -> 2,00
HAUSSE_MIN = 0.30            # cote boostee au moins 30 % au-dessus de la cote normale
BOOST_MIN = 2.00             # cote boostee minimale
BOOST_MAX = 2.30             # cote boostee maximale
PAGES = {
    "Winamax": "https://www.winamax.fr/paris-sportifs/sports/100000",
    "Unibet": "https://www.unibet.fr/cotes-boostees",
}
X_RECHERCHE = '((from:JournalDuBet BOOST) OR (from:Betclic "on booste")) -is:retweet -is:reply'
X_AGE_MAX = 60               # minutes : un post plus vieux n'est pas annonce
X_APPLIS = {"B": "Betclic", "W": "Winamax", "U": "Unibet"}
MENTION = ("🔞 Interdit aux moins de 18 ans. Les jeux d'argent comportent des risques : "
           "endettement, isolement, dépendance. Aide : 09 74 75 13 13 (appel non surtaxé).")
# ------------------------------------------

MEMOIRE = Path("vus.json")   # boosts deja annonces
PARIS = ZoneInfo("Europe/Paris")
COTE = re.compile(r"^\d{1,3},\d{2}$")
HEURE = re.compile(r"(\d{1,2})[h:](\d{2})")
CB = re.compile(r"^CB\b(.*)\((\d+[.,]\d+)\s*(?:->|→)\s*(\d+[.,]\d+)"
                r"(?:\s*/\s*Mise max\s*(\d+(?:[.,]\d+)?))?[^)]*\)(.*)$", re.I)


def nombre(s):
    return float(s.replace(",", "."))


def lignes_propres(texte):
    lignes = (" ".join(l.split()) for l in texte.splitlines())
    return [l for l in lignes if l]


def date_match(quand, maintenant):
    """'19:45', 'Demain 01:00', 'A 21h00'... Sinon (compte a rebours) : aujourd'hui."""
    jour = maintenant + timedelta(days=1 if "demain" in quand.lower() else 0)
    m = re.search(r"\b(\d{1,2})/(\d{1,2})\b", quand)
    if m:
        try:
            jour = jour.replace(month=int(m[2]), day=int(m[1]))
            if jour < maintenant - timedelta(days=180):
                jour = jour.replace(year=jour.year + 1)
        except ValueError:
            pass
    h = HEURE.search(quand)
    return jour.strftime("%Y-%m-%d") + (f" {int(h[1]):02d}:{h[2]}" if h else "")


def lire_winamax(texte, maintenant):
    """Un bloc = heure / match / pari / cote normale / [nb parieurs] / cote boostee."""
    l = lignes_propres(texte)
    debuts = [i for i, x in enumerate(l) if x == "Cotes boostées"]
    if not debuts:
        return []
    l = l[debuts[-1] + 1:]
    boosts, i = [], 3
    while i < len(l) - 1:
        if COTE.match(l[i]):
            j = i + 1
            if re.fullmatch(r"[\d ]+", l[j]) and j + 1 < len(l):
                j += 1
            if COTE.match(l[j]) and nombre(l[j]) > nombre(l[i]):
                boosts.append(dict(date_match=date_match(l[i - 3], maintenant), appli="Winamax",
                                   match=l[i - 2], pari=l[i - 1], normale=nombre(l[i]),
                                   boostee=nombre(l[j]), mise_max=None))
                i = j + 1
                continue
        i += 1
    return boosts


def lire_unibet(texte, maintenant):
    """Un boost = 'CB - pari (2,55 -> 2,95 / Mise max 25 EUR)', match et heure au-dessus."""
    l = lignes_propres(texte)
    boosts = []
    for i, x in enumerate(l):
        m = CB.match(x)
        if not m:
            continue
        k = i - 1
        while k > max(0, i - 7) and not re.match(r"^(à|demain|aujourd|\w+ \d)", l[k], re.I):
            k -= 1
        trouve = HEURE.search(l[k]) is not None
        match = " ".join(l[k + 1:i]) if trouve else l[i - 1]
        boosts.append(dict(date_match=date_match(l[k] if trouve else "", maintenant), appli="Unibet",
                           match=match, pari=m[1].strip(" -"), normale=nombre(m[2]),
                           boostee=nombre(m[3]), mise_max=nombre(m[4]) if m[4] else None))
    return boosts


LECTEURS = {"Winamax": lire_winamax, "Unibet": lire_unibet}


def log(texte):
    print(datetime.now(PARIS).strftime("%H:%M:%S"), texte, flush=True)


def lire_page(page, appli):
    """Recharge la page et rend ses boosts, ou None si le site la refuse."""
    rep = page.goto(PAGES[appli], wait_until="domcontentloaded", timeout=30_000)
    if not rep or rep.status != 200:
        log(f"{appli} : page refusee (HTTP {rep.status if rep else '?'})")
        return None
    boosts, avant = [], -1
    for _ in range(20):  # 10 s maximum, on s'arrete des que la liste ne bouge plus
        page.wait_for_timeout(500)
        boosts = LECTEURS[appli](page.inner_text("body"), datetime.now(PARIS))
        if boosts and len(boosts) == avant:
            break
        avant = len(boosts)
    return boosts


def cle(b):
    return " | ".join(re.sub(r"\W+", " ", b[c]).strip().lower() for c in ("appli", "match", "pari"))


def garder(b):
    hausse = round(b["boostee"] / b["normale"] - 1, 4)
    if hausse < HAUSSE_MIN or not BOOST_MIN <= b["boostee"] <= BOOST_MAX:
        return False
    d = b["date_match"]  # match deja commence : pas d'alerte
    return len(d) < 16 or d > datetime.now(PARIS).strftime("%Y-%m-%d %H:%M")


def message(b):
    d = b["date_match"]
    quand = f"{d[8:10]}/{d[5:7]}" + (f" à {d[11:]}" if len(d) == 16 else "")
    cotes = f"{b['normale']:.2f} → {b['boostee']:.2f}".replace(".", ",")
    mise = f"\nMise max : {b['mise_max']:g} €" if b["mise_max"] else ""
    return (f"⚡ {b['appli']} : {cotes}\n{b['match']} ({quand})\n{b['pari']}{mise}\n"
            f"{PAGES[b['appli']]}\n\nLa cote peut changer ou disparaître, vérifie-la dans l'appli.\n{MENTION}")


def envoyer(texte, apercu=False):
    """True si le message est parti. Arrete le bot si le jeton ou le canal est faux."""
    # strip : un secret colle garde souvent un retour a la ligne
    jeton = os.environ.get("TELEGRAM_TOKEN", "").strip()
    canal = os.environ.get("TELEGRAM_CHAT", "").strip()
    if not jeton or not canal:
        sys.exit("Il manque TELEGRAM_TOKEN ou TELEGRAM_CHAT.")
    corps = json.dumps({"chat_id": canal, "text": texte,
                        "link_preview_options": {"is_disabled": not apercu}}).encode()
    req = urllib.request.Request(f"https://api.telegram.org/bot{jeton}/sendMessage", corps,
                                 {"Content-Type": "application/json"})
    try:
        urllib.request.urlopen(req, timeout=20).close()
        return True
    except urllib.error.HTTPError as e:
        detail = e.read().decode(errors="replace")[:200]
        if e.code in (400, 401, 403, 404):
            sys.exit(f"Telegram refuse ({e.code}) : {detail}")
        log(f"Telegram occupe ({e.code}), nouvel essai au prochain passage")
    except OSError as e:
        log(f"Telegram injoignable ({type(e).__name__}), nouvel essai au prochain passage")
    return False


def mots_match(texte):
    """Les mots qui identifient un match : 'La Corogne - Réal Madrid' -> {corogne, madrid}."""
    t = unicodedata.normalize("NFD", texte.lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    return set(re.findall(r"[a-z]{4,}", t)) - {"real", "saint", "city", "united", "club", "sporting", "racing"}


def deja_annonce(vus, prefixe, match, jour):
    """Vrai si une cle du jour, commencant par ce prefixe, parle du meme match."""
    return any(j == jour and k.startswith(prefixe) and mots_match(k[len(prefixe):]) & mots_match(match)
               for k, j in vus.items())


JDB = re.compile(r"BOOST\s+([BWU])\s*/")
BETCLIC = re.compile(r"on booste la cote\s*[«\"“]\s*(.+?)\s*[»\"”]\s*(?:à\s*(\d+[.,]\d+))?", re.I | re.S)


def message_x(post, vus, jour):
    """Texte de l'alerte et cle a retenir pour un post X, ou None s'il ne faut rien annoncer."""
    texte = re.sub(r"https?://\S+", "", html.unescape(post["text"]))
    fin = f"La cote peut changer ou disparaître, vérifie-la dans l'appli.\n{MENTION}"
    m = JDB.search(texte)
    if m:
        appli = X_APPLIS[m[1]]
        lieu = re.search(r"🏟️?\s*(.+)", texte)
        match = lieu[1].strip() if lieu else ""
        # Boost deja vu sur le site de l'appli (Winamax, Unibet) : pas de doublon
        if deja_annonce(vus, appli.lower() + " | ", match, jour):
            return None
        lien = f"https://x.com/JournalDuBet/status/{post['id']}"
        return (f"⚡ {appli} : gros boost repéré\n{match}\nPari et cote : {lien}\n"
                f"Source : @JournalDuBet\n\n{fin}", f"x {appli.lower()} | {match}")
    m = BETCLIC.search(texte)
    if m:
        cote = nombre(m[2]) if m[2] else None
        if cote and not BOOST_MIN <= cote <= BOOST_MAX:
            return None
        dispo = re.search(r"Dispo\s+([^\n/]+)", texte, re.I)
        mise = re.search(r"(\d+)\s*€", texte)
        return ("⚡ Betclic : " + (f"boost à {cote:.2f}".replace(".", ",") if cote else "gros boost") + f"\n{m[1]}"
                + (f"\nDispo {dispo[1].strip()}" if dispo else "")
                + (f"\nMise max : {mise[1]} €" if mise else "")
                + f"\nhttps://x.com/Betclic/status/{post['id']}\n\n{fin}", f"x post | {post['id']}")
    return None


def lire_x(vus):
    """Cherche les nouveaux posts sur X et les annonce. Rend le nombre de secondes a attendre ensuite."""
    jeton = os.environ.get("X_BEARER_TOKEN", "").strip()
    if not jeton:
        return 24 * 3600
    maintenant = datetime.now(PARIS)
    params = {"query": X_RECHERCHE, "max_results": 10, "tweet.fields": "created_at"}
    dernier = vus.get("_x_dernier", "")
    # L'identifiant d'un post contient sa date ; X refuse since_id au-dela de 7 jours.
    age_h = (time.time() - ((int(dernier) >> 22) / 1000 + 1288834974.657)) / 3600 if dernier else 999
    if age_h < 6 * 24:
        params["since_id"] = dernier
    else:
        debut = datetime.fromtimestamp(time.time() - X_AGE_MAX * 60, ZoneInfo("UTC"))
        params["start_time"] = debut.strftime("%Y-%m-%dT%H:%M:%SZ")
    req = urllib.request.Request("https://api.x.com/2/tweets/search/recent?" + urllib.parse.urlencode(params),
                                 headers={"Authorization": f"Bearer {jeton}"})
    try:
        with urllib.request.urlopen(req, timeout=20) as rep:
            posts = json.load(rep).get("data", [])
    except urllib.error.HTTPError as e:
        log(f"X refuse ({e.code}) : {e.read().decode(errors='replace')[:200]}")
        return PAUSE_REFUS if e.code == 429 or e.code >= 500 else 3600
    except (OSError, ValueError) as e:
        log(f"X injoignable ({type(e).__name__})")
        return INTERVALLE
    jour = maintenant.strftime("%Y-%m-%d")
    for post in sorted(posts, key=lambda q: int(q["id"])):
        date = datetime.fromisoformat(post["created_at"].replace("Z", "+00:00"))
        if maintenant - date < timedelta(minutes=X_AGE_MAX):
            alerte = message_x(post, vus, jour)
            if alerte and alerte[1] not in vus:
                if not envoyer(alerte[0], apercu=True):
                    return INTERVALLE  # Telegram en panne : on reprendra a ce post
                log(f"ALERTE X : {alerte[1]}")
                vus[alerte[1]] = jour
        vus["_x_dernier"] = post["id"]
        sauver(vus)
    return INTERVALLE


def sauver(vus):
    limite = (datetime.now(PARIS) - timedelta(days=4)).strftime("%Y-%m-%d")
    for k in [k for k, jour in vus.items() if jour < limite and k != "_x_dernier"]:
        del vus[k]
    MEMOIRE.write_text(json.dumps(vus, ensure_ascii=False, indent=0), encoding="utf-8")


def surveiller(une_fois=False, fin=None):
    from playwright.sync_api import sync_playwright
    premier = not MEMOIRE.exists()
    vus = {} if premier else json.loads(MEMOIRE.read_text(encoding="utf-8"))
    # Tout premier lancement : on retient les boosts deja en ligne sans inonder le canal.
    a_amorcer = set(PAGES) if premier else set()
    if premier:
        envoyer("✅ Alertes cotes boostées activées.\n" + MENTION)
        sauver(vus)
    pause = dict.fromkeys(PAGES, 0.0)
    pause_x = 0.0
    with sync_playwright() as pw:
        nav = pw.chromium.launch()
        ctx = nav.new_context(locale="fr-FR", timezone_id="Europe/Paris")
        while True:
            debut = time.monotonic()
            if debut >= pause_x:
                pause_x = debut + lire_x(vus) - 1
            for appli in PAGES:
                if time.monotonic() < pause[appli]:
                    continue
                page = ctx.new_page()
                try:
                    boosts = lire_page(page, appli)
                except Exception as e:
                    log(f"{appli} : erreur {type(e).__name__}")
                    continue
                finally:
                    page.close()
                if boosts is None:
                    pause[appli] = time.monotonic() + PAUSE_REFUS
                    continue
                jour = datetime.now(PARIS).strftime("%Y-%m-%d")
                for b in filter(garder, boosts):
                    k = cle(b)
                    if k not in vus:
                        # Deja annonce via X : on retient sans renvoyer
                        if appli not in a_amorcer and not deja_annonce(vus, f"x {appli.lower()} | ", b["match"], jour):
                            if not envoyer(message(b)):
                                continue
                            log(f"ALERTE {appli} : {b['pari']} {b['normale']} -> {b['boostee']}")
                        vus[k] = jour
                    elif vus[k] != jour:
                        vus[k] = jour
                    else:
                        continue
                    sauver(vus)
                if boosts:
                    a_amorcer.discard(appli)
            if une_fois or (fin and datetime.now(PARIS).strftime("%H:%M") >= fin):
                break
            time.sleep(max(0, INTERVALLE - (time.monotonic() - debut)))
        nav.close()


if __name__ == "__main__":
    args = sys.argv[1:]
    try:
        surveiller("--une-fois" in args, args[args.index("--fin") + 1] if "--fin" in args else None)
    except KeyboardInterrupt:
        pass
