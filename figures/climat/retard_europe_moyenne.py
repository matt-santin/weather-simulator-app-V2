"""Europe entière : température moyenne annuelle de MPI / ICON (brut SSP3-7.0, SSP5-8.5, corrigé SSP3-7.0), observé, référence.

    ~/Projets_data/VirtualEnv/weather_simulator_v2/bin/python figures/climat/retard_europe_moyenne.py

« Europe » : réunion des quatre régions du GIEC AR6 NEU, WCE, EEU, MED (disjointes), dans le domaine.
Séries régionales de figures/climat/retard_europe_series.csv pondérées, pour toutes les sources, par le
nombre de mailles 0,25° où E-OBS est la source dans chaque région (même composition partout ; le brut
de chaque région reste la moyenne de ses mailles terrestres EUR-12, Afrique du Nord et Turquie comprises
pour MED).
Référence : pour chaque modèle CMIP6 de l'Atlas du GIEC, réchauffement des quatre régions (terres, vs 1850-1900)
au passage du monde à +1,5, +2, +3 °C (TRACC 2030, 2050, 2100), pondéré par les mailles E-OBS ; médiane et
fourchette 17-83 % ; ramené à 1976-2005 par le même calcul pondéré sur MPI-ESM1-2-HR (comme figures/climat/
retard_europe.py). Écrit figures/climat/retard_europe_moyenne.png et affiche les tableaux.
"""
import sys
import warnings
from pathlib import Path as P

import numpy as np
import pandas as pd
import xarray as xr

ROOT = P(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "figures" / "climat"))
import retard_europe as R  # noqa: E402
import retard_europe_courbes as C  # noqa: E402

warnings.filterwarnings("ignore")
REG = list(R.REGIONS)


def poids():
    import zarr

    polys = R.polygones()
    g = zarr.open_group(R.STORE, mode="r")
    LON, LAT = np.meshgrid(g["longitude"][:], g["latitude"][:])
    ok = g["eobs"][:] == 1
    eobs = pd.Series({a: int((R.masque(polys[a], LAT, LON) & ok).sum()) for a in REG})
    ds = xr.open_dataset(next(R.ICON.glob("sftlf_*.nc")))
    terre = ds.sftlf.values >= 50
    icon = pd.Series({a: int((R.masque(polys[a], ds.lat.values, ds.lon.values) & terre).sum()) for a in REG})
    return eobs / eobs.sum(), icon / icon.sum()


