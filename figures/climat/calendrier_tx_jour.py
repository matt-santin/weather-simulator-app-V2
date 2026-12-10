"""Pics de chaleur annuels de MPI / ICON corrigé (E-OBS, 0,25°), SSP3-7.0 et SSP5-8.5.

    ~/Projets_data/VirtualEnv/weather_simulator_v2/bin/python figures/climat/calendrier_tx_jour.py   (LaCie branché)

Par année (civile ; l'été est entier dans un bloc du 21/12 au 20/12) et par scénario, 1976-2005 et 2015-2100 :
- France : Tx moyenne sur la France du jour le plus chaud (masque de figures/choix_modele/cmip6_test.py) ;
- NEU, WCE, EEU, MED : moyenne sur les mailles de terre de la région de la Tx maximale de l'année ; Europe :
  régions pondérées comme calendrier_tracc.W.
Écrit figures/climat/calendrier_tx_jour.csv (°C).
"""
import sys
from pathlib import Path as P

import numpy as np
import pandas as pd
import xarray as xr

ROOT = P(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "figures" / "climat"))
sys.path.insert(0, str(ROOT / "figures" / "choix_modele"))
import retard_europe as R  # noqa: E402
from cmip6_test import masque_france  # noqa: E402
from src.config import ARCHIVE  # noqa: E402

DOSSIERS = {"ssp370": ARCHIVE / "cordex/eur12_mpi_025_qdm_eobs", "ssp585": ARCHIVE / "cordex/eur12_mpi585_025_qdm_eobs"}
W = {"NEU": 0.34, "WCE": 0.41, "EEU": 0.04, "MED": 0.21}
OUT = ROOT / "figures/climat/calendrier_tx_jour.csv"


def fichier(s, y):
    exp = "historical" if y <= 2014 else s
    return next(DOSSIERS[s].glob(f"tasmax_*_{exp}_*_day_{y}0101-{y}1231.nc"))


def main():
    polys = R.polygones()
    masques, rows = None, []
    for s in DOSSIERS:
        for y in list(range(1976, 2006)) + list(range(2015, 2101)):
            if s == "ssp585" and y <= 2005:
                rows.append({**next(r for r in rows if r["scenario"] == "ssp370" and r["annee"] == y), "scenario": s})
                continue
            v = xr.open_dataset(fichier(s, y)).tasmax.load().astype("float64")
            if v.max() > 200:
                v = v - 273.15
            if masques is None:
                lat, lon = np.meshgrid(v.latitude.values, v.longitude.values, indexing="ij")
                terre = v.isel(time=0).notnull().values
                masques = {"France": masque_france(lat, lon, terre),
                           **{z: R.masque(polys[z], lat, lon) & terre for z in W}}
            a = v.values
            row = {"scenario": s, "annee": y, "France": float(np.nanmax(a[:, masques["France"]].mean(1)))}
            mx = np.nanmax(a, axis=0)
            for z in W:
                row[z] = float(mx[masques[z]].mean())
            row["Europe"] = sum(row[z] * w for z, w in W.items())
            rows.append(row)
            print(s, y, round(row["France"], 1), round(row["Europe"], 1), flush=True)
    pd.DataFrame(rows).to_csv(OUT, index=False, float_format="%.3f")
    print("écrit", OUT)


if __name__ == "__main__":
    main()
