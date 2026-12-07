"""Retard de réchauffement de MPI / ICON par région d'Europe : aujourd'hui (observé) et à l'avenir (CMIP6).

    python3 figures/climat/retard_europe.py telecharger
    ~/Projets_data/VirtualEnv/weather_simulator_v2/bin/python figures/climat/retard_europe.py analyser

But : savoir si le retard de MPI / ICON sur la TRACC, mesuré en France (figures/climat/tracc_niveaux.py),
touche toute l'Europe.

telecharger : données de l'Atlas du GIEC AR6 (https://github.com/IPCC-WG1/Atlas, Iturbide et al. 2020,
doi:10.5194/essd-12-2959-2020) : températures mensuelles moyennées sur les régions de référence du GIEC,
terres seulement (tas_land) et monde terres et mers (tas_landsea, colonne world), pour chaque modèle CMIP6
disposant de historical et ssp585, plus MPI-ESM1-2-HR ssp370 ; polygones des régions. Dans data/atlas/.

analyser :
  A. Aujourd'hui. Réchauffement 1976-2005 -> 2006-2025 de la moyenne annuelle de tas :
     observé : E-OBS v33.0e à 0,25° (groupe era5 de data/serve/point.zarr, mailles où E-OBS est la source) ;
     modèle : MPI / ICON brut, historical puis ssp370, moyennes mensuelles (data/cordex/niveaux/icon),
     ramené aux mailles 0,25° par plus proche voisin.
     Écart observé moins modèle, moyenné par région (centre de maille dans le polygone) et sur la France
     métropolitaine ; carte figures/climat/retard_europe_actuel.png.
  B. À l'avenir. Pour chaque modèle CMIP6 de l'Atlas : écarts à 1850-1900 du monde et de chaque région,
     moyenne glissante 20 ans centrée ; au premier passage du monde à +1,5, +2, +3 °C (niveaux de la TRACC
     en 2030, 2050, 2100), réchauffement de la région. La médiane des modèles donne, par région, l'équivalent
     de la TRACC (trajectoire mondiale x réponse régionale). Contrôle : la région WCE (qui contient la
     France) doit retrouver un rapport proche de celui de la TRACC France (+2 ; +2,7 ; +4 °C).
     MPI / ICON : écart à 1976-2005 de la région (mailles terrestres, sftlf >= 50 %, dans le domaine EUR-12),
     plus le réchauffement 1850-1900 -> 1976-2005 de la même région dans le modèle global MPI-ESM1-2-HR
     (Atlas) ; année où il atteint chaque niveau, sous ssp370 et ssp585.
Écrit figures/climat/retard_europe.csv (tableau B) et affiche les tableaux.
"""
import sys
import urllib.request
from pathlib import Path as P

