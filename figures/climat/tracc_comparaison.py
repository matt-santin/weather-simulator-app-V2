"""Simulation servie face aux fiches régionales TRACC 2050 de Météo-France (France hexagonale, sans la Corse).

Fiches « Vivre en <région> en 2050 selon la TRACC » (drias/, relevées dans drias/releve/) : écart de la
température moyenne d'été (JJA) et d'hiver (DJF) par département, médiane et étendue de 17 simulations
Explore2-ADAMONT prises au niveau France +2,7 °C (+2,1 °C par rapport à 1976-2005) ; indicateurs régionaux
(jours Tx ≥ 35 °C, définition DRIAS TX35D ; nuits Tn > 20 °C, cumuls de pluie d'été et d'hiver, pluie maximale de l'année).

Nos valeurs, moyennes de surface sur les mailles dont le centre est dans le département ou la région
(maille la plus proche si aucune), écarts à notre propre 1976-2005, sur deux fenêtres :
  date   2041-2060, centrée sur 2050 : compare à date, mesure le retard du modèle ;
  niveau 20 ans centrés sur l'année où notre moyenne France glissante sur 20 ans atteint +2,1 °C :
         compare à niveau égal, comme la TRACC.
Températures à 0,1° (cordex010), pluie à 0,25° (cordex). Hiver : décembre compté dans l'hiver suivant.
Le modèle est lu dans le stockage (france_agregats.modele) et nomme les sorties.

Contours : data/fixed/departements.geojson (france-geojson, version simplifiée, dérivée d'ADMIN EXPRESS de
l'IGN, Licence Ouverte).
Écrit figures/climat/tracc_departements_<modèle>.csv et tracc_regions_<modèle>.csv.
    PYTHONPATH=figures/climat ~/Projets_data/VirtualEnv/weather_simulator_v2/bin/python figures/climat/tracc_comparaison.py
"""
import json
import warnings
from pathlib import Path as P

import numpy as np
import pandas as pd
import xarray as xr
from matplotlib.path import Path

from france_agregats import Z, modele

warnings.filterwarnings("ignore")
ROOT = P(__file__).resolve().parents[2]
REL = ROOT / "drias" / "releve"
DEP = ROOT / "data" / "fixed" / "departements.geojson"
TAG = modele()
BOX = dict(latitude=slice(51.6, 42.2), longitude=slice(-5.2, 8.4))  # hexagone seul
REF = (1976, 2005)
NIVEAU = 2.1  # TRACC 2050, France, par rapport à 1976-2005


def masques(lat, lon, deps):
    """Poids de surface par département sur une grille ; maille la plus proche si aucun centre dedans."""
    lo, la = np.meshgrid(lon, lat)
    pts = np.c_[lo.ravel(), la.ravel()]
    w = np.cos(np.deg2rad(la)).ravel()
    out = {}
    for code, polys in deps.items():
        m = np.zeros(len(pts), bool)
        for p in polys:
            m |= Path(p).contains_points(pts)
        if not m.any():
            c = np.concatenate(polys).mean(0)
            m[np.argmin(((pts - c) ** 2).sum(1))] = True
        out[code] = (w * m).reshape(lo.shape)
    return out


def contours():
    deps = {}
    for f in json.load(open(DEP))["features"]:
        g = f["geometry"]
        rings = [g["coordinates"][0]] if g["type"] == "Polygon" else [p[0] for p in g["coordinates"]]
        deps[f["properties"]["code"]] = [np.array(r) for r in rings]
    return deps


def saisons(da):
    """Moyennes (ou sommes) par année et saison, et indicateurs annuels, par maille."""
    t = da.time
    hiver = (t.dt.year + (t.dt.month == 12)).where(t.dt.month.isin([12, 1, 2]))
    ete = t.dt.year.where(t.dt.month.isin([6, 7, 8]))
    return hiver, ete


def moyenne(arr, w):
    """arr (annee, lat, lon), w (lat, lon) : moyenne pondérée, mailles valides seulement."""
    ok = np.isfinite(arr).all(0) & (w > 0)
    ww = np.where(ok, w, 0)
    return np.nansum(arr * ww, (1, 2)) / ww.sum()


def charge(groupe, var):
    da = xr.open_zarr(ROOT / Z, group=groupe, consolidated=False)[var].sel(**BOX)
    return da.astype("float32").load()


