"""Contrôle 2 : coutures d'un calendrier recalé, sur les seules années SSP3-7.0 déjà corrigées.

    ~/Projets_data/VirtualEnv/weather_simulator_v2/bin/python figures/climat/coutures.py calendrier
    ~/Projets_data/VirtualEnv/weather_simulator_v2/bin/python figures/climat/coutures.py mesurer

calendrier : calendrier piloté par l'Europe (figures/climat/calendrier_tracc.py), années affichées 2027-2100,
candidats limités aux années 2027-2100 de MPI / ICON SSP3-7.0 (celles du stockage des cartes) : une permutation
des années servies aujourd'hui. Écrit figures/climat/coutures_calendrier.csv, lu par le site local quand
WSA_CALENDRIER le désigne (src/app/store.py, src/app/maps.py).

mesurer : passage du 31/12 au 1/1, sur le stockage corrigé à 0,25° (data/serve/point.zarr, cordex), pour tas,
tasmax, pr, psl, et sur le bilan hydrique précalculé des cartes (data/serve/map.zarr, cordex/soil) :
  - suite d'origine : 31/12 de l'année M, 1/1 de M + 1 ;
  - couture : 31/12 de l'année servie en Y - 1, 1/1 de l'année servie en Y, quand elles ne se suivent pas ;
  - par maille, écart quadratique moyen du saut ; sur le domaine, corrélation spatiale des anomalies des deux
    jours (anomalie : écart à la moyenne de la maille sur les 31/12 et 1/1 de 2027-2100).
Écrit figures/climat/coutures.csv et figures/climat/coutures.png.
"""
import sys
import warnings
from pathlib import Path as P

import numpy as np
import pandas as pd

ROOT = P(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "figures" / "climat"))
CAL = ROOT / "figures/climat/coutures_calendrier.csv"
STORE = ROOT / "data/serve/point.zarr"
MAPS = ROOT / "data/serve/map.zarr"
VARS = ["tas", "tasmax", "pr", "psl"]
ANS = range(2027, 2101)
CRITERE = sys.argv[2].split(",") if len(sys.argv) > 2 else ["psl", "tas"]
warnings.filterwarnings("ignore")


def calendrier():
    import calendrier_tracc as T

    T.SCEN = ["ssp370"]
    T.CIBLES = range(2027, 2101)
    anom, cible, _ = T.donnees()
    anom = anom.copy()
    # Candidats 2027-2100 seulement : calendrier() parcourt 2015-2100, les années antérieures sont rendues
    # inutilisables par un niveau infini.
    for z in T.ZONES:
        anom.loc[:2026, (z, "ssp370")] = np.nan
    cal = calendrier_permute(anom, cible)
    cal.to_csv(CAL)
    T.bilan(anom, cible, cal, "Europe")
    suit = (cal.annee_modele.diff() == 1).sum()
    print(f"\n{len(cal) - 1 - suit} coutures sur {len(cal) - 1} passages d'année ; écrit {CAL.relative_to(ROOT)}")
    print(cal.annee_modele.to_string())


def calendrier_permute(anom, cible):
    from scipy.optimize import linear_sum_assignment

    niv = anom[("Europe", "ssp370")].rolling(20, center=True, min_periods=10).mean()
    cand = [y for y in ANS]
    c = cible["Europe"].loc[list(ANS)].values
    cout = np.abs(niv.loc[cand].values[None, :] - c[:, None])
    i, j = linear_sum_assignment(cout)
    return pd.DataFrame([{"annee": ANS[a], "scenario": "ssp370", "annee_modele": cand[b],
                          "niveau_modele": round(niv.loc[cand[b]], 3), "cible": round(c[a], 3)}
                         for a, b in zip(i, j)]).set_index("annee")


def jours_fin_debut(first, annees):
    """Indices (depuis `first`) du 31/12 et du 1/1 de chaque année."""
    d31 = {a: (pd.Timestamp(a, 12, 31) - first).days for a in annees}
    d01 = {a: (pd.Timestamp(a, 1, 1) - first).days for a in annees}
    return d31, d01


