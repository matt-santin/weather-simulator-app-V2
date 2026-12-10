"""Température moyenne annuelle servie par le calendrier recalé, Europe et régions, année par année.

    ~/Projets_data/VirtualEnv/weather_simulator_v2/bin/python figures/climat/calendrier_courbes.py

Lit figures/climat/calendrier_final.csv (calendrier_tirage.py). 1976-2025 : E-OBS ; 2026-2100 : années
de MPI / ICON brut (SSP3-7.0 ou SSP5-8.5) servies par le calendrier final (tirage au sort pondéré sur la tendance européenne). Le modèle est montré en
écart à son propre 1976-2005, ajouté à la moyenne E-OBS 1976-2005 de la zone (le brut a son biais ; le site
sert le corrigé, dont le réchauffement suit le brut à 0,03 K près). Moyenne glissante 20 ans centrée (au moins
10 ans aux bords), cible (droite) et sa valeur de 2100.

Écrit figures/climat/calendrier_courbes.png.
"""
import sys
import warnings
from pathlib import Path as P

import pandas as pd

ROOT = P(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "figures" / "climat"))
import calendrier_tracc as T  # noqa: E402

warnings.filterwarnings("ignore")
ZONES = [("Europe", "Europe (NEU, WCE, EEU, MED pondérées)"), ("France", "France métropolitaine"),
         ("NEU", "Europe du Nord (NEU)"), ("WCE", "Europe de l'Ouest et centrale (WCE)"),
         ("EEU", "Europe de l'Est (EEU)"), ("MED", "Méditerranée (MED)")]
INK, MUTED, GRID = "#191919", "#666666", "#e5e4e0"
COUL = {"eobs": "#257de0", "ssp370": "#00b894", "ssp585": "#f47230"}


def main():
    import matplotlib.pyplot as plt
    from matplotlib.lines import Line2D

    anom, cible, _ = T.donnees()
    cal = pd.read_csv(ROOT / "figures/climat/calendrier_final.csv", index_col=0)
    fig, axes = plt.subplots(2, 3, figsize=(16, 9.5), sharex=True)
    fig.subplots_adjust(top=0.84, bottom=0.07, left=0.05, right=0.98, hspace=0.28, wspace=0.18)
    for ax, (z, titre) in zip(axes.flat, ZONES):
        base = T.C.series().loc[1976:2005]
        clim = (sum(base[(a, "eobs")] * w for a, w in T.W.items()) if z == "Europe" else base[(z, "eobs")]).mean()
        s = T.servi(anom, cal, z) + clim
        src = pd.Series("eobs", index=s.index)
        src.loc[cal.index] = cal.scenario
        r = s.rolling(20, center=True, min_periods=10).mean()
        ax.plot(s.index, s, color=MUTED, lw=0.6, alpha=0.45, zorder=2)
        for k, c in COUL.items():
            x = s[src == k]
            ax.scatter(x.index, x, s=16, color=c, edgecolor="white", lw=0.5, zorder=3)
        ax.plot(r.index, r, color=INK, lw=2, zorder=4)
        t = cible[z] + clim
        ax.plot(t.index, t, color=INK, lw=1, ls=(0, (3, 2)), zorder=4)
        ax.plot(2100, t.loc[2100], "D", ms=9, color=INK, mec="white", mew=1.3, zorder=6)
        hi = t.loc[2100] >= r.loc[2100]
        ax.annotate(f"cible\n{t.loc[2100]:.1f} °C", (2100, t.loc[2100]), xytext=(7, 2 if hi else -14),
                    textcoords="offset points", fontsize=8.5, color=INK)
        ax.annotate(f"servi\n{r.loc[2100]:.1f} °C", (2100, r.loc[2100]), xytext=(7, -14 if hi else 2),
                    textcoords="offset points", fontsize=8.5, color=MUTED)
        ax.set_title(titre, loc="left", fontsize=11, color=INK)
        ax.set_xlim(1974, 2116)
        ax.set_xticks([1980, 2000, 2020, 2040, 2060, 2080, 2100])
        ax.grid(axis="y", color=GRID, lw=0.8)
        ax.spines[["top", "right"]].set_visible(False)
        ax.spines[["left", "bottom"]].set_color(MUTED)
        ax.tick_params(colors=MUTED, labelsize=8.5)
        ax.axvline(2025.5, color=MUTED, lw=0.6, ls=":")
    for ax in axes[:, 0]:
        ax.set_ylabel("Température moyenne annuelle (°C)", color=MUTED, fontsize=9)
    h = [Line2D([], [], marker="o", ls="none", color=COUL["eobs"], mec="white"),
         Line2D([], [], marker="o", ls="none", color=COUL["ssp370"], mec="white"),
         Line2D([], [], marker="o", ls="none", color=COUL["ssp585"], mec="white"),
         Line2D([], [], color=INK, lw=2), Line2D([], [], color=INK, lw=1, ls=(0, (3, 2))),
         Line2D([], [], marker="D", ls="none", color=INK, mec="white", ms=8)]
    fig.legend(h, ["Observé E-OBS (1976-2025)", "Année servie tirée de SSP3-7.0", "Année servie tirée de SSP5-8.5",
                   "Moyenne glissante 20 ans centrée (servi)", "Cible : droite du niveau observé 2016-2025 à la référence 2100",
                   "Cible 2100 (Europe : CMIP6 SSP3-7.0 ; France : TRACC)"],
               loc="upper left", bbox_to_anchor=(0.04, 0.935), ncol=3, frameon=False, fontsize=9)
    fig.suptitle("Calendrier recalé final : température moyenne annuelle servie (MPI / ICON brut, "
                 "réchauffement ajouté à E-OBS 1976-2005)", x=0.05, ha="left", fontsize=13, color=INK)
    out = ROOT / "figures/climat/calendrier_courbes.png"
    fig.savefig(out, dpi=120)
    print("écrit", out)


if __name__ == "__main__":
    main()
