"""La référence européenne du calendrier recalé dépend-elle du scénario ?

    ~/Projets_data/VirtualEnv/weather_simulator_v2/bin/python figures/climat/reference_scenarios.py telecharger
    ~/Projets_data/VirtualEnv/weather_simulator_v2/bin/python figures/climat/reference_scenarios.py analyser

La référence de figures/climat/calendrier_tracc.py (ref_europe) est le réchauffement de l'Europe (régions AR6
NEU, WCE, EEU, MED pondérées par les mailles E-OBS) quand le globe franchit +1,5, +2, +3 °C (TRACC 2030, 2050,
2100), médiane de 34 modèles CMIP6 sous SSP5-8.5 (Atlas du GIEC AR6). Ici, même calcul sous SSP1-2.6, SSP2-4.5
et SSP3-7.0, pour les modèles qui franchissent le niveau (moyenne glissante 20 ans centrée, donc au plus tard
vers 2090) ; comparaison à SSP5-8.5 sur les mêmes modèles (écart apparié).

telecharger : fichiers CMIP6_<modèle>_<scénario>_<membre>.csv de l'Atlas (tas terres et terres + mers), pour
              les modèles et membres qui ont déjà historical et ssp585 dans data/atlas.
analyser    : figures/climat/reference_scenarios.csv et tableau à l'écran.
"""
import json
import sys
import urllib.request
import warnings
from pathlib import Path as P

import numpy as np
import pandas as pd

ROOT = P(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "figures" / "climat"))
import retard_europe as R  # noqa: E402

warnings.filterwarnings("ignore")
W = pd.Series({"NEU": 0.34, "WCE": 0.41, "EEU": 0.04, "MED": 0.21})  # comme calendrier_tracc.py
SCENARIOS = ["ssp126", "ssp245", "ssp370", "ssp585"]
OUT = ROOT / "figures" / "climat" / "reference_scenarios.csv"


def membres():
    """(modèle, membre) qui ont historical et ssp585 dans data/atlas."""
    out = set()
    for f in (R.ATLAS / "CMIP6_tas_land").glob("CMIP6_*_ssp585_*.csv"):
        _, mo, _, me = f.stem.split("_")
        if (R.ATLAS / "CMIP6_tas_land" / f"CMIP6_{mo}_historical_{me}.csv").exists():
            out.add((mo, me))
    return out


def telecharger():
    garde = membres()
    for dossier in R.DOSSIERS:
        with urllib.request.urlopen(R.API + dossier, timeout=120) as r:
            noms = [x["name"] for x in json.load(r)]
        dest = R.ATLAS / dossier.rsplit("/", 1)[1]
        n = 0
        for nom in noms:
            _, mo, exp, me = nom.removesuffix(".csv").split("_")
            if exp in SCENARIOS[:-1] and (mo, me) in garde:
                if not (dest / nom).exists():
                    urllib.request.urlretrieve(R.RAW + dossier + "/" + nom, dest / nom)
                n += 1
        print(f"{dest.name}: {n} fichiers ssp126 / ssp245 / ssp370", flush=True)


def serie(mo, me, exp):
    parts = []
    for e in ("historical", exp):
        terre = R.annuel_csv(R.ATLAS / "CMIP6_tas_land" / f"CMIP6_{mo}_{e}_{me}.csv", list(W.index))
        monde = R.annuel_csv(R.ATLAS / "CMIP6_tas_landsea" / f"CMIP6_{mo}_{e}_{me}.csv", ["world"])
        parts.append(terre.join(monde))
    s = pd.concat(parts)
    return s[~s.index.duplicated(keep="last")]


def analyser():
    gcm = R.serie_atlas("MPI-ESM1-2-HR", "ssp370")
    decal = ((gcm.loc[1976:2005, list(W.index)].mean() - gcm.loc[1850:1900, list(W.index)].mean()) * W).sum()
    rows = []
    for mo, me in sorted(membres()):
        for exp in SCENARIOS:
            f = R.ATLAS / "CMIP6_tas_land" / f"CMIP6_{mo}_{exp}_{me}.csv"
            if not f.exists():
                continue
            s = serie(mo, me, exp)
            a = s - s.loc[1850:1900].mean()
            eu = (a[list(W.index)] * W).sum(1).rolling(20, center=True).mean()
            mw = a.world.rolling(20, center=True).mean()
            for an, g in R.NIVEAUX:
                idx = mw.index[mw >= g]
                rows.append({"modele": mo, "scenario": exp, "niveau": g, "annee_tracc": an,
                             "annee": int(idx[0]) if len(idx) else np.nan,
                             "europe": eu.loc[idx[0]] - decal if len(idx) else np.nan})
    d = pd.DataFrame(rows)
    d.to_csv(OUT, index=False)

    lignes = []
    for g in [g for _, g in R.NIVEAUX]:
        ref = d[(d.niveau == g) & (d.scenario == "ssp585")].set_index("modele").europe
        for exp in SCENARIOS:
            x = d[(d.niveau == g) & (d.scenario == exp)].set_index("modele")
            dispo, ok = len(x), x.europe.dropna()
            ecart = (ok - ref.reindex(ok.index)).dropna()
            lignes.append({"monde": f"+{g}", "scenario": exp, "modeles": f"{len(ok)}/{dispo}",
                           "mediane": ok.median(), "p17": ok.quantile(0.17), "p83": ok.quantile(0.83),
                           "ssp585 memes modeles": ref.reindex(ok.index).median(),
                           "ecart apparie median": ecart.median() if exp != "ssp585" else np.nan,
                           "ecart p17": ecart.quantile(0.17) if exp != "ssp585" else np.nan,
                           "ecart p83": ecart.quantile(0.83) if exp != "ssp585" else np.nan,
                           "annee mediane": x.annee.dropna().median()})
    t = pd.DataFrame(lignes)
    with pd.option_context("display.width", 200, "display.float_format", "{:.2f}".format):
        print(f"Europe (NEU, WCE, EEU, MED pondérés), écart à 1976-2005 (décalage MPI {decal:.2f} K)")
        print(t.to_string(index=False))


if __name__ == "__main__":
    {"telecharger": telecharger, "analyser": analyser}[sys.argv[1]]()
