"""Essai : calendrier recalé, années du modèle réorganisées pour suivre une droite de l'observé actuel à la référence 2100.

    ~/Projets_data/VirtualEnv/weather_simulator_v2/bin/python figures/climat/calendrier_tracc.py

Cible d'une zone : droite entre le niveau observé 2016-2025 (E-OBS, placé en 2020,5) et la référence de 2100
(équivalent TRACC de figures/climat/retard_europe_courbes.py ; France : TRACC +3,4 K), en écart à 1976-2005.

Candidats : années 2015-2100 de MPI / ICON brut sous SSP3-7.0 et SSP5-8.5, mises en commun (deux suites météo
indépendantes). Niveau d'une année candidate : moyenne glissante 20 ans centrée de la zone qui pilote le
calendrier (fenêtre raccourcie aux bords, au moins 10 ans), et non sa propre anomalie : la variabilité
d'une année à l'autre est gardée.

Affectation : chaque année cible de 2026 à 2100 reçoit une année candidate, chacune servie au plus une fois,
en minimisant la somme des écarts de niveau (scipy linear_sum_assignment). Un seul calendrier pour toute
la carte : piloté par l'Europe (réunion pondérée des régions NEU, WCE, EEU, MED, comme
figures/climat/retard_europe_moyenne.py) ou par la France ; les autres zones suivent.

Écrit figures/climat/calendrier_tracc_<pilote>.csv, figures/climat/calendrier_tracc.png, affiche les tableaux.
"""
import sys
import warnings
from pathlib import Path as P

import numpy as np
import pandas as pd

ROOT = P(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "figures" / "climat"))
import retard_europe_courbes as C  # noqa: E402

warnings.filterwarnings("ignore")
W = {"NEU": 0.34, "WCE": 0.41, "EEU": 0.04, "MED": 0.21}  # mailles E-OBS (retard_europe_moyenne.py)
ZONES = ["Europe", "France", "NEU", "WCE", "EEU", "MED"]
CIBLES = range(2026, 2101)
SCEN = ["ssp370", "ssp585"]
REF_SCEN = "ssp370"  # scénario de la référence européenne (décidé le 10/12/2026 ; ssp585 : 34 modèles au lieu de 26)


def ref_europe():
    """Référence de l'Europe : par modèle CMIP6 sous REF_SCEN, réchauffement des quatre régions pondéré par W au
    franchissement de chaque niveau global, puis médiane et 17-83 % des modèles qui le franchissent ; ramené à
    1976-2005 par MPI-ESM1-2-HR (comme figures/climat/retard_europe_moyenne.py). Sous ssp370, 29 modèles de
    l'Atlas, dont 26 atteignent +3 °C (figures/climat/reference_scenarios.py)."""
    R = C.R
    w = pd.Series(W)
    modeles = sorted({f.name.split("_")[1] for f in (R.ATLAS / "CMIP6_tas_land").glob(f"CMIP6_*_{REF_SCEN}_*.csv")})
    rep = {}
    for mo in modeles:
        s = R.serie_atlas(mo, REF_SCEN)
        a = s - s.loc[1850:1900].mean()
        eu = (a[list(W)] * w).sum(1)
        r_eu, r_w = eu.rolling(20, center=True).mean(), a.world.rolling(20, center=True).mean()
        for _, g in R.NIVEAUX:
            idx = r_w.index[r_w >= g]
            if len(idx):
                rep[(mo, g)] = r_eu.loc[idx[0]]
    rep = pd.Series(rep)
    gcm = R.serie_atlas("MPI-ESM1-2-HR", "ssp370")
    decal = ((gcm.loc[1976:2005, list(W)].mean() - gcm.loc[1850:1900, list(W)].mean()) * w).sum()
    return [(an, rep.xs(g, level=1).median() - decal, rep.xs(g, level=1).quantile(0.17) - decal,
             rep.xs(g, level=1).quantile(0.83) - decal) for an, g in R.NIVEAUX]


def donnees():
    df = C.series()
    df.index = df.index.astype(int)
    for c in ["eobs", "ssp370", "ssp585", "ssp370_corrige"]:
        df[("Europe", c)] = sum(df[(a, c)] * w for a, w in W.items())
    anom = df - df.loc[1976:2005].mean()
    ref = C.references()
    ref["Europe"] = ref_europe()
    fin = {z: ref[z][-1][1] for z in ZONES}
    cible = {}
    for z in ZONES:
        o = anom.loc[2016:2025, (z, "eobs")].mean()
        cible[z] = pd.Series(np.interp(list(CIBLES), [2020.5, 2100], [o, fin[z]]), index=list(CIBLES))
    return anom, cible, ref


