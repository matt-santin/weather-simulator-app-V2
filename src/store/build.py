"""Serving store: corrected CORDEX rewritten as long series per point, in Zarr.

    python -m src.store.build cordex tasmax [tasmin ...]
    python -m src.store.build era5 tasmax [tasmin ...]
    python -m src.store.build cordex010 tasmax tasmin tas
    python -m src.store.build era5land tasmax tasmin tas

Run from the repo root, with the external drive plugged in. WSA_MODEL picks the
CORDEX run (src.correction.models, MPI / ICON by default). The temperatures are
those of E-OBS in the past and calibrated on E-OBS in the future
(src.correction.reference; ERA5-Land or ERA5 where E-OBS lacks). The yearly
files stay the reference, on two grids:

    cordex     corrected CORDEX 1970-2100, 0.25 deg (src.correction.qdm)
    era5       daily ERA5 1970-2025, 0.25 deg (src.download.era5), the
               temperatures from E-OBS (ERA5 where it lacks)
    cordex010  corrected CORDEX, 1970-2100, 0.1 deg, land, temperatures only
               (src.correction.qdm010)
    era5land   temperatures 1970-2025, 0.1 deg: E-OBS (ERA5-Land,
               src.download.era5land, where it lacks)

The group names stay those of ERA5 and ERA5-Land whatever the reference: the
site reads which dataset an array holds, or was calibrated against, in its
attribute `reference` ({"name", "version", "fallback"}).

The store is a copy that can be deleted and rebuilt at any time. ERA5 and
ERA5-Land are stored under the CORDEX names and units, and masked to the cells
CORDEX covers on their grid, so that a place has both or neither. The 0.25 deg
grid is at the root (latitude, longitude, domain), the 0.1 deg one beside it
(latitude010, longitude010, domain010).

The yearly files hold whole maps, a year at a time: reading one point means
decompressing blocks of 122 days x 69 x 221 cells. The store turns them round:
one chunk holds 1970-2100 (47 847 days) for 2 x 2 cells, so any series at a
point, 3 months or 131 years, costs one chunk per variable. Chunks are packed
in shards of 20 x 20 cells, to keep the file count low (exFAT, object storage).

Values are stored as 16-bit integers, value = integer x step (0.01 in the
stored unit, 0.1 hPa for sea-level pressure, 0.1 W m-2 for solar radiation, 0.1 mm for precipitation: corrected pr reaches 1309 mm/day in
one cell, beyond 655.35), with a time delta filter and zstd. xarray decodes
them on reading (scale_factor, _FillValue). The rounding error is at most
step / 2.

The store is built one band of BAND latitudes (two rows of shards) at a time,
converted to integers year by year: about 2 GB of memory at 0.1 deg. The
attribute `built` is written last: an array without it is incomplete.

Every array built from CORDEX carries the description of its run in the
attribute `simulation` (Model.simulation): the site reads the name of the
model, the scenario and the calibration period there, and refuses to start if
the CORDEX arrays do not all describe the same run.

Reordered calendar (figures/climat/calendrier_tirage.py, docs/choix_modele_cmip6.md):
the CORDEX groups serve MPI-ESM1-2-HR / ICON-CLM in its own order up to
20/12/2025, then one model year per served year, drawn from SSP3-7.0 (mpi) and
SSP5-8.5 (mpi585) in the order of CALENDAR. A block runs from 21/12 of the year
before to 20/12 (31/12 for 2100), in the served calendar as in the model's.
Model years up to 2014 are historical, read from mpi in both scenarios. Each
source is a list of pieces of yearly files in served order (parts); the blocks
go with the arrays in the attribute `calendar`. Values are copied, never changed.

    WSA_STORE=data/serve/point_new.zarr python -m src.store.build cordex tasmax
    python -m src.store.build cordex tasmax --lignes 120-159   trial on a band
"""

import logging
import os
import shutil
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import dask.array
import netCDF4
import numpy as np
import pandas as pd
import xarray as xr
import zarr
from zarr.codecs import BloscCodec
from zarr.codecs.numcodecs import Delta

from src.config import ARCHIVE, DATA, ROOT
from src.correction import qdm010
from src.correction.models import MODEL, MODELS
from src.correction.qdm import ERA5_DAILY, TEMPS, YEARS, out
from src.correction.remap import yearly

