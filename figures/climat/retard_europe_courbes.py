"""Carte : température moyenne annuelle par région d'Europe, MPI / ICON (SSP3-7.0 et SSP5-8.5), observé, référence.

    ~/Projets_data/VirtualEnv/weather_simulator_v2/bin/python figures/climat/retard_europe_courbes.py

Régions de référence du GIEC AR6 (NEU, WCE, EEU, MED) et France métropolitaine. Écarts à 1976-2005.
  - MPI / ICON brut, moyennes mensuelles (data/cordex/niveaux/icon), historical puis ssp370 ou ssp585,
    mailles terrestres (sftlf >= 50 %) dans la région et dans le domaine EUR-12 ;
  - MPI / ICON SSP3-7.0 corrigé, servi par le site (groupe cordex de data/serve/point.zarr), mêmes
    mailles que l'observé, en pointillés vert foncé ;
  - observé : E-OBS v33.0e à 0,25° (groupe era5 de data/serve/point.zarr, mailles où E-OBS est la source),
    1976-2025 ;
  - référence : équivalent TRACC de la région (figures/climat/retard_europe.py, partie B) : médiane et
    fourchette 17-83 % de 34 modèles CMIP6 au passage du monde à +1,5, +2, +3 °C (2030, 2050, 2100),
    ramenée à 1976-2005 par le réchauffement 1850-1900 -> 1976-2005 de la région dans MPI-ESM1-2-HR,
    comme pour les années du tableau ; France : TRACC (+1,4, +2,1, +3,4 K).
Séries annuelles en cache dans figures/climat/retard_europe_series.csv (supprimer pour recalculer).
Écrit figures/climat/retard_europe_courbes.png.
"""
import sys
import warnings
from pathlib import Path as P

import numpy as np
import pandas as pd
import xarray as xr

ROOT = P(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "figures" / "climat"))
sys.path.insert(0, str(ROOT / "figures" / "choix_modele"))
import retard_europe as R  # noqa: E402
from cmip6_test import masque_france  # noqa: E402

warnings.filterwarnings("ignore")
CACHE = ROOT / "figures/climat/retard_europe_series.csv"
ZONES = ["NEU", "WCE", "EEU", "MED", "France"]
NOMS = {**R.REGIONS, "France": "France métropolitaine"}
TRACC_FR = [1.4, 2.1, 3.4]


def moyennes_store(groupe, annees):
    """Moyennes annuelles de tas du groupe du stockage, par zone, sur les mailles où E-OBS est la source."""
    import zarr

    polys = R.polygones()
    g = zarr.open_group(R.STORE, mode="r")
    LON, LAT = np.meshgrid(g["longitude"][:], g["latitude"][:])
    ok = g["eobs"][:] == 1
    masques = {z: (masque_france(LAT, LON, ok) if z == "France" else R.masque(polys[z], LAT, LON) & ok) for z in ZONES}
    ans = pd.to_datetime(g[groupe]["time"][:], unit="D").year.values
    t = np.where((ans >= annees[0]) & (ans <= annees[-1]))[0]
    t0, t1 = t[0], t[-1] + 1
    ans = ans[t0:t1]
    somme = {z: np.zeros(len(annees)) for z in ZONES}
    nb = {z: 0 for z in ZONES}
    tas = g[groupe]["tas"]
    for i in range(0, LAT.shape[0], 8):
        if not ok[i:i + 8].any():
            continue
        x = tas[t0:t1, i:i + 8, :].astype("float32")
        x[x == -32768] = np.nan
        x *= 0.01
        moy = np.stack([np.nanmean(x[ans == a], 0) for a in annees])  # (an, lignes, colonnes)
        for z in ZONES:
            mz = masques[z][i:i + 8]
            if mz.any():
                somme[z] += moy[:, mz].sum(1)
                nb[z] += int(mz.sum())
        print(f"  {groupe} lignes {i}", end="\r", flush=True)
    return {z: pd.Series(somme[z] / nb[z], index=list(annees)) for z in ZONES}