def calendrier(anom, cible, pilote):
    from scipy.optimize import linear_sum_assignment

    cand = []
    for s in SCEN:
        niv = anom[(pilote, s)].rolling(20, center=True, min_periods=10).mean()
        cand += [(s, y, niv[y]) for y in range(2015, 2101)]
    cout = np.abs(np.array([[c[2] for c in cand]]) - cible[pilote].values[:, None])
    i, j = linear_sum_assignment(cout)
    cal = pd.DataFrame([{"annee": CIBLES[a], "scenario": cand[b][0], "annee_modele": cand[b][1],
                         "niveau_modele": round(cand[b][2], 3), "cible": round(cible[pilote].iloc[a], 3)}
                        for a, b in zip(i, j)]).set_index("annee")
    return cal


def servi(anom, cal, z):
    """Série annuelle servie pour la zone z : 1976-2025 observé, puis années du calendrier."""
    obs = anom.loc[1976:2025, (z, "eobs")]
    mod = pd.Series([anom.loc[r.annee_modele, (z, r.scenario)] for r in cal.itertuples()], index=cal.index)
    return pd.concat([obs, mod])


def bilan(anom, cible, cal, pilote):
    print(f"\n== Calendrier piloté par {pilote}")
    e = cal.niveau_modele - cal.cible
    print(f"  écart de niveau pilote : moyen {e.abs().mean():.2f} K, max {e.abs().max():.2f} K "
          f"(années {list(e.abs().nlargest(3).index)})")
    print(f"  années servies : {cal.scenario.value_counts().to_dict()} ; plus ancienne {cal.annee_modele.min()}, "
          f"plus récente {cal.annee_modele.max()}")
    for d in [(2026, 2040), (2041, 2060), (2061, 2080), (2081, 2100)]:
        c = cal.loc[d[0]:d[1]]
        print(f"    {d[0]}-{d[1]} : modèle {c.annee_modele.min()}-{c.annee_modele.max()}, "
              f"SSP3-7.0 {int((c.scenario == 'ssp370').sum())}, SSP5-8.5 {int((c.scenario == 'ssp585').sum())}")
    lignes = []
    for z in ZONES:
        s = servi(anom, cal, z).rolling(20, center=True, min_periods=10).mean()
        lignes.append({"zone": z, **{f"{a}": s.loc[a] - cible[z].loc[a] for a in [2030, 2050, 2070, 2090]},
                       "cible 2100": cible[z].loc[2100]})
    print("  niveau servi (moyenne glissante 20 ans) moins cible de la zone (K) :")
    print(pd.DataFrame(lignes).set_index("zone").round(2).to_string())


