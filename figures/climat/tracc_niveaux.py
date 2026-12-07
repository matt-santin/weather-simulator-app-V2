"""Niveaux de réchauffement de MPI / ICON sous SSP3-7.0 et SSP5-8.5, face à la TRACC.

    python3 figures/climat/tracc_niveaux.py telecharger
    ~/Projets_data/VirtualEnv/weather_simulator_v2/bin/python figures/climat/tracc_niveaux.py analyser

But : savoir jusqu'à quelle année de la TRACC chaque scénario de la simulation servie peut couvrir, si l'on
sert les années du modèle par niveau de réchauffement (décalage temporel, Corre et al. 2025).

telecharger :
  - modèle régional : tas mensuelle de MPI-ESM1-2-HR / ICON-CLM-202407-1-1 (CLMcom-DWD), EUR-12, historical
    (à partir de 1976), ssp370, ssp585, et sftlf ; catalogue STAC d'ESGF, SHA256 et reprise de
    src.download.cordex6 ; dans data/cordex/niveaux/icon/ ;
  - modèle global : tas mensuelle (Amon) de MPI-ESM1-2-HR r1i1p1f1, historical (1850-2014), ssp370, ssp585 ;
    le catalogue STAC n'a pas ces jeux (05/12/2026), ils sont pris par l'index ESGF d'ORNL (esgf-1-5-bridge),
    SHA256 contrôlé ; dans data/cordex/niveaux/gcm/.

analyser :
  - France : moyenne simple des mailles terrestres (sftlf >= 50 %) dont le centre est en France
    métropolitaine (masque de figures/choix_modele/cmip6_test.py), écart à 1976-2005 ; niveaux TRACC
    France +1,4, +2,1, +3,4 K (soit +2, +2,7, +4 °C par rapport à l'ère préindustrielle, synthèse TRACC
    de Météo-France, drias/) ;
  - monde : moyenne pondérée par cos(latitude), écart à 1850-1900 du modèle ; niveaux TRACC mondiaux
    +1,5, +2, +3 °C (2030, 2050, 2100, même synthèse) ;
  - moyenne glissante 20 ans centrée (convention de figures/choix_modele/cmip6_futur.py) ;
  - année TRACC équivalente : année où la trajectoire TRACC, interpolée linéairement entre ses points,
    atteint le niveau du modèle. France : 2025 (+1,3 K, soit +1,9 °C préindustriel selon la synthèse),
    2030, 2050, 2100. Monde : 2030, 2050, 2100, prolongée avant 2030 avec la pente 2030-2050
    (hypothèse, la synthèse ne donne pas de point avant 2030). Au-delà de 2100 : prolongée avec la
    pente 2050-2100 (hypothèse).
Écrit figures/climat/tracc_niveaux.csv (séries annuelles) et affiche les tableaux.
"""
import json
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path as P