STORE = Path(os.environ.get("WSA_STORE", DATA / "serve" / "point.zarr"))
CALENDAR = ROOT / "figures" / "climat" / "calendrier_final.csv"
OWN_END = pd.Timestamp("2025-12-20")  # last day served in the run's own order
SCENARIO_MODEL = {"ssp370": "mpi", "ssp585": "mpi585"}
SCENARIO_LABEL = {"ssp370": "SSP3-7.0", "ssp585": "SSP5-8.5"}
ROWS: tuple[int, int] | None = None  # --lignes: build only these latitudes (trial)
CHUNK = 2   # cells per chunk, in latitude and longitude
SHARD = 20  # cells per shard, idem
BAND = 2 * SHARD  # latitudes read at a time
LAND_FIELD = {"tas": "t2m", "tasmax": "t2mmax", "tasmin": "t2mmin"}  # ERA5-Land field
EOBS = {"name": "E-OBS", "version": "v33.0e"}


def eobs_file(fine: bool, name: str, year: int):
    """E-OBS temperature on a site grid, in K (src.correction.reference)."""
    return ARCHIVE / "eobs" / ("ref_010" if fine else "ref_025") / f"{name}_ref_day_{year}0101-{year}1231.nc"


def eobs(name: str) -> bool:
    return name in TEMPS


def reference(fine: bool, name: str) -> dict[str, str]:
    """What an array holds (ERA5, ERA5-Land) or was calibrated against (CORDEX)."""
    base = {"name": "ERA5-Land" if fine else "ERA5", "version": "", "fallback": ""}
    return EOBS | {"fallback": base["name"]} if eobs(name) else base


@dataclass(frozen=True)
class Var:
    units: str
    convert: Callable[[np.ndarray], np.ndarray]  # CORDEX units to stored units
    dtype: str  # int16 for signed values, uint16 for values >= 0
    step: float
    era5: str  # ERA5 field
    from_era5: Callable[[np.ndarray], np.ndarray]  # ERA5 units to stored units


def kelvin(x):
    return x - 273.15


def per_day(x):
    return x * 86400


def same(x):
    return x


def metres(x):
    return x * 1000


def percent(x):
    return x * 100


def hectopascals(x):
    return x / 100


def per_second(x):
    return x / 86400


VARS = {
    "tasmax": Var("degC", kelvin, "int16", 0.01, "mx2t", kelvin),
    "tasmin": Var("degC", kelvin, "int16", 0.01, "mn2t", kelvin),
    "tas": Var("degC", kelvin, "int16", 0.01, "t2m", kelvin),
    "pr": Var("mm/day", per_day, "uint16", 0.1, "tp", metres),
    "clt": Var("%", same, "uint16", 0.01, "tcc", percent),
    "hurs": Var("%", same, "uint16", 0.01, "hurs", same),
    "sfcWind": Var("m/s", same, "uint16", 0.01, "si10", same),
    # Sea-level pressure, for the isobars of the maps (ERA5 msl, CORDEX psl).
    "psl": Var("hPa", hectopascals, "uint16", 0.1, "msl", hectopascals),
    # Solar radiation reaching the ground, for the reference evapotranspiration
    # of the soil water balance (src.app.domain.et0). ERA5 ssrd is a daily sum.
    "rsds": Var("W m-2", same, "uint16", 0.1, "ssrd", per_second),
}


@dataclass(frozen=True)
class Source:
    years: range
    path: Callable[[str, int], object]  # (variable, year) to the yearly file
    field: Callable[[str], str]  # variable to its name in the file
    convert: Callable[[str], Callable]  # variable to its conversion
    fine: bool = False  # 0.1 deg grid, temperatures only
    simulated: bool = False  # CORDEX: the run's description goes with the data


@dataclass(frozen=True)
class Part:
    """Days first:stop (0-based) of one yearly file, served in a row."""
    path: Path
    year: int  # of the file
    first: int
    stop: int


def model_file(fine: bool, name: str, model: str, year: int) -> Path:
    """Corrected yearly file of a run (src.correction.qdm.out, qdm010.OUT)."""
    m = MODELS[model]
    suffix = "_010_qdm_eobs" if fine else "_025_qdm_eobs" if name in TEMPS else "_025_qdm"
    return ARCHIVE / "cordex" / (m.out + suffix) / m.yearly(name, year)