ROOT = P(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
ATLAS = ROOT / "data" / "atlas"
ICON = ROOT / "data" / "cordex" / "niveaux" / "icon"
STORE = ROOT / "data" / "serve" / "point.zarr"
RAW = "https://raw.githubusercontent.com/IPCC-WG1/Atlas/main/"
API = "https://api.github.com/repos/IPCC-WG1/Atlas/contents/"
DOSSIERS = ["datasets-aggregated-regionally/data/CMIP6/CMIP6_tas_land",
            "datasets-aggregated-regionally/data/CMIP6/CMIP6_tas_landsea"]
REGIONS = {"NEU": "Europe du Nord", "WCE": "Europe de l'Ouest et centrale", "EEU": "Europe de l'Est",
           "MED": "Méditerranée"}
NIVEAUX = [(2030, 1.5), (2050, 2.0), (2100, 3.0)]
TRACC_FR = [2.0, 2.7, 4.0]


def telecharger():
    import json

    ATLAS.mkdir(parents=True, exist_ok=True)
    for dossier in DOSSIERS:
        with urllib.request.urlopen(API + dossier, timeout=120) as r:
            noms = [x["name"] for x in json.load(r)]
        exps = {}
        for n in noms:
            _, modele, exp, membre = n.removesuffix(".csv").split("_")
            exps.setdefault((modele, membre), set()).add(exp)
        garder = [n for n in noms
                  if {"historical", "ssp585"} <= exps[tuple(n.removesuffix(".csv").split("_")[1::2])]
                  and n.split("_")[2] in ("historical", "ssp585")]
        garder += [n for n in noms if n.startswith("CMIP6_MPI-ESM1-2-HR_ssp370_")]
        dest = ATLAS / dossier.rsplit("/", 1)[1]
        dest.mkdir(exist_ok=True)
        for n in garder:
            if not (dest / n).exists():
                urllib.request.urlretrieve(RAW + dossier + "/" + n, dest / n)
        print(f"{dest.name}: {len(garder)} fichiers", flush=True)
    urllib.request.urlretrieve(RAW + "reference-regions/IPCC-WGI-reference-regions-v4.geojson",
                               ATLAS / "IPCC-WGI-reference-regions-v4.geojson")


def polygones():
    import json

    out = {}
    for f in json.loads((ATLAS / "IPCC-WGI-reference-regions-v4.geojson").read_text())["features"]:
        a = f["properties"]["Acronym"]
        if a in REGIONS:
            g = f["geometry"]
            rings = g["coordinates"] if g["type"] == "Polygon" else [p[0] for p in g["coordinates"]]
            out[a] = [r if g["type"] == "MultiPolygon" else r for r in rings]
    return out


def masque(polys, lat, lon):
    import numpy as np
    from matplotlib.path import Path

    pts = np.c_[lon.ravel(), lat.ravel()]
    m = np.zeros(len(pts), bool)
    for ring in polys:
        m |= Path(np.asarray(ring)[:, :2]).contains_points(pts)
    return m.reshape(lat.shape)


def annuel_csv(f, cols):
    import pandas as pd

    d = pd.read_csv(f, comment="#")
    d["an"] = d.date.str[:4].astype(int)
    j = pd.to_datetime(d.date + "-01").dt.days_in_month
    out = d[cols].mul(j, axis=0).groupby(d.an).sum().div(j.groupby(d.an).sum(), axis=0)
    return out[d.groupby("an").size() == 12]


def serie_atlas(modele, exp):
    """Annuel : régions (terres) et monde (terres et mers), historical puis exp."""
    import pandas as pd

    parts = []
    for e in ("historical", exp):
        terre = annuel_csv(next((ATLAS / "CMIP6_tas_land").glob(f"CMIP6_{modele}_{e}_*.csv")), list(REGIONS))
        monde = annuel_csv(next((ATLAS / "CMIP6_tas_landsea").glob(f"CMIP6_{modele}_{e}_*.csv")), ["world"])
        parts.append(terre.join(monde))
    s = pd.concat(parts)
    return s[~s.index.duplicated(keep="last")]


def actuel():
    import numpy as np
    import pandas as pd
    import xarray as xr
    import zarr
    from scipy.spatial import cKDTree

    sys.path.insert(0, str(ROOT / "figures" / "choix_modele"))
    from cmip6_test import masque_france

    g = zarr.open_group(STORE, mode="r")
    lat, lon = g["latitude"][:], g["longitude"][:]
    LON, LAT = np.meshgrid(lon, lat)
    obs_ok = g["eobs"][:] == 1
    tas = g["era5"]["tas"]
    jours = pd.to_datetime(g["era5"]["time"][:], unit="D", origin="1970-01-01")
    ans = jours.year.values
    p1, p2 = (ans >= 1976) & (ans <= 2005), (ans >= 2006) & (ans <= 2025)
    w_obs = np.full(LAT.shape, np.nan, "float32")
    pas = 8
    for i in range(0, len(lat), pas):
        if not obs_ok[i:i + pas].any():
            continue
        x = tas[:, i:i + pas, :].astype("float32")
        x[x == -32768] = np.nan
        x *= 0.01
        # Moyenne des moyennes annuelles : chaque année pèse autant.
        a1 = np.nanmean([np.nanmean(x[ans == y], 0) for y in range(1976, 2006)], 0)
        a2 = np.nanmean([np.nanmean(x[ans == y], 0) for y in range(2006, 2026)], 0)
        w_obs[i:i + pas] = a2 - a1
        print(f"  E-OBS lignes {i}-{i + pas - 1}", end="\r", flush=True)
    w_obs[~obs_ok] = np.nan
    del p1, p2

    ds = xr.open_mfdataset(sorted(ICON.glob("tas_*_historical_*_mon_*.nc")) + sorted(ICON.glob("tas_*_ssp370_*_mon_*.nc")),
                           combine="by_coords")
    t = ds.tas.sel(time=slice("1976", "2025"))
    jm = t.time.dt.days_in_month
    an = (t * jm).groupby("time.year").sum() / jm.groupby("time.year").sum()
    an = an.load()
    w_mod = (an.sel(year=slice(2006, 2025)).mean("year") - an.sel(year=slice(1976, 2005)).mean("year")).values
    terre = xr.open_dataset(next(ICON.glob("sftlf_*.nc"))).sftlf.values >= 50

    def xyz(la, lo):
        la, lo = np.deg2rad(la), np.deg2rad(lo)
        return np.c_[(np.cos(la) * np.cos(lo)).ravel(), (np.cos(la) * np.sin(lo)).ravel(), np.sin(la).ravel()]

    arbre = cKDTree(xyz(ds.lat.values[terre], ds.lon.values[terre]))
    d, k = arbre.query(xyz(LAT, LON))
    w_mod_025 = w_mod[terre][k].reshape(LAT.shape)
    w_mod_025[d.reshape(LAT.shape) > 0.003] = np.nan  # plus de ~20 km de la maille terrestre la plus proche
    ecart = w_obs - w_mod_025

    polys = polygones()
    lignes = []
    zones = {a: masque(p, LAT, LON) for a, p in polys.items()}
    zones["France"] = masque_france(LAT, LON, np.ones_like(obs_ok))
    for z, m in zones.items():
        ok = m & np.isfinite(ecart)
        lignes.append({"zone": z, "mailles": int(ok.sum()), "observé": np.nanmean(w_obs[ok]),
                       "MPI / ICON": np.nanmean(w_mod_025[ok]), "écart": np.nanmean(ecart[ok])})
    print("\n== A. Réchauffement 1976-2005 -> 2006-2025, moyenne annuelle (K), mailles E-OBS terrestres")
    print(pd.DataFrame(lignes).set_index("zone").round(2).to_string())
    return LAT, LON, w_obs, w_mod_025, ecart, polys


def carte(LAT, LON, w_obs, w_mod, ecart, polys):
    import matplotlib.pyplot as plt
    import numpy as np

    INK, MUTED = "#0b0b0b", "#52514e"
    fig, axes = plt.subplots(1, 3, figsize=(17, 6.2), sharey=True)
    for ax, z, titre, cmap, lim in [
            (axes[0], w_obs, "Observé (E-OBS)", "Reds", (0, 2)),
            (axes[1], w_mod, "MPI / ICON brut (SSP3-7.0 après 2014)", "Reds", (0, 2)),
            (axes[2], ecart, "Écart observé moins modèle", "RdBu_r", (-1.5, 1.5))]:
        im = ax.pcolormesh(LON, LAT, z, cmap=cmap, vmin=lim[0], vmax=lim[1], shading="nearest")
        for a, rings in polys.items():
            for r in rings:
                r = np.asarray(r)
                ax.plot(r[:, 0], r[:, 1], color=INK, lw=0.8)
            c = np.asarray(rings[0])[:, :2].mean(0)
            ax.text(c[0], c[1], a, fontsize=9, color=INK, ha="center")
        ax.set_xlim(-12, 45)
        ax.set_ylim(33, 72)
        ax.set_aspect(1.5)
        ax.set_title(titre, loc="left", fontsize=11, color=INK)
        ax.tick_params(colors=MUTED, labelsize=8)
        cb = fig.colorbar(im, ax=ax, orientation="horizontal", pad=0.06, fraction=0.05)
        cb.set_label("K", color=MUTED)
    fig.suptitle("Réchauffement de la température moyenne annuelle, 1976-2005 -> 2006-2025",
                 x=0.01, ha="left", fontsize=13, color=INK)
    fig.text(0.01, 0.01, "Mailles 0,25° où E-OBS v33.0e est la source ; modèle ramené par plus proche voisin. "
             "Régions de référence du GIEC AR6.", fontsize=8, color=MUTED)
    fig.tight_layout(rect=(0, 0.03, 1, 0.95))
    fig.savefig(ROOT / "figures/climat/retard_europe_actuel.png", dpi=120)
    print("écrit figures/climat/retard_europe_actuel.png")


def futur():
    import numpy as np
    import pandas as pd
    import xarray as xr

    modeles = sorted({f.name.split("_")[1] for f in (ATLAS / "CMIP6_tas_land").glob("CMIP6_*_ssp585_*.csv")})
    rep = {}
    for mo in modeles:
        s = serie_atlas(mo, "ssp585")
        a = s - s.loc[1850:1900].mean()
        r = a.rolling(20, center=True).mean()
        for an, g in NIVEAUX:
            ok = r.index[r.world >= g]
            if len(ok):
                rep[(mo, g)] = r.loc[ok[0], list(REGIONS)]
    rep = pd.DataFrame(rep).T
    rep.index.names = ["modele", "niveau"]
    med = rep.groupby(level="niveau").median()
    n = rep.groupby(level="niveau").size()
    print(f"\n== B. Équivalent TRACC par région : médiane de {len(modeles)} modèles CMIP6 (SSP5-8.5), "
          "réchauffement régional (terres) vs 1850-1900 au passage du niveau mondial")
    t = med.copy()
    t.index = [f"monde +{g} ({an}, {n[g]} modèles)" for an, g in NIVEAUX]
    print(t.round(2).to_string())
    print("\nContrôle : TRACC France +2,0 / +2,7 / +4,0 ; WCE médiane "
          + " / ".join(f"{v:+.2f}" for v in med["WCE"])
          + " ; rapport WCE / monde " + " / ".join(f"{v / g:.2f}" for (_, g), v in zip(NIVEAUX, med["WCE"]))
          + " (TRACC France : 1,33 / 1,35 / 1,33)")
    q = rep.groupby(level="niveau").quantile([0.17, 0.83]).unstack()
    print("Fourchette 17-83 % des modèles, WCE : "
          + " ; ".join(f"+{g} : {q.loc[g, ('WCE', 0.17)]:+.2f} à {q.loc[g, ('WCE', 0.83)]:+.2f}" for _, g in NIVEAUX))

    # MPI / ICON par région, vs 1850-1900 par le décalage du modèle global.
    gcm = serie_atlas("MPI-ESM1-2-HR", "ssp370")
    decal = gcm.loc[1976:2005, list(REGIONS)].mean() - gcm.loc[1850:1900, list(REGIONS)].mean()
    terre = xr.open_dataset(next(ICON.glob("sftlf_*.nc"))).sftlf.values >= 50
    polys = polygones()
    lignes = []
    for exp in ["ssp370", "ssp585"]:
        ds = xr.open_mfdataset(sorted(ICON.glob("tas_*_historical_*_mon_*.nc")) + sorted(ICON.glob(f"tas_*_{exp}_*_mon_*.nc")),
                               combine="by_coords")
        jm = ds.tas.time.dt.days_in_month
        an = ((ds.tas * jm).groupby("time.year").sum() / jm.groupby("time.year").sum()).load()
        g_exp = serie_atlas("MPI-ESM1-2-HR", exp)
        g_anom = (g_exp - g_exp.loc[1850:1900].mean()).rolling(20, center=True).mean()
        for a, p in polys.items():
            m = masque(p, ds.lat.values, ds.lon.values) & terre
            y, x = ds.tas.dims[-2:]
            s = an.where(xr.DataArray(m, dims=(y, x))).mean((y, x)).to_series()
            s = s.loc[1976:]
            r = (s - s.loc[1976:2005].mean() + decal[a]).rolling(20, center=True).mean()
            for (an_tracc, g), cible in zip(NIVEAUX, med[a]):
                ok = r.index[r >= cible]
                okg = g_anom.index[g_anom[a] >= cible]
                lignes.append({"region": a, "scenario": exp, "TRACC": an_tracc, "niveau monde": g,
                               "cible region": round(cible, 2), "mailles": int(m.sum()),
                               "MPI / ICON": int(ok[0]) if len(ok) else None,
                               "MPI global seul": int(okg[0]) if len(okg) else None,
                               "max MPI / ICON": round(r.max(), 2)})
    t = pd.DataFrame(lignes)
    t.to_csv(ROOT / "figures/climat/retard_europe.csv", index=False)
    print("\nDécalage 1850-1900 -> 1976-2005 du modèle global MPI-ESM1-2-HR (K) : "
          + ", ".join(f"{a} {v:+.2f}" for a, v in decal.items()))
    print("Médiane CMIP6 du même décalage (K) : " + ", ".join(
        f"{a} {v:+.2f}" for a, v in pd.DataFrame({mo: (lambda s: s.loc[1976:2005].mean() - s.loc[1850:1900].mean())(
            serie_atlas(mo, 'ssp585')[list(REGIONS)]) for mo in modeles}).median(1).items()))
    print("\n== Année où MPI / ICON (et le modèle global seul) atteint l'équivalent TRACC de la région "
          "(moyenne glissante 20 ans, année centrale)")
    piv = t.pivot_table(index=["region", "TRACC"], columns="scenario",
                        values=["MPI / ICON", "MPI global seul"], aggfunc="first")
    print(piv.to_string())
    print(t.groupby(["region", "scenario"])["max MPI / ICON"].first().unstack().rename(
        columns=lambda c: "max " + c).to_string())


def analyser():
    import warnings

    warnings.filterwarnings("ignore")
    carte(*actuel())
    futur()


if __name__ == "__main__":
    {"telecharger": telecharger, "analyser": analyser}[sys.argv[1]]()
