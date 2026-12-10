"""MPI / ICON brut sous SSP3-7.0 et SSP5-8.5, dans l'ordre du modèle : température moyenne annuelle, Europe et régions.

    ~/Projets_data/VirtualEnv/weather_simulator_v2/bin/python figures/climat/calendrier_scenarios_courbes.py

Même échelle que figures/climat/calendrier_courbes.py : écart du modèle à son propre 1976-2005, ajouté à la
moyenne E-OBS 1976-2005 de la zone. Historique du modèle (commun aux deux scénarios) jusqu'en 2014, puis les deux
scénarios ; moyennes glissantes 20 ans centrées (au moins 10 ans aux bords). En repère : observé E-OBS, cible du
calendrier et sa valeur de 2100.

Écrit figures/climat/calendrier_scenarios_courbes.png.
"""
import sys
import warnings
from pathlib import Path as P

ROOT = P(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "figures" / "climat"))
import calendrier_courbes as K  # noqa: E402
import calendrier_tracc as T  # noqa: E402

warnings.filterwarnings("ignore")
HIST = "#666666"


def main():
    import matplotlib.pyplot as plt
    from matplotlib.lines import Line2D

    anom, cible, _ = T.donnees()
    base = T.C.series().loc[1976:2005]
    fig, axes = plt.subplots(2, 3, figsize=(16, 9.5), sharex=True)
    fig.subplots_adjust(top=0.84, bottom=0.07, left=0.05, right=0.98, hspace=0.28, wspace=0.18)
    for ax, (z, titre) in zip(axes.flat, K.ZONES):
        clim = (sum(base[(a, "eobs")] * w for a, w in T.W.items()) if z == "Europe" else base[(z, "eobs")]).mean()
        o = anom.loc[1976:2025, (z, "eobs")] + clim
        ax.scatter(o.index, o, s=12, color=K.COUL["eobs"], edgecolor="white", lw=0.4, zorder=3)
        for s in ["ssp370", "ssp585"]:
            v = anom.loc[1976:2100, (z, s)] + clim
            r = v.rolling(20, center=True, min_periods=10).mean()
            f = v.loc[2014:]
            ax.plot(f.index, f, color=K.COUL[s], lw=0.7, alpha=0.55, zorder=2)
            ax.plot(r.loc[2014:].index, r.loc[2014:], color=K.COUL[s], lw=2.2, zorder=4)
            ax.annotate(f"{r.loc[2100]:.1f} °C", (2100, r.loc[2100]), xytext=(6, -4), textcoords="offset points",
                        fontsize=8.5, color=K.COUL[s])
        h = anom.loc[1976:2014, (z, "ssp370")] + clim
        ax.plot(h.index, h, color=HIST, lw=0.7, alpha=0.55, zorder=2)
        rh = (anom.loc[1976:2100, (z, "ssp370")] + clim).rolling(20, center=True, min_periods=10).mean()
        ax.plot(rh.loc[:2014].index, rh.loc[:2014], color=HIST, lw=2.2, zorder=4)
        t = cible[z] + clim
        ax.plot(t.index, t, color=K.INK, lw=1, ls=(0, (3, 2)), zorder=5)
        ax.plot(2100, t.loc[2100], "D", ms=8, color=K.INK, mec="white", mew=1.3, zorder=6)
        ax.set_title(titre, loc="left", fontsize=11, color=K.INK)
        ax.set_xlim(1974, 2114)
        ax.set_xticks([1980, 2000, 2020, 2040, 2060, 2080, 2100])
        ax.grid(axis="y", color=K.GRID, lw=0.8)
        ax.spines[["top", "right"]].set_visible(False)
        ax.spines[["left", "bottom"]].set_color(K.MUTED)
        ax.tick_params(colors=K.MUTED, labelsize=8.5)
    for ax in axes[:, 0]:
        ax.set_ylabel("Température moyenne annuelle (°C)", color=K.MUTED, fontsize=9)
    h = [Line2D([], [], marker="o", ls="none", color=K.COUL["eobs"], mec="white"),
         Line2D([], [], color=HIST, lw=2.2), Line2D([], [], color=K.COUL["ssp370"], lw=2.2),
         Line2D([], [], color=K.COUL["ssp585"], lw=2.2), Line2D([], [], color=K.INK, lw=1, ls=(0, (3, 2))),
         Line2D([], [], marker="D", ls="none", color=K.INK, mec="white", ms=8)]
    fig.legend(h, ["Observé E-OBS (1976-2025)", "MPI / ICON historique (1976-2014)", "MPI / ICON SSP3-7.0",
                   "MPI / ICON SSP5-8.5", "Cible du calendrier", "Cible 2100 (Europe : CMIP6 SSP3-7.0 ; France : TRACC)"],
               loc="upper left", bbox_to_anchor=(0.04, 0.935), ncol=3, frameon=False, fontsize=9)
    fig.text(0.05, 0.875, "Traits fins : valeurs annuelles ; traits épais : moyennes glissantes 20 ans centrées.",
             fontsize=9, color=K.MUTED)
    fig.suptitle("MPI / ICON brut dans l'ordre du modèle, SSP3-7.0 et SSP5-8.5 : température moyenne annuelle "
                 "(réchauffement ajouté à E-OBS 1976-2005)", x=0.05, ha="left", fontsize=13, color=K.INK)
    out = ROOT / "figures/climat/calendrier_scenarios_courbes.png"
    fig.savefig(out, dpi=120)
    print("écrit", out)


if __name__ == "__main__":
    main()
