"""Calendrier recalé par tirage au sort pondéré (méthode du 10/12/2026).

    ~/Projets_data/VirtualEnv/weather_simulator_v2/bin/python figures/climat/calendrier_tirage.py

Cible : la droite de figures/climat/calendrier_tracc.py (niveau observé E-OBS 2016-2025 vers la référence 2100 :
médiane CMIP6 de l'Atlas du GIEC sous SSP3-7.0), réchauffement européen annuel (régions NEU, WCE, EEU, MED
pondérées) en écart à 1976-2005. Candidates : années 2015-2100 de MPI / ICON, SSP3-7.0 et SSP5-8.5.

Un tirage : les années servies sont tirées dans l'ordre, de 2026 à 2100. Pour chacune, chaque candidate encore libre
a un poids gaussien sur l'écart entre sa température annuelle européenne et la cible (SIGMA : variabilité d'une
année à l'autre autour de la moyenne 20 ans, 0,48 K E-OBS, 0,45 K modèle). La cible d'un tirage est corrigée de
RAPPEL fois l'écart moyen des 10 années servies précédentes (observé avant 2026). Chaque année du modèle sert une
fois au plus. Contraintes des blocs (année servie N : du 21/12/N-1 au 20/12/N de l'année du modèle) :
- année servie bissextile si et seulement si l'année du modèle l'est ;
- 2015 d'un seul scénario (leurs 21-31/12/2014 sont la même historique) ;
- le bloc de 2100 est prolongé jusqu'au 31/12 de son année du modèle : l'année suivante du même scénario n'est pas
  servie.

Tirage valide : moyenne glissante 20 ans servie (observé 2006-2025 devant) à TOL K de la cible au plus, de 2026 à
2100 ; première année servie à PREMIERE K de la cible au plus. Graines 0 à NTIRAGES-1.

Choix (décision du 10/12/2026) : parmi les tirages valides qui servent l'année IMPOSEE (2086 de SSP5-8.5, jour le
plus chaud de la simulation en France : Tx moyenne sur la France de 43,1 °C, figures/climat/calendrier_tx_jour.py),
celui dont l'écart 20 ans maximal est le plus petit.

Écrit figures/climat/calendrier_final.csv (annee, scenario, annee_modele, tas_modele, cible, debut, fin),
figures/climat/calendrier_tirage_saisons.csv (cache), affiche les contrôles.
"""
import calendar
import sys
import warnings
from pathlib import Path as P

import numpy as np
import pandas as pd

ROOT = P(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "figures" / "climat"))
import calendrier_tracc as T  # noqa: E402

warnings.filterwarnings("ignore")
SIGMA = 0.5
RAPPEL = 1.0
TOL = 0.10
PREMIERE = 0.5
NTIRAGES = 20000
IMPOSEE = ("ssp585", 2086)
CACHE = ROOT / "figures/climat/calendrier_tirage_saisons.csv"
OUT = ROOT / "figures/climat/calendrier_final.csv"


def saisons():
    """Tx d'été (JJA), tas d'hiver (DJF, décembre avec l'année suivante) et annuelle, par zone et scénario."""
    if CACHE.exists():
        df = pd.read_csv(CACHE, header=[0, 1, 2, 3], index_col=0)
        df.index = df.index.astype(int)
        return df
    import independance_scenarios as I

    df = I.series()
    df = df[[c for c in df.columns if (c[2], c[3]) in [("tasmax", "JJA"), ("tas", "DJF"), ("tas", "AN")]]]
    df.to_csv(CACHE, float_format="%.3f")
    return df


def candidates(anom):
    return pd.DataFrame([{"scenario": s, "annee": y, "tas": anom.loc[y, ("Europe", s)],
                          "bissextile": calendar.isleap(y)} for s in T.SCEN for y in range(2015, 2101)])


def tirage(c, cible, obs, seed):
    rng = np.random.default_rng(seed)
    years = list(T.CIBLES)
    tg = cible.values
    libre = np.ones(len(c), bool)
    pris = np.full(len(years), -1)
    tas, leap, scen, an = c.tas.values, c.bissextile.values, c.scenario.values, c.annee.values
    dev = list(obs)
    for k, yr in enumerate(years):
        t = tg[k] - RAPPEL * np.mean(dev[-10:])
        w = np.exp(-0.5 * ((tas - t) / SIGMA) ** 2) * libre * (leap == calendar.isleap(yr))
        if k == len(years) - 1:
            suiv = {(scen[j], an[j]) for j in pris[:k]}
            w = w * np.array([(s, a + 1) not in suiv for s, a in zip(scen, an)])
        j = rng.choice(len(c), p=w / w.sum())
        pris[k] = j
        libre[j] = False
        if an[j] == 2015:
            libre[an == 2015] = False
        dev.append(tas[j] - tg[k])
    return pris