def series():
    if CACHE.exists():
        df = pd.read_csv(CACHE, header=[0, 1], index_col=0)
        df.index = df.index.astype(int)
        if ("France", "ssp370_corrige") not in df.columns:
            # SSP3-7.0 corrigé servi par le site (groupe cordex), mêmes mailles que l'observé.
            for z, v in moyennes_store("cordex", range(1976, 2101)).items():
                df[(z, "ssp370_corrige")] = v
            df.to_csv(CACHE, float_format="%.3f")
        return df

    polys = R.polygones()
    cols = {}
    # Modèle.
    terre = xr.open_dataset(next(R.ICON.glob("sftlf_*.nc"))).sftlf.values >= 50
    for exp in ["ssp370", "ssp585"]:
        ds = xr.open_mfdataset(sorted(R.ICON.glob("tas_*_historical_*_mon_*.nc"))
                               + sorted(R.ICON.glob(f"tas_*_{exp}_*_mon_*.nc")), combine="by_coords")
        jm = ds.tas.time.dt.days_in_month
        an = ((ds.tas * jm).groupby("time.year").sum() / jm.groupby("time.year").sum()).load()
        y, x = ds.tas.dims[-2:]
        lat, lon = ds.lat.values, ds.lon.values
        for z in ZONES:
            m = (masque_france(lat, lon, terre) if z == "France" else R.masque(polys[z], lat, lon) & terre)
            s = an.where(xr.DataArray(m, dims=(y, x))).mean((y, x)).to_series().loc[1976:2100]
            cols[(z, exp)] = s
        print(exp, "ok", flush=True)
    # Observé.
    for z, v in moyennes_store("era5", range(1976, 2026)).items():
        cols[(z, "eobs")] = v
    df = pd.DataFrame(cols)
    df.to_csv(CACHE, float_format="%.3f")
    return pd.read_csv(CACHE, header=[0, 1], index_col=0)


def references():
    """Par zone : [(année, médiane, bas, haut)] en écart à 1976-2005."""
    modeles = sorted({f.name.split("_")[1] for f in (R.ATLAS / "CMIP6_tas_land").glob("CMIP6_*_ssp585_*.csv")})
    rep = {}
    for mo in modeles:
        s = R.serie_atlas(mo, "ssp585")
        r = (s - s.loc[1850:1900].mean()).rolling(20, center=True).mean()
        for an, g in R.NIVEAUX:
            idx = r.index[r.world >= g]
            if len(idx):
                rep[(mo, g)] = r.loc[idx[0], list(R.REGIONS)]
    rep = pd.DataFrame(rep).T
    rep.index.names = ["modele", "niveau"]
    gcm = R.serie_atlas("MPI-ESM1-2-HR", "ssp370")
    decal = gcm.loc[1976:2005, list(R.REGIONS)].mean() - gcm.loc[1850:1900, list(R.REGIONS)].mean()
    q = rep.groupby(level="niveau").quantile([0.17, 0.5, 0.83])
    out = {a: [(an, q.loc[(g, 0.5), a] - decal[a], q.loc[(g, 0.17), a] - decal[a], q.loc[(g, 0.83), a] - decal[a])
               for an, g in R.NIVEAUX] for a in R.REGIONS}
    out["France"] = [(an, v, np.nan, np.nan) for (an, _), v in zip(R.NIVEAUX, TRACC_FR)]
    return out


