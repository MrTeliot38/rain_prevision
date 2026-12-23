#!/usr/bin/env python3
"""Récolte de vraies pluies en France pour améliorer le modèle de risque.

RainViewer fournit les 2 dernières heures d'images : en se plaçant une heure ou plus en arrière, on compare
ce que le modèle voyait à ce qui est vraiment tombé ensuite. Seuls des indices chiffrés sont gardés, pas les images.
Aucune position d'utilisateur n'intervient : les points sont tirés sur une grille fixe.

Usage : python apprentissage/recolter.py <dossier des données>
"""
import json
import math
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "alertes"))
import radar as R

TUILES_X, TUILES_Y = range(62, 68), range(42, 48)  # France métropolitaine au zoom 7
MAX_ZONES = 3
PART_MIN = 0.02  # part minimale de pluie dans une zone pour qu'elle apprenne quelque chose
MAX_CAS = 400
ECHEANCES = range(1, 7)  # pas de 10 min
PAUSE = 0.75  # secondes entre deux requêtes : RainViewer en accepte 100 par minute

_lire_vite = R._lire
_prochaine = 0.0


def _lire_doucement(url):
    global _prochaine
    time.sleep(max(0, _prochaine - time.time()))
    _prochaine = time.time() + PAUSE
    try:
        return _lire_vite(url)
    except OSError:
        time.sleep(15)
        return _lire_vite(url)


def choisir_zones(hote, chemin):
    """Les zones les plus pluvieuses, sans chevauchement de leurs parties étudiées."""
    parts = {}
    for tx in TUILES_X[:-1:2]:
        for ty in TUILES_Y[:-1:2]:
            champ = R._fenetre(hote, chemin, tx, ty)
            parts[tx, ty] = float((champ > 0).mean())
    zones = sorted((z for z in parts if parts[z] >= PART_MIN), key=parts.get, reverse=True)[:MAX_ZONES]
    return [(z, parts[z]) for z in zones]


def etudier(champs, hasard):
    """Cas (indices, pluie observée) tirés d'une série d'images d'une zone."""
    cas = []
    for i in range(2, len(champs) - 6, 2):
        for x in range(76, 181, 13):
            for y in range(76, 181, 13):
                cx, cy = x + int(hasard.integers(0, 6)), y + int(hasard.integers(0, 6))
                autour = np.s_[cy - 45:cy + 45, cx - 45:cx + 45]
                if not (champs[i][autour] > 0).any() and not (champs[i + 6][autour] > 0).any():
                    continue  # ni pluie ni averse dans la région : rien à apprendre
                trois = champs[i - 2:i + 1]
                mouvements, _ = R._mouvements(trois, cx, cy)
                ici = R._echantillon(champs[i], cx, cy)
                indices = [R._indices(trois, cx, cy, mouvements, k, ici)[2:10] for k in ECHEANCES]
                cas.append((indices, [R._echantillon(champs[i + k], cx, cy) for k in (0, *ECHEANCES)]))
    return cas


def main():
    dossier = Path(sys.argv[1])
    dossier.mkdir(parents=True, exist_ok=True)
    R._lire = _lire_doucement
    meta = json.loads(R._lire(R.RAINVIEWER))
    images = meta["radar"]["past"]
    quand = datetime.fromtimestamp(images[-1]["time"], timezone.utc)
    fichier = dossier / f"cas-{quand:%Y%m%d-%H%M}.npz"
    if fichier.exists() or len(images) < 9:
        print("Déjà récolté, ou pas assez d'images.")
        return
    zones = choisir_zones(meta["host"], images[-1]["path"])
    if not zones:
        print(f"{quand:%d/%m %H:%M} UTC : pas assez de pluie en France, rien à apprendre.")
        return
    hasard = np.random.default_rng(images[-1]["time"])
    cas = []
    for (tx, ty), part in zones:
        champs = [R._fenetre(meta["host"], im["path"], tx, ty) for im in images]
        nouveaux = etudier(champs, hasard)
        print(f"Zone {tx}/{ty} : {part:.0%} de pluie, {len(nouveaux)} cas")
        cas += nouveaux
    if not cas:
        return
    if len(cas) > MAX_CAS:
        cas = [cas[i] for i in sorted(hasard.choice(len(cas), MAX_CAS, replace=False))]
    np.savez_compressed(fichier, X=np.array([c[0] for c in cas], dtype=np.float16),
                        O=np.array([c[1] for c in cas], dtype=np.float16))
    print(f"{fichier.name} : {len(cas)} cas, {fichier.stat().st_size // 1024} Ko")


if __name__ == "__main__":
    main()