def ecarts(anom, c, pris, cible):
    served = pd.Series(c.tas.values[pris], index=list(T.CIBLES))
    full = pd.concat([anom.loc[2006:2025, ("Europe", "eobs")], served])
    r = full.rolling(20, center=True, min_periods=10).mean().loc[2026:2100]
    return r - cible, served


def jours(cal):
    """Jours du modèle servis : (scénario, date) ; la période historique (avant 2015) est commune aux scénarios."""
    out = []
    for _, r in cal.iterrows():
        for d in pd.date_range(r.debut, r.fin):
            out.append(("hist" if d.year < 2015 else r.scenario, d))
    return out


def controles(anom, cible, cal):
    js = jours(cal)
    print(f"jours du modèle servis : {len(js)}, en double : {len(js) - len(set(js))}")
    print("bissextiles concordantes :", all(calendar.isleap(a) == calendar.isleap(m) for a, m in cal.annee_modele.items()))
    ln = [(pd.Timestamp(r.fin) - pd.Timestamp(r.debut)).days + 1 for _, r in cal.iterrows()]
    print("longueurs des blocs :", sorted(set(ln[:-1])), "; 2100 :", ln[-1])
    lignes = []
    for z in T.ZONES:
        s = T.servi(anom, cal, z).rolling(20, center=True, min_periods=10).mean()
        lignes.append({"zone": z, **{str(a): s.loc[a] - cible[z].loc[a] for a in [2030, 2050, 2070, 2090, 2100]}})
    print("moyenne 20 ans servie moins cible de la zone (K) :")
    print(pd.DataFrame(lignes).set_index("zone").round(2).to_string())
    sai = saisons()
    for z in ["Europe", "France"]:
        out = []
        for var, s_ in [("tasmax", "JJA"), ("tas", "DJF")]:
            serv = pd.Series([sai.loc[r.annee_modele, (z, r.scenario, var, s_)]
                              - sai.loc[1976:2005, (z, r.scenario, var, s_)].mean() for r in cal.itertuples()],
                             index=cal.index)
            rs = serv - serv.rolling(20, center=True, min_periods=10).mean()
            m = sai[(z, "ssp370", var, s_)].loc[1976:2100]
            rm = (m - m.rolling(20, center=True, min_periods=10).mean()).loc[2015:2100]
            out.append(f"{'été Tx' if s_ == 'JJA' else 'hiver tas'} {rs.std():.2f} K (modèle {rm.std():.2f})")
        print(f"dispersion autour de la moyenne 20 ans, {z} : " + " ; ".join(out))


def main():
    anom, cible, _ = T.donnees()
    c = candidates(anom)
    ce = cible["Europe"]
    pente = (ce.iloc[-1] - ce.iloc[0]) / (len(ce) - 1)
    obs = [anom.loc[y, ("Europe", "eobs")] - (ce.iloc[0] - pente * (2026 - y)) for y in range(2016, 2026)]
    jimp = int(c.index[(c.scenario == IMPOSEE[0]) & (c.annee == IMPOSEE[1])][0])
    valides, avec = [], []
    for seed in range(NTIRAGES):
        p = tirage(c, ce, obs, seed)
        d, served = ecarts(anom, c, p, ce)
        if d.abs().max() <= TOL and abs(served.iloc[0] - ce.iloc[0]) <= PREMIERE:
            valides.append(seed)
            if jimp in p:
                avec.append((d.abs().max(), seed, p))
    print(f"{NTIRAGES} tirages ; valides : {len(valides)} ; valides servant {IMPOSEE[1]} {IMPOSEE[0]} : {len(avec)}")
    dmax, seed, p = min(avec, key=lambda t: t[0])
    cal = pd.DataFrame({"annee": list(T.CIBLES), "scenario": c.scenario.values[p], "annee_modele": c.annee.values[p],
                        "tas_modele": c.tas.values[p].round(3), "cible": ce.values.round(3)}).set_index("annee")
    cal["debut"] = [f"{y - 1}-12-21" for y in cal.annee_modele]
    cal["fin"] = [f"{y}-12-20" for y in cal.annee_modele]
    cal.loc[2100, "fin"] = f"{cal.loc[2100, 'annee_modele']}-12-31"
    cal.to_csv(OUT)
    print(f"graine {seed} : écart 20 ans max {dmax:.2f} K ; SSP3-7.0 {int((cal.scenario == 'ssp370').sum())}, "
          f"SSP5-8.5 {int((cal.scenario == 'ssp585').sum())} ; années modèle {cal.annee_modele.min()}-"
          f"{cal.annee_modele.max()} ; {IMPOSEE[1]} {IMPOSEE[0]} servie en "
          f"{cal.index[(cal.scenario == IMPOSEE[0]) & (cal.annee_modele == IMPOSEE[1])][0]}")
    print("écrit", OUT)
    controles(anom, cible, cal)


if __name__ == "__main__":
    main()
