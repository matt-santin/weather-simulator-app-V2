"""Cartes de Köppen-Geiger de l'Europe, 1991-2020 et 2071-2099 (SSP3-7.0), d'après Beck et al. 2023 (Sci. Data, CC0).

Données : https://doi.org/10.6084/m9.figshare.21937571, décompressées dans data/koppen/beck2023/
(2071_2099/ssp370/, 1991_2020/, legend.txt). Grille mondiale à 0,01°, classes 1 à 30, couleurs de l'article.
Frontières : Natural Earth 50m (data/fixed/ne_50m_admin_0_countries.geojson).
Écrit figures/climat/koppen_1991-2020_2071-2099.png (deux cartes côte à côte) et affiche la classe de quelques villes en 1991-2020 et 2071-2099.
    ~/Projets_data/VirtualEnv/weather_simulator_v2/bin/python figures/climat/koppen_beck2023.py
"""
import json
import re
from pathlib import Path as P

import matplotlib.pyplot as plt
import numpy as np
from matplotlib.colors import ListedColormap
from matplotlib.patches import Patch
from PIL import Image

ROOT = P(__file__).resolve().parents[2]
SRC = ROOT / "data" / "koppen" / "beck2023"
OUT = ROOT / "figures" / "climat" / "koppen_1991-2020_2071-2099.png"
LON0, LON1, LAT0, LAT1 = -25.0, 45.0, 33.0, 72.0
RES = 0.01
INK, MUTED = "#0b0b0b", "#52514e"
NOMS = {
    "Af": "tropical, forêt humide", "Am": "tropical, mousson", "Aw": "tropical, savane",
    "BWh": "aride, désert chaud", "BWk": "aride, désert froid", "BSh": "aride, steppe chaude",
    "BSk": "aride, steppe froide", "Csa": "tempéré, été sec et chaud", "Csb": "tempéré, été sec et tiède",
    "Csc": "tempéré, été sec et frais", "Cwa": "tempéré, hiver sec, été chaud",
    "Cwb": "tempéré, hiver sec, été tiède", "Cwc": "tempéré, hiver sec, été frais",
    "Cfa": "tempéré, sans saison sèche, été chaud", "Cfb": "tempéré, sans saison sèche, été tiède",
    "Cfc": "tempéré, sans saison sèche, été frais", "Dsa": "froid, été sec et chaud",
    "Dsb": "froid, été sec et tiède", "Dsc": "froid, été sec et frais", "Dsd": "froid, été sec, hiver très froid",
    "Dwa": "froid, hiver sec, été chaud", "Dwb": "froid, hiver sec, été tiède", "Dwc": "froid, hiver sec, été frais",
    "Dwd": "froid, hiver sec très froid", "Dfa": "froid, sans saison sèche, été chaud",
    "Dfb": "froid, sans saison sèche, été tiède", "Dfc": "froid, sans saison sèche, été frais",
    "Dfd": "froid, sans saison sèche, hiver très froid", "ET": "polaire, toundra", "EF": "polaire, glace",
}
# (nom, lat, lon, décalage de l'étiquette en points)
VILLES = [("Paris", 48.857, 2.352, (4, 3)), ("Lyon", 45.764, 4.836, (-4, 4)), ("Bordeaux", 44.838, -0.579, (-4, 3)),
          ("Toulouse", 43.605, 1.444, (4, -9)), ("Grenoble", 45.188, 5.725, (5, -8)),
          ("Strasbourg", 48.573, 7.752, (4, 3)), ("Brest", 48.390, -4.486, (-4, 4)),
          ("Madrid", 40.417, -3.704, (4, 3)), ("Berlin", 52.520, 13.405, (4, 3))]


def legende():
    """{valeur: (code, (r, g, b))} lu dans legend.txt."""
    out = {}
    for l in (SRC / "legend.txt").read_text().splitlines():
        m = re.match(r"\s*(\d+):\s+(\w+)\s.*\[(\d+) (\d+) (\d+)\]", l)
        if m:
            out[int(m[1])] = (m[2], tuple(int(m[i]) / 255 for i in (3, 4, 5)))
    return out


def lire(periode):
    """Classes sur l'Europe, ligne 0 au nord."""
    Image.MAX_IMAGE_PIXELS = None
    im = Image.open(SRC / periode / "koppen_geiger_0p01.tif")
    x0, y0 = round((LON0 + 180) / RES), round((90 - LAT1) / RES)
    x1, y1 = round((LON1 + 180) / RES), round((90 - LAT0) / RES)
    return np.array(im.crop((x0, y0, x1, y1)))