def calendar() -> pd.DataFrame:
    """Blocks of the reordered calendar, one per served year from 2026, checked:
    consecutive served years, served and model blocks of equal length, the
    served block from 21/12 of the year before to 20/12 (31/12 for the last)."""
    cal = pd.read_csv(CALENDAR, parse_dates=["debut", "fin"])
    if list(cal.annee) != list(range(OWN_END.year + 1, YEARS[-1] + 1)):
        raise ValueError("calendrier : annees servies non consecutives")
    for r in cal.itertuples():
        start = pd.Timestamp(f"{r.annee - 1}-12-21")
        end = pd.Timestamp(f"{r.annee}-12-31" if r.annee == YEARS[-1] else f"{r.annee}-12-20")
        if (r.fin - r.debut) != (end - start) or r.debut.year != r.annee_modele - 1 \
                or r.debut.strftime("%m-%d") != "12-21" or r.scenario not in SCENARIO_MODEL:
            raise ValueError(f"calendrier {r.annee} : bloc {r.debut.date()}-{r.fin.date()} invalide")
    return cal


def calendar_parts(fine: bool, name: str) -> list[Part]:
    """Served days 1970-2100 as pieces of the runs' yearly files: own order up
    to OWN_END, then the blocks of the calendar. No model day twice among the
    blocks; SSP3-7.0 years 2015-2025 drawn by the calendar are also served in
    the own order before OWN_END, a period the site shows from ERA5."""
    def piece(model: str, a: pd.Timestamp, b: pd.Timestamp) -> Part:
        if a.year <= MODELS[model].hist_end:
            model = "mpi"  # historical: the same simulation in both scenarios
        return Part(model_file(fine, name, model, a.year), a.year, a.dayofyear - 1, b.dayofyear)

    parts = [piece("mpi", pd.Timestamp(f"{y}-01-01"), pd.Timestamp(f"{y}-12-31"))
             for y in range(YEARS[0], OWN_END.year)]
    parts.append(piece("mpi", pd.Timestamp(f"{OWN_END.year}-01-01"), OWN_END))
    own = len(parts)
    for r in calendar().itertuples():
        a = r.debut
        while a <= r.fin:
            b = min(r.fin, pd.Timestamp(f"{a.year}-12-31"))
            parts.append(piece(SCENARIO_MODEL[r.scenario], a, b))
            a = b + pd.Timedelta(days=1)
    seen = set()
    for p in parts[own:]:
        for d in range(p.first, p.stop):
            if (p.path, d) in seen:
                raise ValueError(f"calendrier : jour {d} de {p.path.name} servi deux fois")
            seen.add((p.path, d))
    return parts


def calendar_attr() -> dict:
    """The blocks as the site reads them (attribute `calendar`)."""
    return {"own_end": OWN_END.strftime("%Y-%m-%d"), "file": "figures/climat/calendrier_final.csv",
            "blocks": [{"year": int(r.annee), "scenario": SCENARIO_LABEL[r.scenario],
                        "model_year": int(r.annee_modele),
                        "start": f"{r.annee - 1}-12-21", "end": f"{r.annee}-{r.fin:%m-%d}",
                        "model_start": f"{r.debut:%Y-%m-%d}", "model_end": f"{r.fin:%Y-%m-%d}"}
                       for r in calendar().itertuples()]}


def parts(src: str, name: str) -> list[Part]:
    """What the served days of a group are made of, in order."""
    s = SOURCES[src]
    if s.simulated:
        return calendar_parts(s.fine, name)
    return [Part(s.path(name, y), y, 0, 366 if y % 4 == 0 and (y % 100 or y % 400 == 0) else 365)
            for y in s.years]


SOURCES = {
    "cordex": Source(YEARS, lambda n, y: out(n) / yearly(n, y),
                     lambda n: n, lambda n: VARS[n].convert, simulated=True),
    "era5": Source(range(1970, 2026),
                   lambda n, y: eobs_file(False, n, y) if eobs(n)
                   else ERA5_DAILY / f"{VARS[n].era5}_ERA5_day_{y}0101-{y}1231.nc",
                   lambda n: n if eobs(n) else VARS[n].era5,
                   lambda n: kelvin if eobs(n) else VARS[n].from_era5),
    "cordex010": Source(YEARS, lambda n, y: qdm010.OUT / yearly(n, y),
                        lambda n: n, lambda n: kelvin, fine=True, simulated=True),
    "era5land": Source(range(1970, 2026),
                       lambda n, y: eobs_file(True, n, y) if eobs(n) else qdm010.land_file(LAND_FIELD[n], y),
                       lambda n: n if eobs(n) else LAND_FIELD[n], lambda n: kelvin, fine=True),
}

logging.basicConfig(format="%(asctime)s %(message)s", level=logging.INFO, datefmt="%H:%M:%S")
log = logging.getLogger("build")


