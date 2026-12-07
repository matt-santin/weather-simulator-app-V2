"""Contrôle : à niveau de réchauffement égal, SSP3-7.0 et SSP5-8.5 de MPI / ICON donnent-ils le même climat ?

    python3 figures/climat/independance_scenarios.py telecharger
    ~/Projets_data/VirtualEnv/weather_simulator_v2/bin/python figures/climat/independance_scenarios.py analyser

Préalable au calendrier recalé (figures/climat/calendrier_tracc.py), qui mélange les années des deux scénarios
d'après le seul niveau de température moyenne annuelle européenne.

telecharger : tasmax, pr, rsds mensuels de MPI-ESM1-2-HR / ICON-CLM-202407-1-1 (CLMcom-DWD), EUR-12, historical
(à partir de 1976), ssp370, ssp585 ; catalogue STAC d'ESGF, SHA256 (src.download.cordex6) ; dans
data/cordex/niveaux/icon/ (à côté de tas, figures/climat/tracc_niveaux.py).

analyser :
  - séries annuelles et saisonnières par zone (régions du GIEC NEU, WCE, EEU, MED, France ; mailles terrestres
    sftlf >= 50 % ; Europe = régions pondérées par les mailles E-OBS, comme figures/climat/retard_europe_moyenne.py) ;
  - niveau : moyenne glissante 20 ans de tas annuelle, Europe, écart à 1976-2005 ;
  - pour chaque niveau atteint par les deux scénarios (+1,5 à +3,5 K), fenêtre de 20 ans centrée sur la
    première année où le niveau est atteint, dans chaque scénario ; écarts à 1976-2005 dans la fenêtre ;
  - différence SSP5-8.5 moins SSP3-7.0, comparée au bruit attendu entre deux moyennes de 20 ans
    (écart type interannuel des résidus d'une tendance quadratique, 1976-2100, SSP3-7.0, x racine(2/20)).
Écrit figures/climat/independance_scenarios.csv et affiche les tableaux.
"""
import sys
import time
from pathlib import Path as P

ROOT = P(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "figures" / "climat"))
sys.path.insert(0, str(ROOT / "figures" / "choix_modele"))
ICON = ROOT / "data" / "cordex" / "niveaux" / "icon"
VARS = ["tasmax", "pr", "rsds"]
EXPS = ["historical", "ssp370", "ssp585"]
W = {"NEU": 0.34, "WCE": 0.41, "EEU": 0.04, "MED": 0.21}
NIVEAUX = [1.5, 2.0, 2.5, 3.0, 3.5]
# (variable, saison, nom, relatif) ; relatif : écart en % de 1976-2005.
INDICATEURS = [("tas", "AN", "tas annuelle (K)", False), ("tasmax", "JJA", "Tx été (K)", False),
               ("tasmax", "DJF", "Tx hiver (K)", False), ("pr", "AN", "pluie annuelle (%)", True),
               ("pr", "JJA", "pluie été (%)", True), ("pr", "DJF", "pluie hiver (%)", True),
               ("rsds", "AN", "rayonnement annuel (W/m2)", False), ("rsds", "JJA", "rayonnement été (W/m2)", False)]


def telecharger():
    import src.download.cordex6 as c

    todo = []
    for var in VARS:
        for exp in EXPS:
            items = c.query(exp, "mon", var)
            if len(items) != 1:
                raise SystemExit(f"{var} {exp}: {len(items)} jeux de données")
            todo += [f for f in c.files_of(items[0]) if c.span(f["name"])[1] >= 1976]
    todo = [f for f in todo if not (ICON / f["name"]).exists()]
    print(f"{len(todo)} fichiers, {sum(f['size'] for f in todo) / 1e9:.2f} Go", flush=True)
    c.OUT = ICON
    failed = []
    for n, f in enumerate(todo, 1):
        for attempt in range(1, c.TRIES + 1):
            try:
                c.fetch(f)
                print(f"  [{n}/{len(todo)}] {f['name']}  {f['size'] / 1e6:4.0f} Mo  SHA256 ok", flush=True)
                break
            except Exception as err:
                print(f"  [{n}/{len(todo)}] {f['name']} essai {attempt} echoue : {type(err).__name__}", flush=True)
                if attempt == c.TRIES:
                    failed.append(f["name"])
                else:
                    time.sleep(10)
    if failed:
        print(f"{len(failed)} echecs, relancer : {failed}")