def main():
    import matplotlib.pyplot as plt
    from matplotlib.lines import Line2D

    w_obs, w_icon = poids()
    print("Poids (mailles E-OBS) : " + ", ".join(f"{a} {v:.0%}" for a, v in w_obs.items()))
    print("Poids (mailles ICON)  : " + ", ".join(f"{a} {v:.0%}" for a, v in w_icon.items()))

    df = C.series()
    df.index = df.index.astype(int)
    eu = pd.DataFrame({
        "eobs": sum(df[(a, "eobs")] * w_obs[a] for a in REG),
        "ssp370_corrige": sum(df[(a, "ssp370_corrige")] * w_obs[a] for a in REG),
        "ssp370": sum(df[(a, "ssp370")] * w_obs[a] for a in REG),
        "ssp585": sum(df[(a, "ssp585")] * w_obs[a] for a in REG),
    })
    anom = eu - eu.loc[1976:2005].mean()

    # Référence.
    modeles = sorted({f.name.split("_")[1] for f in (R.ATLAS / "CMIP6_tas_land").glob("CMIP6_*_ssp585_*.csv")})
    rep, decal_cmip = {}, {}
    for mo in modeles:
        s = R.serie_atlas(mo, "ssp585")
        a = s - s.loc[1850:1900].mean()
        a["EU"] = (a[REG] * w_obs).sum(1)
        decal_cmip[mo] = a.loc[1976:2005, "EU"].mean()
        r = a.rolling(20, center=True).mean()
        for _, g in R.NIVEAUX:
            idx = r.index[r.world >= g]
            if len(idx):
                rep[(mo, g)] = r.loc[idx[0], "EU"]
    rep = pd.Series(rep)
    gcm = R.serie_atlas("MPI-ESM1-2-HR", "ssp370")
    decal = ((gcm.loc[1976:2005, REG].mean() - gcm.loc[1850:1900, REG].mean()) * w_obs).sum()
    ref = [(an, rep.xs(g, level=1).median() - decal, rep.xs(g, level=1).quantile(0.17) - decal,
            rep.xs(g, level=1).quantile(0.83) - decal) for an, g in R.NIVEAUX]
    print(f"Décalage 1850-1900 -> 1976-2005 : MPI-ESM1-2-HR {decal:+.2f} K, médiane CMIP6 {np.median(list(decal_cmip.values())):+.2f} K")
    print("Référence (écart à 1976-2005) : " + " ; ".join(f"{an} {v:+.2f} ({lo:+.2f} à {hi:+.2f})" for an, v, lo, hi in ref))
    print("Rapport Europe / monde (médiane CMIP6) : " + " / ".join(
        f"{rep.xs(g, level=1).median() / g:.2f}" for _, g in R.NIVEAUX))

    lisse = anom.rolling(20, center=True).mean()
    print("\nRéchauffement (K, écart à 1976-2005)")
    print(pd.DataFrame({f"{a}-{b}": anom.loc[a:b].mean() for a, b in [(2006, 2025), (2016, 2025), (2041, 2060), (2081, 2100)]}).round(2).to_string())
    print("\nAnnée où la moyenne glissante 20 ans atteint la référence (année centrale)")
    for c in ["ssp370", "ssp585", "ssp370_corrige"]:
        r = lisse[c].dropna()
        print(f"  {c:15}" + "  ".join(
            f"TRACC {an} ({v:+.2f}) : {int(r.index[r >= v][0]) if (r >= v).any() else 'jamais'}" for an, v, _, _ in ref))

    INK, MUTED, GRID = "#0b0b0b", "#52514e", "#e5e4e0"
    OBS, S370, S585, CORR = "#257de0", "#00b894", "#f47230", "#006b58"
    fig, ax = plt.subplots(figsize=(12, 7))
    fins = {}
    for src, c, lab in [("eobs", OBS, "E-OBS"), ("ssp585", S585, "SSP5-8.5"), ("ssp370", S370, "SSP3-7.0")]:
        s = anom[src].dropna()
        ax.plot(s.index, s, color=c, lw=0.9, alpha=0.35)
        r = s.rolling(20, center=True).mean().dropna()
        ax.plot(r.index, r, color=c, lw=2.4)
        if src != "eobs":
            fins[lab] = r.iloc[-1]
    r = anom["ssp370_corrige"].rolling(20, center=True).mean().dropna()
    ax.plot(r.index, r, color=CORR, lw=1.8, ls=(0, (3, 2)), zorder=4)
    y85, y70 = fins["SSP5-8.5"], fins["SSP3-7.0"]
    if y85 - y70 < 0.6:
        m = (y85 + y70) / 2
        y85, y70 = m + 0.3, m - 0.3
    for lab, y in [("SSP5-8.5", y85), ("SSP3-7.0", y70)]:
        ax.text(2104, y, f"{lab} {fins[lab]:+.1f}".replace(".", ","), fontsize=10, color=INK, va="center")
    for an, v, lo, hi in ref:
        ax.plot([an, an], [lo, hi], color=INK, lw=1.4)
        ax.plot(an, v, "D", ms=9, color=INK, mec="white", mew=1.5, zorder=5)
        ax.annotate(f"{v:+.1f}".replace(".", ","), (an, v), xytext=(0, -22), textcoords="offset points",
                    ha="center", va="center", fontsize=9, color=INK)
    ax.axhline(0, color=MUTED, lw=0.8)
    ax.set_xlim(1975, 2125)
    ax.set_xticks(range(1980, 2101, 20))
    ax.set_ylim(-1.2, 6.5)
    ax.grid(axis="y", color=GRID, lw=0.8)
    ax.spines[["top", "right"]].set_visible(False)
    ax.spines[["left", "bottom"]].set_color(MUTED)
    ax.tick_params(colors=MUTED)
    ax.set_ylabel("Écart à 1976-2005 (K)", color=MUTED)
    h = [Line2D([], [], color=OBS, lw=2.4), Line2D([], [], color=S370, lw=2.4), Line2D([], [], color=S585, lw=2.4),
         Line2D([], [], color=CORR, lw=1.8, ls=(0, (3, 2))),
         Line2D([], [], marker="D", ls="none", color=INK, mec="white", ms=9)]
    ax.legend(h, ["Observé (E-OBS v33.0e)", "MPI / ICON brut, SSP3-7.0", "MPI / ICON brut, SSP5-8.5",
                  "MPI / ICON SSP3-7.0 corrigé (servi par le site)",
                  "Référence : équivalent TRACC (médiane et 17-83 % de 34 modèles CMIP6)"],
              loc="upper left", frameon=False, fontsize=9.5)
    fig.suptitle("Température moyenne annuelle, Europe (régions NEU, WCE, EEU, MED du GIEC dans le domaine)",
                 x=0.01, ha="left", fontsize=13, color=INK)
    fig.text(0.01, 0.01,
             "Trait épais : moyenne glissante 20 ans centrée ; trait fin : année par année ; chiffre en fin de courbe : moyenne 2081-2100.\n"
             "Référence : réchauffement des quatre régions au passage du monde à +1,5, +2, +3 °C (TRACC 2030, 2050, 2100), pondéré par "
             "les mailles E-OBS,\nramené à 1976-2005 par le réchauffement 1850-1900 -> 1976-2005 de MPI-ESM1-2-HR.",
             fontsize=8, color=MUTED)
    fig.tight_layout(rect=(0, 0.07, 1, 0.96))
    fig.savefig(ROOT / "figures/climat/retard_europe_moyenne.png", dpi=130)
    print("écrit figures/climat/retard_europe_moyenne.png")


if __name__ == "__main__":
    main()