def fill(dtype: str) -> int:
    return int(np.iinfo(dtype).min if dtype == "int16" else np.iinfo(dtype).max)


def grid_file(fine: bool):
    """The corrected file that defines a grid: its cells with values are the domain."""
    return (qdm010.OUT if fine else out("tasmax")) / yearly("tasmax", YEARS[0])


def domain(fine: bool = False) -> np.ndarray:
    """CORDEX domain on the grid: True where the corrected fields have values."""
    with xr.open_dataset(grid_file(fine)) as ds:
        return np.isfinite(ds.tasmax[0].values)


def write_domain() -> None:
    """The CORDEX domain of each grid, 1 inside: lets the server tell a covered
    place without reading a series. The 0.25 deg one through xarray, at the
    root; the 0.1 deg one, once its files exist, as plain arrays beside it,
    with the E-OBS masks (write_eobs_mask)."""
    with xr.open_dataset(grid_file(False)) as ds:
        lat, lon = ds.latitude.values, ds.longitude.values
    da = xr.DataArray(domain().astype("uint8"), dims=("latitude", "longitude"),
                      coords={"latitude": lat, "longitude": lon}, name="domain")
    da.to_dataset().to_zarr(STORE, mode="a", zarr_format=3, consolidated=False)
    if not grid_file(True).exists():
        return
    with xr.open_dataset(grid_file(True)) as ds:
        lat, lon = ds.latitude.values, ds.longitude.values
    root = zarr.open_group(STORE, mode="a")
    for key, data in (("latitude010", lat), ("longitude010", lon),
                      ("domain010", domain(True).astype("uint8"))):
        root.create_array(key, data=data, overwrite=True)
    write_eobs_mask(root)
    write_elevation(root)


def elevation_file(fine: bool):
    """Mean altitude of the E-OBS cells, on the E-OBS grid."""
    name = "elev_ens_0.1deg_reg_v33.0e.nc" if fine else "elev_ens_0.25deg_reg_v33.0e.nc"
    return ARCHIVE / "eobs" / ("0.1deg" if fine else "") / name


def elevation(fine: bool) -> np.ndarray:
    """Altitude of the site's cells, in metres, NaN where E-OBS has none (sea,
    outside its extent). The E-OBS grid is shifted by half a cell from the
    site's: a site cell takes the mean of the four E-OBS cells that meet at its
    centre, those of them that have a value."""
    with xr.open_dataset(grid_file(fine)) as ref:
        lat, lon = ref.latitude.values, ref.longitude.values
    half = abs(lat[1] - lat[0]) / 2
    with xr.open_dataset(elevation_file(fine)) as ds:
        corners = np.stack([
            ds.elevation.reindex(latitude=lat + a * half, longitude=lon + b * half,
                                 method="nearest", tolerance=half / 5).values
            for a in (-1, 1) for b in (-1, 1)])
    seen = np.isfinite(corners).sum(0)
    mean = np.where(seen > 0, np.nansum(corners, axis=0) / np.maximum(seen, 1), np.nan)
    return np.where(domain(fine), mean, np.nan).astype("float32")


def write_elevation(root: zarr.Group) -> None:
    """The altitude of each grid's cells (`elevation`, `elevation010`): the site
    does not count snow on the ground above a given altitude."""
    for fine, key in ((False, "elevation"), (True, "elevation010")):
        if not (elevation_file(fine).exists() and grid_file(fine).exists()):
            continue
        arr = root.create_array(key, data=elevation(fine), overwrite=True)
        arr.attrs.update({"units": "m", "source": "E-OBS v33.0e, elev_ens"})


def write_eobs_mask(root: zarr.Group) -> None:
    """Where the temperatures come from E-OBS (1) or its fallback (0), on each
    grid, inside the domain (src.correction.reference, source.nc): the site names
    the dataset of each place."""
    for fine, key in ((False, "eobs"), (True, "eobs010")):
        with xr.open_dataset(eobs_file(fine, "tas", 1970).with_name("source.nc")) as ds, \
                xr.open_dataset(grid_file(fine)) as ref:
            if not (np.array_equal(ds.latitude.values, ref.latitude.values)
                    and np.array_equal(ds.longitude.values, ref.longitude.values)):
                raise ValueError(f"{key} : grille differente de CORDEX")
            mask = (ds.source.values == 1) & domain(fine)
        arr = root.create_array(key, data=mask.astype("uint8"), overwrite=True)
        arr.attrs["reference"] = reference(fine, "tas")