def champs(groupe_path, source, var, annees, first):
    """{('31', a) | ('01', a): champ 2D float} pour les années données, lu par bandes de lignes."""
    import zarr

    arr = zarr.open_group(groupe_path, mode="r")[source][var]
    d31, d01 = jours_fin_debut(first, annees)
    idx = sorted(set(d31.values()) | set(d01.values()))
    pos = {k: n for n, k in enumerate(idx)}
    scale, fill = arr.attrs["scale_factor"], arr.attrs["_FillValue"]
    out = np.full((len(idx),) + arr.shape[1:], np.nan, dtype="float32")
    band = arr.chunks[1]
    for r in range(0, arr.shape[1], band):
        raw = arr.get_orthogonal_selection((idx, slice(r, r + band), slice(None)))
        v = raw.astype("float32") * scale
        v[raw == fill] = np.nan
        out[:, r:r + band] = v
    res = {}
    for a in annees:
        res[("31", a)] = out[pos[d31[a]]]
        res[("01", a)] = out[pos[d01[a]]]
    return res


def mesurer():
    cal = pd.read_csv(CAL, index_col="annee").annee_modele
    servi = {y: int(cal[y]) for y in ANS}
    nat = [(m, m + 1) for m in range(2027, 2100)]
    cou = [(servi[y - 1], servi[y]) for y in range(2028, 2101) if servi[y] != servi[y - 1] + 1]
    print(f"{len(cou)} coutures, {len(nat)} passages d'origine")
    sources = [(STORE, "cordex", v, pd.Timestamp(1970, 1, 1)) for v in VARS]
    sources.append((MAPS, "cordex", "soil", pd.Timestamp(2027, 1, 1)))
    lignes, cartes, corrs = [], {}, {}
    for path, src, var, first in sources:
        f = champs(path, src, var, list(ANS), first)
        clim = np.nanmean([f[k] for k in f], axis=0)
        sd = np.nanstd([f[k] for k in f], axis=0)
        ok = np.isfinite(clim) & (sd > 0)

        def stats(paires):
            d = np.array([f[("01", b)] - f[("31", a)] for a, b in paires])
            rms = np.sqrt(np.nanmean(d ** 2, axis=0))
            r = []
            for a, b in paires:
                x, y = (f[("31", a)] - clim)[ok], (f[("01", b)] - clim)[ok]
                m = np.isfinite(x) & np.isfinite(y)
                r.append(np.corrcoef(x[m], y[m])[0, 1])
            return rms, np.array(r)

        rn, cn = stats(nat)
        rc, cc = stats(cou)
        cartes[var] = (rn, rc, ok)
        corrs[var] = (cn, cc)
        lignes.append({"variable": var, "saut_origine": np.nanmedian(rn[ok]), "saut_couture": np.nanmedian(rc[ok]),
                       "rapport_median": np.nanmedian((rc / rn)[ok]),
                       "corr_origine": np.median(cn), "corr_couture": np.median(cc)})
        print(f"{var} ok", flush=True)
    t = pd.DataFrame(lignes).set_index("variable")
    t.to_csv(ROOT / "figures/climat/coutures.csv", float_format="%.3f")
    print("\nSaut du 31/12 au 1/1 : écart quadratique moyen par maille (médiane des mailles), unité de la variable ;"
          "\ncorrélation spatiale des anomalies des deux jours (médiane des passages)")
    print(t.round(2).to_string())
    tracer(cartes, corrs, len(cou))