def tracer():
    import matplotlib.pyplot as plt
    from matplotlib.patches import ConnectionPatch

    df = series()
    df.index = df.index.astype(int)
    ref = references()
    anom = df - df.loc[1976:2005].mean()

    INK, MUTED, GRID, LAND = "#0b0b0b", "#52514e", "#e5e4e0", "#ecebe7"
    OBS, S370, S585 = "#257de0", "#00b894", "#f47230"

    fig = plt.figure(figsize=(18, 13.5))
    carte = fig.add_axes([0.27, 0.24, 0.46, 0.62])
    ds = xr.open_dataset(next(R.ICON.glob("sftlf_*.nc")))
    carte.contourf(ds.lon, ds.lat, ds.sftlf, levels=[50, 101], colors=[LAND])
    polys = R.polygones()
    for a, rings in polys.items():
        for r in rings:
            r = np.asarray(r)
            carte.plot(r[:, 0], r[:, 1], color=MUTED, lw=1.0, ls="--")
    carte.set_xlim(-12, 50)
    carte.set_ylim(33, 72)
    carte.set_aspect(1.6)
    carte.axis("off")

    # Position des encadrés (fraction de la figure) et point d'ancrage sur la carte (lon, lat).
    places = {
        "NEU": ([0.04, 0.60, 0.22, 0.21], (15, 63), (1, 0.5)),
        "EEU": ([0.76, 0.60, 0.22, 0.21], (44, 55), (0, 0.5)),
        "France": ([0.04, 0.29, 0.22, 0.21], (2.5, 46.8), (1, 0.5)),
        "WCE": ([0.76, 0.29, 0.22, 0.21], (12, 50), (0, 0.5)),
        "MED": ([0.39, 0.065, 0.22, 0.16], (20, 39), (0.5, 1)),
    }
    for z, (pos, ancre, bord) in places.items():
        ax = fig.add_axes(pos)
        ax.set_facecolor("white")
        fins = {}
        for src, c, lab in [("eobs", OBS, "E-OBS"), ("ssp585", S585, "SSP5-8.5"), ("ssp370", S370, "SSP3-7.0")]:
            s = anom[(z, src)].dropna()
            ax.plot(s.index, s, color=c, lw=0.8, alpha=0.35)
            r = s.rolling(20, center=True).mean().dropna()
            ax.plot(r.index, r, color=c, lw=2.2)
            if src != "eobs":
                fins[lab] = r.iloc[-1]
        s = anom[(z, "ssp370_corrige")].dropna()
        r = s.rolling(20, center=True).mean().dropna()
        ax.plot(r.index, r, color="#006b58", lw=1.6, ls=(0, (3, 2)), zorder=4)
        # Étiquettes de fin (moyenne 2081-2100), à droite du losange de 2100, écartées si elles se touchent.
        y85, y70 = fins["SSP5-8.5"], fins["SSP3-7.0"]
        if y85 - y70 < 1.5:
            m = (y85 + y70) / 2
            y85, y70 = m + 0.75, m - 0.75
        for lab, y in [("SSP5-8.5", y85), ("SSP3-7.0", y70)]:
            ax.text(2105, y, f"{lab}\n{fins[lab]:+.1f}".replace(".", ","), fontsize=8, color=INK, va="center")
        for an, v, lo, hi in ref[z]:
            if np.isfinite(lo):
                ax.plot([an, an], [lo, hi], color=INK, lw=1.2)
            ax.plot(an, v, "D", ms=7, color=INK, mec="white", mew=1.5, zorder=5)
        ax.axhline(0, color=MUTED, lw=0.7)
        ax.set_xlim(1975, 2128)
        ax.set_ylim(-1.5, 8.5)
        ax.set_yticks(range(0, 9, 2))
        ax.set_xticks(range(1980, 2101, 20))
        ax.grid(axis="y", color=GRID, lw=0.8)
        ax.spines[["top", "right"]].set_visible(False)
        ax.spines[["left", "bottom"]].set_color(MUTED)
        ax.tick_params(colors=MUTED, labelsize=8)
        ax.set_title(f"{NOMS[z]}" + (f" ({z})" if z != "France" else ""), loc="left", fontsize=11, color=INK)
        ax.set_ylabel("K", color=MUTED, fontsize=8)
        carte.plot(*ancre, "o", ms=6, color=INK, zorder=6)
        fig.add_artist(ConnectionPatch(xyA=ancre, coordsA=carte.transData, xyB=bord, coordsB=ax.transAxes,
                                       color=MUTED, lw=0.8, zorder=0))

    from matplotlib.lines import Line2D
    h = [Line2D([], [], color=OBS, lw=2.2), Line2D([], [], color=S370, lw=2.2), Line2D([], [], color=S585, lw=2.2),
         Line2D([], [], color="#006b58", lw=1.6, ls=(0, (3, 2))), Line2D([], [], marker="D", ls="none", color=INK, mec="white", ms=7)]
    fig.legend(h, ["Observé (E-OBS v33.0e)", "MPI / ICON, SSP3-7.0", "MPI / ICON, SSP5-8.5",
                   "MPI / ICON, SSP3-7.0 corrigé (servi par le site), moyenne glissante",
                   "Référence 2030, 2050, 2100 : équivalent TRACC de la région (médiane et fourchette 17-83 % de CMIP6) ; France : TRACC"],
               loc="upper left", bbox_to_anchor=(0.01, 0.945), ncol=3, frameon=False, fontsize=10)
    fig.text(0.01, 0.975, "Température moyenne annuelle par région d'Europe : écart à 1976-2005",
             fontsize=15, color=INK, va="top")
    fig.text(0.01, 0.004,
             "Courbes en couleur : modèle brut. Trait épais : moyenne glissante 20 ans centrée ; trait fin : année par année ; chiffre en fin de courbe : moyenne 2081-2100. MPI / ICON brut (MPI-ESM1-2-HR / "
             "ICON-CLM-202407-1-1, EUR-12), mailles terrestres de la région dans le domaine ; corrigé : mailles E-OBS.\nRégions de référence du GIEC AR6 "
             "(pointillés).\nRéférence : réponse régionale de 34 modèles CMIP6 (Atlas du GIEC AR6) au passage du monde à "
             "+1,5, +2, +3 °C, ramenée à 1976-2005 par le réchauffement 1850-1900 -> 1976-2005 de la région dans MPI-ESM1-2-HR.",
             fontsize=8.5, color=MUTED)
    fig.savefig(ROOT / "figures/climat/retard_europe_courbes.png", dpi=120)
    print("écrit figures/climat/retard_europe_courbes.png")


if __name__ == "__main__":
    tracer()