def grid(src: str, name: str) -> tuple[pd.DatetimeIndex, np.ndarray, np.ndarray]:
    """Days, latitudes and longitudes of the yearly files, checked year by year
    against each other and against the CORDEX grid of the same resolution."""
    s = SOURCES[src]
    days = pd.date_range(f"{s.years[0]}-01-01", f"{s.years[-1]}-12-31", freq="D")
    with xr.open_dataset(grid_file(s.fine)) as ds:
        lat, lon = ds.latitude.values, ds.longitude.values
    ps = parts(src, name)
    if sum(p.stop - p.first for p in ps) != len(days):
        raise ValueError(f"{src} {name} : {sum(p.stop - p.first for p in ps)} jours servis, {len(days)} attendus")
    for path, y in sorted({(p.path, p.year) for p in ps}):
        with xr.open_dataset(path) as ds:
            full = pd.date_range(f"{y}-01-01", f"{y}-12-31", freq="D")
            if not ds.time.to_index().normalize().equals(full):
                raise ValueError(f"{path.name} : jours manquants ou en trop")
            if not (np.array_equal(ds.latitude.values, lat) and np.array_equal(ds.longitude.values, lon)):
                raise ValueError(f"{path.name} : grille differente de CORDEX")
    return days, lat, lon


def create(src: str, name: str, days, lat, lon) -> zarr.Array:
    """Empty array with its coordinates and CF attributes, written by xarray so
    that xarray decodes it; the values are then written raw, band by band."""
    v = VARS[name]
    shape = (len(days), len(lat), len(lon))
    empty = dask.array.zeros(shape, dtype="float32", chunks=(len(days), SHARD, len(lon)))
    da = xr.DataArray(empty, dims=("time", "latitude", "longitude"),
                      coords={"time": days, "latitude": lat, "longitude": lon},
                      name=name, attrs={"units": v.units})
    encoding = {name: {
        "dtype": v.dtype,
        "scale_factor": v.step,
        "_FillValue": fill(v.dtype),
        "chunks": (len(days), CHUNK, CHUNK),
        "shards": (len(days), SHARD, SHARD),
        "filters": [Delta(dtype=v.dtype)],
        "compressors": [BloscCodec(cname="zstd", clevel=5, shuffle="shuffle")],
    }}
    shutil.rmtree(STORE / src / name, ignore_errors=True)
    # A group whose period changed is rebuilt whole: its time axis cannot be resized.
    if (STORE / src / "time").exists():
        old = zarr.open_array(STORE / src / "time", mode="r")
        if old.shape[0] != len(days):
            log.info("%s : periode changee, groupe recree", src)
            shutil.rmtree(STORE / src)
    da.to_dataset().to_zarr(STORE, group=src, mode="a", encoding=encoding,
                            compute=False, zarr_format=3, consolidated=False)
    return zarr.open_array(STORE / src / name, mode="r+")


def band(src: str, name: str, i0: int, i1: int, inside: np.ndarray) -> np.ndarray:
    """Rows i0:i1 of every year, as stored integers (days, rows, longitudes);
    cells outside the CORDEX domain left empty."""
    s, v = SOURCES[src], VARS[name]
    info = np.iinfo(v.dtype)
    # The fill value is reserved: the minimum of int16, the maximum of uint16.
    low, high = (info.min + 1, info.max) if v.dtype == "int16" else (info.min, info.max - 1)
    out = []
    for p in parts(src, name):
        with netCDF4.Dataset(p.path) as ds:
            var = ds[s.field(name)]
            var.set_auto_mask(False)
            x = s.convert(name)(var[p.first:p.stop, i0:i1, :])
        q = np.round(x / v.step)
        ok = np.isfinite(q) & inside[i0:i1]
        if (q[ok] < low).any() or (q[ok] > high).any():
            raise ValueError(f"{src} {name} {p.path.name} lignes {i0}-{i1} : valeurs hors de la plage de "
                             f"{v.dtype} ({np.nanmin(x):.2f} a {np.nanmax(x):.2f} {v.units})")
        out.append(np.where(ok, q, fill(v.dtype)).astype(v.dtype))
    return np.concatenate(out)


