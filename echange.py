#!/usr/bin/env python3
"""Outil de calcul pour le recap des cotes boostees (lecture seule, aucun pari).

Il lit les cotes d'exchange relevees par le bot (Smarkets, branche "donnees")
et calcule les taux de conversion back et lay d'un boost.

Utilisation :
  python3 echange.py etat                      resume du dernier releve Smarkets
  python3 echange.py evenements [mot]          evenements releves (filtre optionnel)
  python3 echange.py marches "Liverpool Leeds" marches + cotes back/lay de l'evenement
  python3 echange.py conv 3.25 --lay 3.10      taux de conversion d'un lay
  python3 echange.py conv 3.25 --back 1.52     taux de conversion d'un back de l'issue inverse
  python3 echange.py seuils 3.25               cotes lay max / back min (equilibre et +2 %)
Options de conv / seuils : --mise 10 (mise sur le boost), --commission 0.03
"""
import argparse
import json
import os
import sys
import unicodedata
import urllib.request

DEPOT = "https://raw.githubusercontent.com/fortineaumartin-byte/COTE-boost-/donnees/data/"
CACHE = os.environ.get("ECHANGE_CACHE", "/tmp/echange-cache")
FICHIERS = ["smarkets-status.json", "smarkets-events.json", "smarkets-markets.json",
            "smarkets-contracts.json", "smarkets-quotes.json"]


# ---------- chargement ----------

def charger(nom):
    os.makedirs(CACHE, exist_ok=True)
    chemin = os.path.join(CACHE, nom)
    if not os.path.exists(chemin):
        with urllib.request.urlopen(DEPOT + nom, timeout=60) as r:
            data = r.read()
        with open(chemin, "wb") as f:
            f.write(data)
    with open(chemin, encoding="utf-8") as f:
        return json.load(f)


def pages(nom, cle):
    out = []
    for page in charger(nom) or []:
        if isinstance(page, dict):
            out.extend(page.get(cle, []) or [])
    return out


def quotes():
    q = {}
    for page in charger("smarkets-quotes.json") or []:
        if isinstance(page, dict):
            for k, v in page.items():
                if isinstance(v, dict):
                    q[str(k)] = v
    return q


def norm(t):
    t = unicodedata.normalize("NFKD", str(t)).encode("ascii", "ignore").decode().lower()
    return "".join(ch if ch.isalnum() else " " for ch in t)


def cote(prix):
    """Prix Smarkets en points de base (5000 = 50 %) -> cote decimale."""
    try:
        p = float(prix)
        return round(10000 / p, 2) if p > 0 else None
    except (TypeError, ValueError):
        return None


def meilleurs(q):
    """offers = ce qu'on peut BACK (prix le plus bas), bids = ce qu'on peut LAY (prix le plus haut)."""
    offers = [o for o in (q or {}).get("offers", []) if o.get("price")]
    bids = [b for b in (q or {}).get("bids", []) if b.get("price")]
    back = min(offers, key=lambda o: o["price"]) if offers else None
    lay = max(bids, key=lambda b: b["price"]) if bids else None
    return (cote(back["price"]) if back else None, back.get("quantity") if back else None,
            cote(lay["price"]) if lay else None, lay.get("quantity") if lay else None)


# ---------- commandes ----------

def cmd_etat(_):
    print(json.dumps(charger("smarkets-status.json"), ensure_ascii=False, indent=1))


def cmd_evenements(a):
    mot = norm(a.mot or "")
    for e in pages("smarkets-events.json", "events"):
        nom = e.get("name", "")
        if all(w in norm(nom) for w in mot.split()):
            print(e.get("id"), "|", e.get("start_datetime"), "|", nom, "|", e.get("type"))


def cmd_marches(a):
    mots = norm(a.match).split()
    events = [e for e in pages("smarkets-events.json", "events") if all(w in norm(e.get("name", "")) for w in mots)]
    if not events:
        print("Aucun evenement trouve pour", a.match, "(essaie les noms anglais, ex. Barcelona, Malaga)")
        return
    markets = pages("smarkets-markets.json", "markets")
    contracts = pages("smarkets-contracts.json", "contracts")
    q = quotes()
    for e in events:
        print(f"\n=== {e.get('name')} | {e.get('start_datetime')} | event {e.get('id')}")
        for m in [m for m in markets if str(m.get("event_id")) == str(e.get("id"))]:
            lignes = []
            for c in [c for c in contracts if str(c.get("market_id")) == str(m.get("id"))]:
                b, bq, l, lq = meilleurs(q.get(str(c.get("id"))))
                if b or l:
                    lignes.append(f"    {c.get('name')}: BACK {b} (qte {bq}) | LAY {l} (qte {lq})")
            if lignes:
                print(f"  -- {m.get('name')} [market {m.get('id')}]")
                print("\n".join(lignes))


def seuils(B, c=0.03):
    # Taux = gain garanti / mise sur le boost, meme base pour le lay et le back.
    eq = B / (B - 1)
    p2 = B / (B - 1.02)
    return {"lay_max_equilibre": B * (1 - c) + c, "lay_max_plus2": B * (1 - c) / 1.02 + c,
            "back_min_equilibre": 1 + (eq - 1) / (1 - c), "back_min_plus2": 1 + (p2 - 1) / (1 - c)}


def cmd_seuils(a):
    for k, v in seuils(a.B, a.commission).items():
        print(f"{k}: {v:.2f}")


def cmd_conv(a):
    B, S, c = a.B, a.mise, a.commission
    if a.lay:
        L = a.lay
        mise_lay = S * B / (L - c)
        resp = mise_lay * (L - 1)
        taux = B * (1 - c) / (L - c) - 1
        print(f"LAY a {L} : mise lay {mise_lay:.2f} EUR, responsabilite {resp:.2f} EUR, "
              f"taux {taux:+.2%} de la mise boost, gain garanti {S * taux:+.2f} EUR -> "
              f"{'RENTABLE' if taux > 0 else 'pas rentable'}")
    if a.back:
        C = a.back
        ceff = 1 + (C - 1) * (1 - c)
        mise_back = S * B / ceff
        taux = (S * B - S - mise_back) / S
        print(f"BACK inverse a {C} (effectif {ceff:.3f}) : mise {mise_back:.2f} EUR, "
              f"taux {taux:+.2%} de la mise boost, gain garanti {S * taux:+.2f} EUR -> "
              f"{'RENTABLE' if taux > 0 else 'pas rentable'}")
    if not a.lay and not a.back:
        print("Donne --lay ou --back")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = p.add_subparsers(dest="cmd", required=True)
    sp.add_parser("etat").set_defaults(f=cmd_etat)
    e = sp.add_parser("evenements"); e.add_argument("mot", nargs="?"); e.set_defaults(f=cmd_evenements)
    m = sp.add_parser("marches"); m.add_argument("match"); m.set_defaults(f=cmd_marches)
    for nom, f in (("conv", cmd_conv), ("seuils", cmd_seuils)):
        x = sp.add_parser(nom); x.add_argument("B", type=float)
        x.add_argument("--lay", type=float); x.add_argument("--back", type=float)
        x.add_argument("--mise", type=float, default=10.0); x.add_argument("--commission", type=float, default=0.03)
        x.set_defaults(f=f)
    a = p.parse_args()
    a.f(a)


if __name__ == "__main__":
    sys.exit(main())