def analogue():
    """Coupure sur un jour analogue : pour chaque couture (année A puis année B), jour de coupure d entre le 1/12 de A
    et le 31/1 de B (même date du calendrier des deux côtés : A jusqu'à d, B à partir de d + 1) qui maximise la
    corrélation spatiale des anomalies de pression mer entre le jour d de A et le jour d + 1 de B. Mesure ensuite le
    saut à la coupure retenue, comparé au 1/1 et aux passages d'origine."""
    import zarr

    cal = pd.read_csv(CAL, index_col="annee").annee_modele
    servi = {y: int(cal[y]) for y in ANS}
    cou = [(y, servi[y - 1], servi[y]) for y in range(2028, 2101) if servi[y] != servi[y - 1] + 1]
    e = pd.Timestamp(1970, 1, 1)
    # Fenêtre : décalages de -31 (1/12 de A) à +30 (31/1 de B) autour du 31/12 ; jour d dans A, d + 1 dans B.
    dec = range(-31, 31)
    def jour(a, k):  # le jour du 31/12 de a décalé de k jours
        return (pd.Timestamp(a, 12, 31) + pd.Timedelta(days=k) - e).days
    besoin = sorted({jour(a, k) for _, a, b in cou for k in dec} | {jour(b - 1, k + 1) for _, a, b in cou for k in dec}
                    | {jour(m, 0) for m in range(2027, 2100)} | {jour(m, 1) for m in range(2027, 2100)})
    besoin = [k for k in besoin if k <= jour(2100, 0)]  # le stockage s'arrête au 31/12/2100
    g = zarr.open_group(STORE, mode="r")
    res = {}
    for var in ["psl", "tas", "tasmax"]:
        arr = g["cordex"][var]
        scale, fill = arr.attrs["scale_factor"], arr.attrs["_FillValue"]
        out = np.full((len(besoin),) + arr.shape[1:], np.nan, dtype="float32")
        band = arr.chunks[1]
        for r in range(0, arr.shape[1], band):
            raw = arr.get_orthogonal_selection((besoin, slice(r, r + band), slice(None)))
            v = raw.astype("float32") * scale
            v[raw == fill] = np.nan
            out[:, r:r + band] = v
        pos = {k: n for n, k in enumerate(besoin)}
        # Anomalie : écart à la moyenne de la maille pour la même date (moyenne sur toutes les années lues),
        # approchée par la moyenne glissante de 15 jours de la climatologie des jours lus.
        doy = np.array([(e + pd.Timedelta(days=int(k))).dayofyear for k in besoin])
        doy = np.where(doy > 300, doy - 366, doy)
        clim = {}
        for d0 in np.unique(doy):
            m = np.abs(doy - d0) <= 7
            clim[d0] = np.nanmean(out[m], axis=0)
        anom = out - np.stack([clim[d] for d in doy])
        res[var] = (out, anom, pos)
        print(f"{var} lu", flush=True)
    out, anom, pos = res["psl"]
    ok = np.isfinite(anom).all(axis=0) & np.isfinite(res["tas"][1]).all(axis=0)

    def corr(x, y):
        x, y = x[ok], y[ok]
        x, y = x - x.mean(), y - y.mean()
        return float((x * y).sum() / np.sqrt((x * x).sum() * (y * y).sum()))

    lignes = []
    for y, a, b in cou:
        # Critère : corrélation des anomalies de pression + celle des anomalies de température (CRITERE).
        cs = [sum(corr(res[v][1][pos[jour(a, k)]], res[v][1][pos[jour(b - 1, k + 1)]]) for v in CRITERE) / len(CRITERE)
              if jour(a, k) in pos and jour(b - 1, k + 1) in pos else -9 for k in dec]
        kb = int(np.argmax(cs))
        ligne = {"annee": y, "A": a, "B": b, "decalage": dec[kb],
                 "corr_psl_1janv": corr(anom[pos[jour(a, 0)]], anom[pos[jour(b - 1, 1)]]),
                 "corr_psl_analogue": corr(anom[pos[jour(a, dec[kb])]], anom[pos[jour(b - 1, dec[kb] + 1)]]),
                 "corr_tas_1janv": corr(res["tas"][1][pos[jour(a, 0)]], res["tas"][1][pos[jour(b - 1, 1)]]),
                 "corr_tas_analogue": corr(res["tas"][1][pos[jour(a, dec[kb])]], res["tas"][1][pos[jour(b - 1, dec[kb] + 1)]])}
        for var in ["psl", "tas", "tasmax"]:
            o, an, p = res[var]
            m = np.isfinite(o[pos[jour(a, 0)]])
            for nom, k in [("1janv", 0), ("analogue", dec[kb])]:
                d = o[p[jour(b - 1, k + 1)]] - o[p[jour(a, k)]]
                ligne[f"saut_{var}_{nom}"] = float(np.sqrt(np.nanmean(d[m] ** 2)))
        lignes.append(ligne)
    t = pd.DataFrame(lignes).set_index("annee")
    nat = {}
    for var in ["psl", "tas", "tasmax"]:
        o, an, p = res[var]
        m = np.isfinite(o[p[jour(2027, 0)]])
        nat[var] = np.median([np.sqrt(np.nanmean((o[p[jour(mm, 1)]] - o[p[jour(mm, 0)]])[m] ** 2)) for mm in range(2027, 2100)])
        nat[f"corr_{var}"] = np.median([corr(an[p[jour(mm, 0)]], an[p[jour(mm, 1)]]) for mm in range(2027, 2100)])
    print("critère :", "+".join(CRITERE))
    t.to_csv(ROOT / "figures/climat/coutures_analogue.csv", float_format="%.3f")
    print(f"\nCoupure sur jour analogue de pression (fenêtre 1/12 - 31/1), {len(t)} coutures ; médianes :")
    print(f"  corrélation pression : 1/1 {t.corr_psl_1janv.median():.2f}, analogue {t.corr_psl_analogue.median():.2f} "
          f"(min {t.corr_psl_analogue.min():.2f}), passages d'origine {nat['corr_psl']:.2f}")
    print(f"  corrélation température : 1/1 {t.corr_tas_1janv.median():.2f}, analogue {t.corr_tas_analogue.median():.2f} "
          f"(min {t.corr_tas_analogue.min():.2f}), passages d'origine {nat['corr_tas']:.2f}")
    for var in ["psl", "tas", "tasmax"]:
        print(f"  saut {var} (écart quadratique moyen sur le domaine) : 1/1 {t[f'saut_{var}_1janv'].median():.2f}, "
              f"analogue {t[f'saut_{var}_analogue'].median():.2f}, origine {nat[var]:.2f}")
    print("  décalage retenu (jours depuis le 31/12) :", t.decalage.describe()[["min", "50%", "max"]].to_dict())


