#!/usr/bin/env python3
"""Réapprend le modèle de risque sur les pluies récoltées et le compare au modèle en service.

Chaque journée est jugée par un modèle qui ne l'a jamais vue. Un nouveau modèle n'est proposé que s'il est
nettement meilleur, jour après jour, et s'il ne manque pas plus de pluies à nombre égal de fausses annonces.

Usage : python apprentissage/reapprendre.py <dossier des données> [--rapport F.md] [--appliquer]
  --appliquer   écrit les nouveaux coefficients dans js/nowcast.js et alertes/radar.py (si le modèle est proposé)
"""
import argparse
import re
import sys
from pathlib import Path

import numpy as np

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE / "alertes"))
import radar as R

JOURS_MIN = 10  # journées de pluie différentes avant de proposer quoi que ce soit
GROUPES_MAX = 20  # au-delà, les journées sont jugées par groupes pour garder un calcul court
MARGE = 0.02  # hausse tolérée des pluies manquées : 2 points, l'ordre de grandeur du bruit de mesure
HEURE = re.compile(r"-\(([\d.]+) \+ ([\d.]+) \*")  # correction du risque sur l'heure, dans les deux fichiers


def etendre(X):
    """Les 8 indices → les 18 entrées du modèle (voir _indices dans alertes/radar.py)."""
    t = np.broadcast_to((np.arange(1, X.shape[1] + 1) / 6)[:, None], X.shape[:2] + (1,))
    return np.concatenate([np.ones_like(t), t, X, X * t], axis=-1)


def apprendre(A, y, frein=3.0):
    """Régression logistique (Newton), avec un frein qui évite les coefficients extrêmes."""
    A, y = A.reshape(-1, A.shape[-1]), y.reshape(-1).astype(float)
    echelle = A.std(0)
    echelle[echelle < 1e-9] = 1
    A = A / echelle
    w, penal = np.zeros(A.shape[1]), np.eye(A.shape[1]) * frein
    penal[0, 0] = 0
    for _ in range(12):
        p = 1 / (1 + np.exp(-A @ w))
        w += np.linalg.solve((A.T * (p * (1 - p))) @ A + penal, A.T @ (y - p) - penal @ w)
    return w / echelle


def risques(A, w):
    return 1 / (1 + np.exp(-(A @ w)))


def correction_heure(P, pluie, sec):
    m = np.clip(P[sec].max(1), 1e-6, 1 - 1e-6)
    return apprendre(np.c_[np.ones(len(m)), np.log(m / (1 - m))], pluie[sec].any(1), 1e-3)


def bilan(P, pluie, sec):
    """Taux d'erreur pour l'heure qui vient, là où il ne pleut pas encore."""
    vient = pluie.any(1)[sec]
    sure, annonce = (P[sec] >= R.RISQUE_SUR).any(1), (P[sec] >= R.RISQUE_POSSIBLE).any(1)
    possible = annonce & ~sure

    def part(v):
        return float(v.mean()) if len(v) else float("nan")

    return {
        "erreur": float(((P - pluie) ** 2).mean()), "pluie_vient": part(vient[sure]), "averse_vient": part(vient[possible]),
        "rien_mais_pluie": part(vient[~annonce]), "manquees": part(~annonce[vient]), "pour_rien": part(annonce[~vient]),
    }


def manquees_a_egalite(P, pluie, sec, pour_rien):
    """Pluies non annoncées si l'on règle le modèle pour faire exactement ce taux de fausses annonces."""
    m, vient = P[sec].max(1), pluie.any(1)[sec]
    return float((m[vient] < np.quantile(m[~vient], 1 - pour_rien)).mean()) if vient.any() and not vient.all() else float("nan")


def charger(dossier):
    X, O, jours = [], [], []
    for f in sorted(dossier.glob("cas-*.npz")):
        d = np.load(f)
        X.append(d["X"].astype(float))
        O.append(d["O"].astype(float))
        jours += [f.name[4:12]] * len(d["X"])
    if not X:
        return None
    return np.concatenate(X), np.concatenate(O) >= R.SEUIL_PLUIE, np.array(jours)