def tracer(anom, cible, ref, cals):
    import matplotlib.pyplot as plt
    from matplotlib.lines import Line2D

    INK, MUTED, GRID = "#0b0b0b", "#52514e", "#e5e4e0"
    OBS, S370, S585, TGT = "#257de0", "#00b894", "#f47230", "#0b0b0b"
    fig = plt.figure(figsize=(17, 11))
    gs = fig.add_gridspec(2, 6, height_ratios=[1.25, 1], hspace=0.38, wspace=0.45, top=0.86, bottom=0.07)

    def losanges(ax, pts, ms):
        for an, v, lo, hi in pts:
            if np.isfinite(lo):
                ax.plot([an, an], [lo, hi], color=INK, lw=1.2, zorder=5)
            ax.plot(an, v, "D", ms=ms, color=INK, mec="white", mew=1.3, zorder=6)

    def style(ax):
        ax.grid(axis="y", color=GRID, lw=0.8)
        ax.spines[["top", "right"]].set_visible(False)
        ax.spines[["left", "bottom"]].set_color(MUTED)
        ax.tick_params(colors=MUTED, labelsize=8)

    cal = cals["Europe"]
    ax = fig.add_subplot(gs[0, 0:2])
    for s, c in [("ssp370", S370), ("ssp585", S585)]:
        x = cal[cal.scenario == s]
        ax.scatter(x.index, x.annee_modele, s=22, color=c, edgecolor="white", lw=0.6, zorder=3)
    ax.plot([2026, 2100], [2026, 2100], color=MUTED, lw=0.8, ls="--")
    ax.set_xlim(2024, 2102)
    ax.set_ylim(2013, 2102)
    ax.set_xlabel("Année affichée", color=MUTED, fontsize=9)
    ax.set_ylabel("Année du modèle servie", color=MUTED, fontsize=9)
    ax.set_title("Calendrier piloté par l'Europe", loc="left", fontsize=11, color=INK)
    ax.text(2030, 2095, "tiretés : même année", fontsize=8, color=MUTED)
    style(ax)

    for k, (pilote, titre) in enumerate([("Europe", "Europe, calendrier Europe"), ("France", "France, calendrier France")]):
        ax = fig.add_subplot(gs[0, 2 + 2 * k:4 + 2 * k])
        z = pilote
        c = cals[pilote]
        s = servi(anom, c, z)
        ax.plot(s.index, s, color=MUTED, lw=0.8, alpha=0.5)
        r = s.rolling(20, center=True, min_periods=10).mean()
        ax.plot(r.loc[:2025].index, r.loc[:2025], color=OBS, lw=2.4)
        ax.plot(r.loc[2025:].index, r.loc[2025:], color=INK, lw=2.4)
        brut = anom[(z, "ssp370")].rolling(20, center=True).mean()
        ax.plot(brut.index, brut, color=S370, lw=1.8)
        ax.plot(cible[z].index, cible[z], color=TGT, lw=1.2, ls=(0, (3, 2)))
        losanges(ax, ref[z], 8)
        ax.set_xlim(1975, 2102)
        ax.set_ylim(-1.2, 6)
        ax.set_title(titre, loc="left", fontsize=11, color=INK)
        style(ax)

    cal = cals["Europe"]
    for k, z in enumerate(["France", "NEU", "WCE", "EEU", "MED"]):
        ax = fig.add_subplot(gs[1, k])
        s = servi(anom, cal, z)
        r = s.rolling(20, center=True, min_periods=10).mean()
        ax.plot(s.index, s, color=MUTED, lw=0.7, alpha=0.4)
        ax.plot(r.loc[:2025].index, r.loc[:2025], color=OBS, lw=2.0)
        ax.plot(r.loc[2025:].index, r.loc[2025:], color=INK, lw=2.0)
        brut = anom[(z, "ssp370")].rolling(20, center=True).mean()
        ax.plot(brut.index, brut, color=S370, lw=1.5)
        ax.plot(cible[z].index, cible[z], color=TGT, lw=1.1, ls=(0, (3, 2)))
        losanges(ax, ref[z], 6)
        ax.set_xlim(1975, 2102)
        ax.set_ylim(-1.2, 6)
        ax.set_xticks([1980, 2020, 2060, 2100])
        ax.set_title(f"{C.NOMS[z]}\ncalendrier Europe", loc="left", fontsize=9.5, color=INK)
        style(ax)

    h = [Line2D([], [], color=OBS, lw=2.4), Line2D([], [], color=INK, lw=2.4),
         Line2D([], [], color=TGT, lw=1.2, ls=(0, (3, 2))), Line2D([], [], color=S370, lw=1.8),
         Line2D([], [], marker="o", ls="none", color=S370, mec="white"),
         Line2D([], [], marker="o", ls="none", color=S585, mec="white"),
         Line2D([], [], marker="D", ls="none", color=INK, mec="white", ms=8)]
    fig.legend(h, ["Observé E-OBS (jusqu'en 2025)", "Années servies par le calendrier (moyenne glissante 20 ans)",
                   "Cible : droite du niveau observé 2016-2025 à la référence 2100",
                   "MPI / ICON brut SSP3-7.0, calendrier d'origine", "Année tirée de SSP3-7.0",
                   "Année tirée de SSP5-8.5",
                   "Référence 2030, 2050, 2100 (médiane et 17-83 % de CMIP6) ; France : TRACC"],
               loc="upper left", bbox_to_anchor=(0.01, 0.955), ncol=3, frameon=False, fontsize=9)
    fig.suptitle("Essai de calendrier recalé : années de MPI / ICON (SSP3-7.0 et SSP5-8.5) réorganisées, écart à 1976-2005 (K)",
                 x=0.01, ha="left", fontsize=13, color=INK)
    fig.text(0.01, 0.01, "Chaque année du modèle sert au plus une fois ; niveau d'une année : moyenne glissante 20 ans de la zone "
             "pilote. Trait fin gris : année par année servie. Modèle brut (le corrigé suit le brut, voir retard_europe_courbes.png).",
             fontsize=8, color=MUTED)
    fig.savefig(ROOT / "figures/climat/calendrier_tracc.png", dpi=120)
    print("écrit figures/climat/calendrier_tracc.png")


def main():
    anom, cible, ref = donnees()
    cals = {}
    for pilote in ["Europe", "France"]:
        cal = calendrier(anom, cible, pilote)
        cal.to_csv(ROOT / f"figures/climat/calendrier_tracc_{pilote.lower()}.csv")
        bilan(anom, cible, cal, pilote)
        cals[pilote] = cal
    tracer(anom, cible, ref, cals)


if __name__ == "__main__":
    main()