def verify(src: str, name: str, inside: np.ndarray, n: int = 200) -> float:
    """Largest gap between the store, read through xarray, and the yearly
    files, over n random (point, piece) pairs where the point has data. The
    pieces follow the calendar: half of them are drawn after OWN_END."""
    s = SOURCES[src]
    rng = np.random.default_rng(0)
    store = xr.open_zarr(STORE, group=src, consolidated=False)[name]
    ps = parts(src, name)
    offsets = np.cumsum([0] + [p.stop - p.first for p in ps])
    late = [k for k in range(len(ps)) if offsets[k] >= (OWN_END - pd.Timestamp(f"{YEARS[0]}-01-01")).days + 1]
    rows = range(*ROWS) if ROWS else range(inside.shape[0])
    worst = 0.0
    for t in range(n):
        k = int(rng.choice(late if late and t % 2 else len(ps)))
        p = ps[k]
        i, j = int(rng.choice(rows)), int(rng.integers(inside.shape[1]))
        with xr.open_dataset(p.path) as ds:
            a = s.convert(name)(ds[s.field(name)][p.first:p.stop, i, j].values.astype("float64"))
        if not inside[i, j]:
            a[:] = np.nan
        b = store[offsets[k]:offsets[k + 1], i, j].values
        if not np.array_equal(np.isnan(a), np.isnan(b)):
            raise ValueError(f"{src} {name} {p.path.name} ({i}, {j}) : mailles vides differentes")
        if np.isfinite(a).any():
            worst = max(worst, float(np.nanmax(np.abs(a - b))))
    return worst


def build(src: str, name: str) -> None:
    t0 = time.time()
    step = VARS[name].step
    days, lat, lon = grid(src, name)
    inside = domain(SOURCES[src].fine)
    arr = create(src, name, days, lat, lon)
    log.info("%s %s : %d jours, %d x %d mailles%s, reference %s", src, name, len(days), len(lat), len(lon),
             f", {MODEL.driving} / {MODEL.regional}" if SOURCES[src].simulated else "",
             reference(SOURCES[src].fine, name)["name"])
    first, last = ROWS if ROWS else (0, len(lat))
    for i0 in range(first - first % BAND, last, BAND):
        i1 = min(i0 + BAND, len(lat))
        arr[:, i0:i1, :] = band(src, name, i0, i1, inside)
        log.info("%s %s : lignes %d-%d ecrites, %.0f s", src, name, i0, i1 - 1, time.time() - t0)
    size = sum(p.stat().st_size for p in (STORE / src / name).rglob("*") if p.is_file())
    worst = verify(src, name, inside)
    # Half a step, plus the float32 rounding of the source files (3e-5 K at 300 K).
    if worst > step / 2 + 1e-4:
        raise ValueError(f"{src} {name} : ecart maximal {worst:.4f}, au-dela de {step / 2}")
    if SOURCES[src].simulated:
        arr.attrs["simulation"] = MODELS["mpi"].simulation() | {"scenario": "SSP3-7.0, SSP5-8.5"}
        arr.attrs["calendar"] = calendar_attr()
    arr.attrs["reference"] = reference(SOURCES[src].fine, name)
    arr.attrs["built"] = time.strftime("%Y-%m-%d %H:%M")
    log.info("%s %s : %.2f Go, ecart maximal au fichier source %.4f %s, %.0f min",
             src, name, size / 1e9, worst, VARS[name].units, (time.time() - t0) / 60)


def main(argv: list[str]) -> int:
    global ROWS
    if "--lignes" in argv:
        k = argv.index("--lignes")
        a, b = argv[k + 1].split("-")
        ROWS = (int(a), int(b) + 1)
        argv = argv[:k] + argv[k + 2:]
    if MODEL.key != "mpi":
        print("Le calendrier recale ne sert que MPI / ICON (WSA_MODEL=mpi)")
        return 1
    src, names = (argv[0], argv[1:]) if argv else (None, [])
    known = LAND_FIELD if src in SOURCES and SOURCES[src].fine else VARS
    unknown = [n for n in names if n not in known]
    if src not in SOURCES or not names or unknown:
        print(f"Usage : python -m src.store.build {{{'|'.join(SOURCES)}}} <variables>\n"
              f"Variables possibles : {' '.join(VARS)}")
        return 1
    STORE.parent.mkdir(parents=True, exist_ok=True)
    write_domain()
    handler = logging.FileHandler(STORE.parent / "build.log")
    handler.setFormatter(logging.Formatter("%(asctime)s %(message)s", "%Y-%m-%d %H:%M:%S"))
    log.addHandler(handler)
    for name in names:
        try:
            build(src, name)
        except Exception:
            log.exception("%s %s : echec", src, name)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