def classe(a, lat, lon):
    """Classe du pixel ; en mer (0, ville côtière comme Brest), la classe terrestre la plus fréquente à ±5 km."""
    i, j = int((LAT1 - lat) / RES), int((lon - LON0) / RES)
    if a[i, j]:
        return a[i, j]
    v = a[i - 5:i + 6, j - 5:j + 6]
    return np.bincount(v[v > 0]).argmax()


def carte(ax, a, leg, cmap, pays, titre):
    ax.imshow(np.ma.masked_equal(a, 0), cmap=cmap, vmin=-0.5, vmax=30.5, extent=(LON0, LON1, LAT0, LAT1),
              interpolation="nearest", zorder=1)
    for x, y in pays:
        ax.plot(x, y, color=INK, lw=0.35, alpha=0.6, zorder=2)
    for nom, lat, lon, dxy in VILLES:
        ax.plot(lon, lat, "o", ms=4, color=INK, mec="white", mew=1, zorder=3)
        ax.annotate(f"{nom} {leg[classe(a, lat, lon)][0]}", (lon, lat), xytext=dxy,
                    ha="right" if dxy[0] < 0 else "left", textcoords="offset points", fontsize=8, color=INK,
                    zorder=3, bbox=dict(boxstyle="round,pad=0.15", fc="white", ec="none", alpha=0.7))
    ax.set_xlim(LON0, LON1)
    ax.set_ylim(LAT0, LAT1)
    ax.set_aspect(1 / np.cos(np.radians(52)))
    ax.set_facecolor("#dfe8ee")
    ax.tick_params(colors=MUTED, labelsize=8)
    ax.xaxis.set_major_formatter(lambda v, _: f"{abs(v):.0f}° {'O' if v < 0 else 'E'}" if v else "0°")
    ax.yaxis.set_major_formatter(lambda v, _: f"{v:.0f}° N")
    for s in ax.spines.values():
        s.set_color(MUTED)
    ax.set_title(titre, loc="left", fontsize=12, color=INK)


def main():
    leg = legende()
    passe, futur = lire("1991_2020"), lire("2071_2099/ssp370")
    cmap = ListedColormap([(1, 1, 1)] + [leg[i][1] for i in range(1, 31)])
    gj = json.loads((ROOT / "data" / "fixed" / "ne_50m_admin_0_countries.geojson").read_text())
    pays = []
    for f in gj["features"]:
        g = f["geometry"]
        for poly in g["coordinates"] if g["type"] == "MultiPolygon" else [g["coordinates"]]:
            pays += [np.array(ring).T for ring in poly]

    fig, axes = plt.subplots(1, 2, figsize=(17, 8.6), sharey=True)
    carte(axes[0], passe, leg, cmap, pays, "Climat actuel : 1991-2020")
    carte(axes[1], futur, leg, cmap, pays, "2071-2099, scénario SSP3-7.0")

    terres = (passe > 0).sum()
    presentes = [v for v in range(1, 31)
                 if max((passe == v).sum(), (futur == v).sum()) / terres >= 0.001]
    poignees = [Patch(facecolor=leg[v][1], edgecolor=MUTED, lw=0.3, label=f"{leg[v][0]}  {NOMS[leg[v][0]]}")
                for v in presentes]
    fig.legend(handles=poignees, loc="upper center", bbox_to_anchor=(0.5, 0.06), ncol=4, frameon=False,
               fontsize=8.5, title="Classe de Köppen-Geiger (au moins 0,1 % des terres du cadre sur l'une des deux périodes)",
               title_fontsize=9)
    fig.suptitle("Climats de Köppen-Geiger en Europe : aujourd'hui et en fin de siècle", x=0.01, ha="left",
                 fontsize=14, color=INK)
    fig.text(0.01, -0.13, "Beck et al. 2023, Scientific Data, https://doi.org/10.1038/s41597-023-02549-6 : "
             "1991-2020 d'après des climatologies observées, 2071-2099 d'après des projections CMIP6 contraintes, "
             "1 km, licence CC0. Frontières : Natural Earth.", fontsize=8, color=MUTED)
    fig.tight_layout(rect=(0, 0.06, 1, 0.97))
    fig.savefig(OUT, dpi=150, bbox_inches="tight", pad_inches=0.15)
    print("écrit", OUT)

    print("\nVille        1991-2020  2071-2099")
    for nom, lat, lon, _ in VILLES:
        print(f"{nom:12} {leg[classe(passe, lat, lon)][0]:9}  {leg[classe(futur, lat, lon)][0]}")


if __name__ == "__main__":
    main()