def comparer(dossier):
    """Renvoie (texte du rapport, nouveaux coefficients ou None)."""
    recolte = charger(dossier)
    if recolte is None:
        return "# Modèle de pluie\n\nAucune pluie récoltée pour l'instant.\n", None
    X, O, jours = recolte
    A, pluie, sec = etendre(X), O[:, 1:], ~O[:, 0]
    base_A, base_y = np.empty((0,) + A.shape[1:]), np.empty((0, A.shape[1]), dtype=bool)
    if (dossier / "base.npz").exists():  # épisodes de décembre 2026 ayant servi au premier modèle
        b = np.load(dossier / "base.npz")
        base_A, base_y = etendre(b["X"].astype(float)), b["O"].astype(float)[:, 1:] >= R.SEUIL_PLUIE
    liste = np.unique(jours)
    actuel = risques(A, np.array(R.COEFFICIENTS))
    b0 = bilan(actuel, pluie, sec)
    b0["egalite"] = b0["manquees"]
    arrivees = int(pluie.any(1)[sec].sum())
    lignes = [
        "# Modèle de pluie : prévisions comparées à la réalité", "",
        f"{len(X)} situations récoltées, dont {arrivees} arrivées de pluie, sur {len(liste)} journée(s) de pluie en France et à ses abords "
        f"(du {liste[0][6:]}/{liste[0][4:6]}/{liste[0][:4]} au {liste[-1][6:]}/{liste[-1][4:6]}/{liste[-1][:4]}).", "",
    ]
    propose = False
    b1 = None
    if len(liste) >= 2:
        nouveau = np.zeros_like(actuel)
        groupe = np.searchsorted(liste, jours) % min(len(liste), GROUPES_MAX)
        for g in np.unique(groupe):
            t = groupe != g
            nouveau[~t] = risques(A[~t], apprendre(np.concatenate([base_A, A[t]]), np.concatenate([base_y, pluie[t]])))
        b1 = bilan(nouveau, pluie, sec)
        # le gain est-il régulier d'une journée à l'autre, ou dû à un seul jour chanceux ?
        gain = ((actuel - pluie) ** 2 - (nouveau - pluie) ** 2).mean(1)
        par_jour = np.array([[gain[jours == j].sum(), (jours == j).sum()] for j in liste])
        tirages = np.random.default_rng(0).integers(0, len(liste), (2000, len(liste)))
        s = par_jour[tirages].sum(1)
        gain_sur = float(np.percentile(s[:, 0] / s[:, 1], 5))
        b1["egalite"] = manquees_a_egalite(nouveau, pluie, sec, b0["pour_rien"])
        propose = len(liste) >= JOURS_MIN and gain_sur > 0 and b1["egalite"] <= b0["manquees"] + MARGE
    noms = [
        ("pluie_vient", "Risque fort (35 % et plus) : la pluie vient"), ("averse_vient", "Risque moyen (12 à 35 %) : la pluie vient"),
        ("rien_mais_pluie", "Risque bas (moins de 12 %) : il pleut quand même"), ("manquees", "Pluies non annoncées"),
        ("pour_rien", "Annonces alors qu'il ne pleut pas"),
        ("egalite", "Pluies non annoncées, à nombre égal de fausses annonces"),
    ]

    def pc(v):
        return "–" if np.isnan(v) else f"{v:.0%}".replace("%", " %")

    lignes += ["| Dans l'heure qui vient | Modèle en service | Modèle réappris |", "|---|---|---|"]
    lignes += [f"| {n} | {pc(b0[c])} | {pc(b1[c]) if b1 else '–'} |" for c, n in noms]
    lignes += [f"| Erreur globale (plus petit = mieux) | {b0['erreur']:.4f} | {f'{b1['erreur']:.4f}' if b1 else '–'} |", ""]
    if propose:
        lignes.append("**Un meilleur modèle est prêt.** Le gain est régulier d'une journée à l'autre. "
                      "Demande à Claude : « Mets à jour le modèle de pluie ».")
    elif len(liste) < JOURS_MIN:
        lignes.append(f"Trop tôt pour changer de modèle : il faut {JOURS_MIN} journées de pluie, il y en a {len(liste)}.")
    else:
        lignes.append("Le modèle en service est conservé : le modèle réappris n'est pas nettement meilleur.")
    if not propose:
        return "\n".join(lignes) + "\n", None
    w = apprendre(np.concatenate([base_A, A]), np.concatenate([base_y, pluie]))
    return "\n".join(lignes) + "\n", (np.round(w, 3), np.round(correction_heure(nouveau, pluie, sec), 2))


def appliquer(w, h):
    v = [f"{c:g}" for c in w]
    for chemin, debut, fin, marge in (("js/nowcast.js", "const COEFFICIENTS = [", "];", "  "),
                                      ("alertes/radar.py", "\nCOEFFICIENTS = [", "]\n", "    ")):
        f = RACINE / chemin
        brut = f.read_bytes().decode("utf-8")
        crlf = "\r\n" in brut
        t = brut.replace("\r\n", "\n")
        a = t.index(debut) + len(debut)
        b = t.index(fin, a)
        t = t[:a] + f"\n{marge}{', '.join(v[:10])},\n{marge}{', '.join(v[10:])},\n" + t[b:]
        t, n = HEURE.subn(f"-({h[0]:g} + {h[1]:g} *", t)
        if n != 1:
            raise SystemExit(f"{chemin} : correction du risque sur l'heure introuvable, rien n'a été écrit.")
        f.write_bytes((t.replace("\n", "\r\n") if crlf else t).encode("utf-8"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("dossier", type=Path)
    ap.add_argument("--rapport", type=Path)
    ap.add_argument("--appliquer", action="store_true")
    args = ap.parse_args()
    texte, nouveau = comparer(args.dossier)
    if args.rapport:
        args.rapport.write_text(texte, encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    print(texte)
    if args.appliquer:
        if nouveau is None:
            print("Rien à appliquer.")
        else:
            appliquer(*nouveau)
            print("Coefficients écrits. Reste à incrémenter ?v=N et VERSION, tester, puis publier.")


if __name__ == "__main__":
    main()