ROOT = P(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
DEST = ROOT / "data" / "cordex" / "niveaux"
EXPS = ["historical", "ssp370", "ssp585"]
BRIDGE = "https://esgf-node.ornl.gov/esgf-1-5-bridge"
# Nœuds servant les fichiers du modèle global, dans l'ordre d'essai.
NOEUDS = ["esgf-node.ornl.gov", "esgf-data04.diasjp.net", "eagle.alcf.anl.gov"]
TRACC_FR = [(2025, 1.3), (2030, 1.4), (2050, 2.1), (2100, 3.4)]  # K, écart à 1976-2005
TRACC_MONDE = [(2030, 1.5), (2050, 2.0), (2100, 3.0)]  # °C, écart à l'ère préindustrielle


def fichiers_icon():
    import src.download.cordex6 as c

    out = []
    for exp in EXPS:
        items = c.query(exp, "mon", "tas")
        if len(items) != 1:
            raise SystemExit(f"ICON tas {exp}: {len(items)} jeux de données")
        out += [f for f in c.files_of(items[0]) if c.span(f["name"])[1] >= 1976]
    out += c.files_of(c.query("historical", "fx", "sftlf")[0])
    return out


def fichiers_gcm():
    out = []
    for exp in EXPS:
        q = {"type": "File", "project": "CMIP6", "source_id": "MPI-ESM1-2-HR", "experiment_id": exp,
             "variable_id": "tas", "table_id": "Amon", "variant_label": "r1i1p1f1", "latest": "true",
             "format": "application/solr+json", "limit": "500"}
        with urllib.request.urlopen(BRIDGE + "?" + urllib.parse.urlencode(q), timeout=300) as r:
            docs = json.load(r)["response"]["docs"]
        if len({d["dataset_id"].split("|")[0] for d in docs}) != 1:
            raise SystemExit(f"GCM tas {exp}: plusieurs versions")
        par_nom = {}
        for d in docs:
            if d["checksum_type"][0] != "SHA256":
                continue
            url = next(u.split("|")[0] for u in d["url"] if u.endswith("HTTPServer"))
            par_nom.setdefault(d["title"], []).append((d["data_node"], url, int(d["size"]), d["checksum"][0].lower()))
        for nom, copies in sorted(par_nom.items()):
            copies.sort(key=lambda x: NOEUDS.index(x[0]) if x[0] in NOEUDS else len(NOEUDS))
            out.append({"name": nom, "urls": [u for _, u, _, _ in copies], "size": copies[0][2],
                        "sha256": copies[0][3]})
    return out


def telecharger():
    import src.download.cordex6 as c

    todo = [(DEST / "icon", dict(f, urls=[f["url"]])) for f in fichiers_icon()]
    todo += [(DEST / "gcm", f) for f in fichiers_gcm()]
    todo = [(d, f) for d, f in todo if not (d / f["name"]).exists()]
    print(f"{len(todo)} fichiers, {sum(f['size'] for _, f in todo) / 1e9:.2f} Go", flush=True)
    failed = []
    for n, (dest, f) in enumerate(todo, 1):
        dest.mkdir(parents=True, exist_ok=True)
        c.OUT = dest
        ok = False
        for attempt in range(1, c.TRIES + 1):
            f["url"] = f["urls"][(attempt - 1) % len(f["urls"])]
            try:
                c.fetch(f)
                print(f"  [{n}/{len(todo)}] {f['name']}  {f['size'] / 1e6:4.0f} Mo  SHA256 ok", flush=True)
                ok = True
                break
            except Exception as err:
                print(f"  [{n}/{len(todo)}] {f['name']} essai {attempt} echoue : {type(err).__name__}", flush=True)
                time.sleep(10)
        if not ok:
            failed.append(f["name"])
    if failed:
        print(f"{len(failed)} echecs, relancer : {failed}")


def annuel(da):
    """Moyenne annuelle pondérée par la longueur des mois ; années complètes seulement."""
    import pandas as pd

    s = da.to_series()
    t = da.time.to_index()
    s.index = pd.to_datetime(pd.DataFrame({"year": t.year, "month": t.month, "day": 1}))
    s = s[~s.index.duplicated()]
    j = pd.Series(s.index.days_in_month, s.index)
    an = (s * j).groupby(s.index.year).sum() / j.groupby(s.index.year).sum()
    complet = j.groupby(s.index.year).size() == 12
    return an[complet]


def analyser():
    import warnings

    import numpy as np
    import pandas as pd
    import xarray as xr

    sys.path.insert(0, str(ROOT / "figures" / "choix_modele"))
    from cmip6_test import masque_france

    warnings.filterwarnings("ignore")
    icon, gcm = DEST / "icon", DEST / "gcm"
    terre = xr.open_dataset(next(icon.glob("sftlf_*.nc"))).sftlf.values >= 50
    cols = {}
    for exp in ["ssp370", "ssp585"]:
        ds = xr.open_mfdataset(sorted(icon.glob("tas_*_historical_*_mon_*.nc")) + sorted(icon.glob(f"tas_*_{exp}_*_mon_*.nc")),
                               combine="by_coords")
        m = masque_france(ds.lat.values, ds.lon.values, terre)
        y, x = ds.tas.dims[-2:]
        fr = annuel(ds.tas.where(xr.DataArray(m, dims=(y, x))).mean((y, x)).load() - 273.15)
        cols[("France", exp)] = fr - fr.loc[1976:2005].mean()

        ds = xr.open_mfdataset(sorted(gcm.glob("tas_Amon_*_historical_*.nc")) + sorted(gcm.glob(f"tas_Amon_*_{exp}_*.nc")),
                               combine="by_coords")
        w = np.cos(np.deg2rad(ds.lat))
        mo = annuel(ds.tas.weighted(w).mean(("lat", "lon")).load() - 273.15)
        cols[("Monde", exp)] = mo - mo.loc[1850:1900].mean()
        print(f"{exp}: France {int(m.sum())} mailles {fr.index.min()}-{fr.index.max()}, "
              f"monde {mo.index.min()}-{mo.index.max()}", flush=True)
    df = pd.DataFrame(cols)
    df.columns.names = ["domaine", "scenario"]
    df.to_csv(ROOT / "figures/climat/tracc_niveaux.csv", float_format="%.3f")

    def annee_tracc(niveau, points):
        ans, nivs = zip(*points)
        if niveau <= nivs[0]:
            p = (nivs[1] - nivs[0]) / (ans[1] - ans[0])
            return ans[0] + (niveau - nivs[0]) / p
        if niveau >= nivs[-1]:
            p = (nivs[-1] - nivs[-2]) / (ans[-1] - ans[-2])
            return ans[-1] + (niveau - nivs[-1]) / p
        return float(np.interp(niveau, nivs, ans))

    lisse = df.rolling(20, center=True).mean()
    points = {"France": TRACC_FR, "Monde": TRACC_MONDE}
    pd.set_option("display.width", 200)

    print("\n== Année où la moyenne glissante 20 ans atteint chaque niveau TRACC (année centrale)")
    for dom, pts in points.items():
        for exp in ["ssp370", "ssp585"]:
            r = lisse[(dom, exp)].dropna()
            cel = []
            for a, n in pts:
                ok = r[r >= n]
                cel.append(f"{n:+.1f} (TRACC {a}) : {int(ok.index[0]) if len(ok) else 'jamais'}")
            print(f"  {dom:6} {exp}  " + "  ".join(cel) + f"  | max lissé {r.max():+.2f} ({int(r.idxmax())})")

    print("\n== Année TRACC équivalente de chaque année du modèle (niveau lissé 20 ans)")
    ans = list(range(2020, 2091, 5))
    t = pd.DataFrame({f"{dom} {exp}": [annee_tracc(lisse.loc[a, (dom, exp)], points[dom]) for a in ans]
                      for dom in points for exp in ["ssp370", "ssp585"]}, index=ans)
    t.index.name = "modèle"
    print(t.round(0).astype(int).to_string())

    print("\n== Moyennes 2081-2100 : niveau et année TRACC équivalente")
    for dom in points:
        for exp in ["ssp370", "ssp585"]:
            v = df.loc[2081:2100, (dom, exp)].mean()
            print(f"  {dom:6} {exp}  {v:+.2f}  -> TRACC {annee_tracc(v, points[dom]):.0f}")

    print("\n== Écart France / monde du modèle (rapport des réchauffements lissés, France vs 1976-2005 + 0,6)")
    for exp in ["ssp370", "ssp585"]:
        fr = lisse[("France", exp)] + 0.6
        mo = lisse[("Monde", exp)]
        print(f"  {exp}  " + "  ".join(f"{a}: {fr[a] / mo[a]:.2f}" for a in [2030, 2050, 2070, 2090]))


if __name__ == "__main__":
    {"telecharger": telecharger, "analyser": analyser}[sys.argv[1]]()