if __name__ == "__main__":
    deps = contours()
    tab = pd.read_csv(REL / "departements_2050.tsv", sep="\t", dtype={"code": str})
    reg_of = dict(zip(tab.code, tab.region))
    deps = {c: p for c, p in deps.items() if c in reg_of}

    annees = np.arange(1971, 2101)
    series = {}  # (nom) -> DataArray (annee, lat, lon)

    tas = charge("cordex010", "tas")
    h, e = saisons(tas)
    series["tas_DJF"] = tas.groupby(h.rename("annee")).mean().sel(annee=annees)
    series["tas_JJA"] = tas.groupby(e.rename("annee")).mean().sel(annee=annees)
    series["tas_AN"] = tas.groupby(tas.time.dt.year.rename("annee")).mean().sel(annee=annees)
    g010 = (tas.latitude.values, tas.longitude.values)
    del tas
    tx = charge("cordex010", "tasmax")
    series["tx35"] = (tx >= 35).where(tx.notnull()).groupby(tx.time.dt.year.rename("annee")).sum(min_count=1).sel(annee=annees)
    del tx
    tn = charge("cordex010", "tasmin")
    series["tn20"] = (tn > 20).where(tn.notnull()).groupby(tn.time.dt.year.rename("annee")).sum(min_count=1).sel(annee=annees)
    del tn
    pr = charge("cordex", "pr")
    h, e = saisons(pr)
    series["pr_DJF"] = pr.groupby(h.rename("annee")).sum(min_count=1).sel(annee=annees)
    series["pr_JJA"] = pr.groupby(e.rename("annee")).sum(min_count=1).sel(annee=annees)
    series["rx1d"] = pr.groupby(pr.time.dt.year.rename("annee")).max().sel(annee=annees)
    g025 = (pr.latitude.values, pr.longitude.values)
    del pr
    print("séries par maille faites", flush=True)

    m010, m025 = masques(*g010, deps), masques(*g025, deps)
    regions = sorted(set(reg_of.values()))
    r010 = {r: sum(m010[c] for c in deps if reg_of[c] == r) for r in regions}
    r025 = {r: sum(m025[c] for c in deps if reg_of[c] == r) for r in regions}
    france = sum(m010.values())

    # Fenêtre au niveau +2,1 °C : moyenne France annuelle, glissante sur 20 ans centrée.
    fr = pd.Series(moyenne(series["tas_AN"].values, france), annees)
    fr -= fr.loc[REF[0]:REF[1]].mean()
    glis = fr.rolling(20, center=True).mean()
    an_niv = int(glis[glis >= NIVEAU].index[0])
    FEN = {"date": (2041, 2060), "niveau": (an_niv - 10, an_niv + 9)}
    print(f"{TAG} : niveau +{NIVEAU} °C atteint en {an_niv}, fenêtre {FEN['niveau']}", flush=True)

    def stats(nom, w):
        s = pd.Series(moyenne(series[nom].values, w), annees)
        ref = s.loc[REF[0]:REF[1]].mean()
        return ref, {k: s.loc[a:b].mean() for k, (a, b) in FEN.items()}

    lignes = []
    for c in sorted(deps):
        row = {"code": c, "region": reg_of[c], "mailles": int((m010[c] > 0).sum())}
        for sai in ("JJA", "DJF"):
            ref, f = stats(f"tas_{sai}", m010[c])
            for k, v in f.items():
                row[f"{sai}_{k}"] = round(v - ref, 2)
        lignes.append(row)
    dep = pd.DataFrame(lignes)
    dep.to_csv(ROOT / f"figures/climat/tracc_departements_{TAG}.csv", index=False)

    lignes = []
    for r in regions:
        for ind, w, rel in [("TX35D_jours", r010[r], False), ("TR_nuits", r010[r], False),
                            ("RR_JJA_mm_pct", r025[r], True), ("RR_DJF_mm_pct", r025[r], True),
                            ("Rx1D_mm_pct", r025[r], True)]:
            nom = {"TX35D_jours": "tx35", "TR_nuits": "tn20", "RR_JJA_mm_pct": "pr_JJA",
                   "RR_DJF_mm_pct": "pr_DJF", "Rx1D_mm_pct": "rx1d"}[ind]
            ref, f = stats(nom, w)
            row = {"region": r, "indicateur": ind, "ref": round(ref, 1)}
            for k, v in f.items():
                row[k] = round(100 * (v / ref - 1), 0) if rel else round(v, 1)
            lignes.append(row)
    reg = pd.DataFrame(lignes)
    reg.to_csv(ROOT / f"figures/climat/tracc_regions_{TAG}.csv", index=False)
    print("écrit", f"tracc_departements_{TAG}.csv", f"tracc_regions_{TAG}.csv")