def series():
    """DataFrame annuel, colonnes (zone, scénario, variable, saison)."""
    import numpy as np
    import pandas as pd
    import xarray as xr

    import retard_europe as R
    from cmip6_test import masque_france

    polys = R.polygones()
    terre = xr.open_dataset(next(ICON.glob("sftlf_*.nc"))).sftlf.values >= 50
    cols = {}
    for exp in ["ssp370", "ssp585"]:
        for var in ["tas"] + VARS:
            ds = xr.open_mfdataset(sorted(ICON.glob(f"{var}_*_historical_*_mon_*.nc"))
                                   + sorted(ICON.glob(f"{var}_*_{exp}_*_mon_*.nc")), combine="by_coords")
            lat, lon = ds.lat.values, ds.lon.values
            y, x = ds[var].dims[-2:]
            for z in ["NEU", "WCE", "EEU", "MED", "France"]:
                m = masque_france(lat, lon, terre) if z == "France" else R.masque(polys[z], lat, lon) & terre
                s = ds[var].where(xr.DataArray(m, dims=(y, x))).mean((y, x)).load().to_series()
                t = ds.time.to_index()
                s.index = pd.to_datetime(pd.DataFrame({"year": t.year, "month": t.month, "day": 1}))
                s = s[~s.index.duplicated()].loc["1976":"2100"]
                j = pd.Series(s.index.days_in_month, s.index)
                for sai, mois in [("AN", range(1, 13)), ("JJA", [6, 7, 8]), ("DJF", [12, 1, 2])]:
                    e = s.index.month.isin(list(mois))
                    # Hiver : décembre compté avec l'année suivante.
                    an = s.index.year + ((s.index.month == 12) & (sai == "DJF"))
                    v = (s[e] * j[e]).groupby(an[e]).sum() / j[e].groupby(an[e]).sum()
                    nb = j[e].groupby(an[e]).size()
                    cols[(z, exp, var, sai)] = v[nb == len(mois)]
            print(f"{exp} {var} ok", flush=True)
    df = pd.DataFrame(cols)
    for exp in ["ssp370", "ssp585"]:
        for var in ["tas"] + VARS:
            for sai in ["AN", "JJA", "DJF"]:
                df[("Europe", exp, var, sai)] = sum(df[(a, exp, var, sai)] * w for a, w in W.items())
    return df.loc[1976:2100]


def analyser():
    import warnings

    import numpy as np
    import pandas as pd

    warnings.filterwarnings("ignore")
    df = series()
    ref = df.loc[1976:2005].mean()
    zones = ["Europe", "France", "NEU", "WCE", "EEU", "MED"]
    niveau = {e: (df[("Europe", e, "tas", "AN")] - ref[("Europe", e, "tas", "AN")]).rolling(20, center=True).mean()
              for e in ["ssp370", "ssp585"]}
    fen = {}
    for e in ["ssp370", "ssp585"]:
        for n in NIVEAUX:
            ok = niveau[e].index[niveau[e] >= n]
            fen[(e, n)] = int(ok[0]) if len(ok) else None
    print("Année centrale de la fenêtre 20 ans où l'Europe atteint chaque niveau (tas annuelle, vs 1976-2005) :")
    print("  " + "  ".join(f"+{n}: SSP3-7.0 {fen[('ssp370', n)]}, SSP5-8.5 {fen[('ssp585', n)]}" for n in NIVEAUX))

    lignes = []
    for z in zones:
        for var, sai, nom, rel in INDICATEURS:
            def ecart(e, a0):
                s = df[(z, e, var, sai)]
                r = ref[(z, e, var, sai)]
                v = s.loc[a0 - 10:a0 + 9].mean()
                return 100 * (v / r - 1) if rel else v - r
            # Bruit : résidus d'une tendance quadratique de la série SSP3-7.0.
            s = df[(z, "ssp370", var, sai)].dropna()
            s = 100 * (s / ref[(z, "ssp370", var, sai)] - 1) if rel else s
            res = s - np.polyval(np.polyfit(s.index, s.values, 2), s.index)
            bruit = res.std() * np.sqrt(2 / 20)
            for n in NIVEAUX:
                a, b = fen[("ssp370", n)], fen[("ssp585", n)]
                if a is None or b is None:
                    continue
                v370, v585 = ecart("ssp370", a), ecart("ssp585", b)
                lignes.append({"zone": z, "indicateur": nom, "niveau": n, "SSP3-7.0": v370, "SSP5-8.5": v585,
                               "diff": v585 - v370, "bruit": bruit, "diff/bruit": (v585 - v370) / bruit})
    t = pd.DataFrame(lignes)
    t.to_csv(ROOT / "figures/climat/independance_scenarios.csv", index=False, float_format="%.3f")
    pd.set_option("display.width", 220)
    for z in zones:
        print(f"\n== {z} : écart à 1976-2005 à niveau européen égal ; diff = SSP5-8.5 moins SSP3-7.0 ; "
              "bruit = 1 écart type attendu entre deux moyennes de 20 ans")
        u = t[t.zone == z].pivot_table(index="indicateur", columns="niveau", values="diff", sort=False)
        b = t[t.zone == z].groupby("indicateur", sort=False).bruit.first()
        u.columns = [f"diff +{c}" for c in u.columns]
        u["bruit"] = b
        v = t[t.zone == z].pivot_table(index="indicateur", columns="niveau", values="SSP3-7.0", sort=False)
        u["SSP3-7.0 à +3.0"] = v[3.0]
        print(u.round(2).to_string())
    print("\nPart des différences au-delà de 2 bruits : "
          f"{(t['diff/bruit'].abs() > 2).mean():.0%} ({int((t['diff/bruit'].abs() > 2).sum())} sur {len(t)})")
    print(t.loc[t["diff/bruit"].abs() > 2, ["zone", "indicateur", "niveau", "diff", "bruit"]].round(2).to_string(index=False))


if __name__ == "__main__":
    {"telecharger": telecharger, "analyser": analyser}[sys.argv[1]]()