def tracer(cartes, corrs, n):
    import matplotlib.pyplot as plt
    import zarr

    INK, MUTED, GRID = "#0b0b0b", "#52514e", "#e5e4e0"
    ORIG, COUT = "#257de0", "#f47230"
    g = zarr.open_group(STORE, mode="r")
    lat, lon = g["latitude"][:], g["longitude"][:]
    noms = {"tas": "Température moyenne", "tasmax": "Tx", "pr": "Pluie", "psl": "Pression mer", "soil": "Eau du sol (cartes)"}
    fig, axes = plt.subplots(2, 5, figsize=(20, 8.5), gridspec_kw={"height_ratios": [1.2, 1]})
    for k, v in enumerate(noms):
        rn, rc, ok = cartes[v]
        ax = axes[0, k]
        q = np.where(ok, rc / rn, np.nan)
        im = ax.pcolormesh(lon, lat, q, cmap="Oranges", vmin=1, vmax=3, shading="auto")
        ax.set_title(f"{noms[v]}\nsaut aux coutures / saut d'origine", fontsize=10, color=INK)
        ax.set_aspect(1.5)
        ax.tick_params(colors=MUTED, labelsize=8)
        fig.colorbar(im, ax=ax, shrink=0.8)
        ax = axes[1, k]
        cn, cc = corrs[v]
        bins = np.linspace(-1, 1, 41)
        ax.hist(cn, bins, color=ORIG, alpha=0.8, label="31/12 -> 1/1 d'origine")
        ax.hist(cc, bins, color=COUT, alpha=0.8, label=f"coutures ({n})")
        ax.set_xlabel("corrélation spatiale des anomalies", color=MUTED, fontsize=9)
        ax.spines[["top", "right"]].set_visible(False)
        ax.tick_params(colors=MUTED, labelsize=8)
        ax.grid(axis="y", color=GRID, lw=0.8)
        if k == 0:
            ax.legend(frameon=False, fontsize=9)
    fig.suptitle("Coutures du calendrier recalé (années SSP3-7.0 réordonnées, 2027-2100) : passage du 31/12 au 1/1",
                 x=0.01, ha="left", fontsize=13, color=INK)
    fig.tight_layout(rect=(0, 0, 1, 0.95))
    fig.savefig(ROOT / "figures/climat/coutures.png", dpi=110)
    print("écrit figures/climat/coutures.png")


if __name__ == "__main__":
    {"calendrier": calendrier, "mesurer": mesurer, "analogue": analogue}[sys.argv[1]]()
