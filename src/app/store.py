"""The serving store (src.store.build), read point by point.

Two sources, each serving one period:

- era5: the ERA5 reanalysis, 1970-2025, days that happened;
- cordex: corrected CORDEX, 2027-2100, a plausible trajectory, not a forecast.

2026 is served by neither: the year is not over in ERA5, and CORDEX there
would show a fictional weather for a year the visitor remembers.

Two grids. Everything at 0.25 deg; the temperatures also at 0.1 deg, over
land (era5land and cordex010), which keeps the relief the coarse grid smooths. A place takes its temperatures from the
nearest 0.1 deg cell if one lies within FINE_RADIUS (99.9 % of the coarse
cells that are mostly land have one; small islands and the sea do not), and
from its 0.25 deg cell otherwise. Without the 0.1 deg arrays, the store serves
0.25 deg everywhere.

The simulation is named by the store, not by this code: every cordex and
cordex010 array carries the description of its run (attribute `simulation`,
written by src.store.build), and they must all carry the same one.

So are the datasets: every array says what it holds, or was calibrated
against (attribute `reference`: ERA5, ERA5-Land, or E-OBS with its fallback).
Where the temperatures come from E-OBS, the masks `eobs` and `eobs010` tell,
cell by cell, E-OBS (1) from its fallback (0).

The solar radiation `rsds` (era5 and cordex, 0.25 deg) is optional: without it
the soil water balance is not computed.

The available water of the soil, `soil_capacity` (mm, 0.25 deg, src.store.capacity),
is optional too: without it, or on a cell without a value, the balance takes
thresholds.SOIL_CAPACITY_MM. It is read by the balance and never served.

The altitude of the cells, `elevation` and `elevation010` (metres, E-OBS, NaN
where E-OBS has none), is optional: without it a place has no known altitude.

A place given with its own altitude has its temperatures brought from the
altitude of the cell to its own (src.app.domain.altitude), at the reading, past
and simulated days alike: every figure of the site goes through `values`.

zarr is read directly rather than through xarray: the server needs integer
chunks and three attributes, and importing xarray and pandas would double its
start-up time. A series costs one chunk per variable, whatever its length.

A page asks six things of the same place (the days, their normals, the summary,
every year, the kinds, the climate), and each reads the same chunks: the whole
series of a variable at a cell is kept as it is stored, in integers, for the
next call (KEPT series, the least recently used dropped first).
"""

from __future__ import annotations

import functools
import os
import threading
from collections import OrderedDict
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import zarr

from src.app.domain import altitude, thresholds
from src.config import DATA

STORE = Path(os.environ.get("WSA_STORE", DATA / "serve" / "point.zarr"))
# Trial (figures/climat/coutures.py): a CSV (annee, annee_modele) serving each CORDEX year from another year of the
# same run. Unset: the run in its own order.
CALENDAR = os.environ.get("WSA_CALENDRIER")


@functools.lru_cache(maxsize=4)
def calendar_days(first: date, n: int) -> np.ndarray | None:
    """For the n days from `first`, the index of the day actually read: the same day of the year in the model
    year the calendar serves (29 February of a common year read as the 28th, and skipped the other way)."""
    if not CALENDAR:
        return None
    import csv

    with open(CALENDAR) as f:
        years = {int(r["annee"]): int(r["annee_modele"]) for r in csv.DictReader(f)}
    out = np.arange(n)
    for k in range(n):
        day = first + timedelta(days=k)
        model = years.get(day.year)
        if model is None:
            continue
        try:
            source = day.replace(year=model)
        except ValueError:  # 29 February, model year not a leap year
            source = date(model, 2, 28)
        out[k] = (source - first).days
    if out.min() < 0 or out.max() >= n:
        raise RuntimeError(f"{CALENDAR}: annee hors du stockage")
    return out

# Stored name to the field of the daily record.
FIELDS = {
    "tasmax": "temperature_max",
    "tasmin": "temperature_min",
    "tas": "temperature_mean",
    "pr": "precipitation",
    "clt": "cloud_cover",
    "hurs": "relative_humidity_mean",
    "sfcWind": "wind_speed_mean",
}

# Stored beside them when the store has it, and read by name only: the solar
# radiation of the soil water balance (src.app.api.soil). Never in a daily record.
EXTRAS = ("rsds",)

EPOCH = date(1970, 1, 1)
TEMPERATURES = ("tasmax", "tasmin", "tas")
FINE = {"era5": "era5land", "cordex": "cordex010"}
FINE_RADIUS = 0.1  # degrees, in latitude and in longitude
# Whole series kept in memory, in the store's 16-bit integers: 131 years weigh
# 96 kB, a place read on both grids and both periods 20 series, so about 25 MB
# at most, a dozen places.
KEPT = 256


@dataclass(frozen=True)
class Period:
    source: str
    start: date
    end: date

    def holds(self, start: date, end: date) -> bool:
        return self.start <= start and end <= self.end


PERIODS = (
    Period("era5", date(1970, 1, 1), date(2025, 12, 31)),
    Period("cordex", date(2027, 1, 1), date(2100, 12, 31)),
)


@dataclass(frozen=True)
class Simulation:
    """The CORDEX run the store serves, as src.correction.models.Model.simulation
    describes it."""

    driving: str
    driving_id: str
    member: str
    regional: str
    regional_id: str
    institute: str
    domain: str
    scenario: str
    provider: str
    calibration_start: date
    calibration_end: date

    @classmethod
    def read(cls, attrs: dict) -> Simulation:
        return cls(**{
            k: date.fromisoformat(v) if k.startswith("calibration") else v
            for k, v in attrs.items()
        })

    @property
    def model(self) -> str:
        """"EC-EARTH (r12i1p1) / SMHI-RCA4, CORDEX EUR-11, scénario RCP 4.5"."""
        return (f"{self.driving} ({self.member}) / {self.regional_id}, "
                f"CORDEX {self.domain}, scénario {self.scenario}")

    @property
    def source(self) -> str:
        """"CORDEX EUR-11 corrigé"."""
        return f"CORDEX {self.domain} corrigé"


@dataclass(frozen=True)
class Reference:
    """The dataset of an array, as src.store.build.reference describes it."""

    name: str
    version: str
    fallback: str


@dataclass(frozen=True)
class Cell:
    """Where a place is read: its 0.25 deg cell, and its 0.1 deg one, if any.
    ``lift`` is how far the temperature cell stands above the place, in metres,
    when the temperatures are brought to the altitude of the place."""

    coarse: tuple[int, int]
    fine: tuple[int, int] | None
    lift: float | None = None


class Store:
    """The arrays, opened once. Missing or unfinished arrays stop the start-up."""

    def __init__(self, path: Path = STORE) -> None:
        root = zarr.open_group(path, mode="r")
        self.latitude = root["latitude"][:]
        self.longitude = root["longitude"][:]
        self.domain = root["domain"][:].astype(bool)
        self.arrays: dict[str, dict[str, zarr.Array]] = {}
        self.packing: dict[tuple[str, str], tuple[float, int]] = {}  # scale, fill value
        self._kept: OrderedDict[tuple, np.ndarray] = OrderedDict()
        self.order: dict[str, np.ndarray] = {}
        self._lock = threading.Lock()
        self.first: dict[str, date] = {}
        for period in PERIODS:
            self._open(root, path, period.source, FIELDS, period)
        self.fine = "domain010" in root
        if self.fine:
            self.latitude010 = root["latitude010"][:]
            self.longitude010 = root["longitude010"][:]
            self.domain010 = root["domain010"][:].astype(bool)
            for period in PERIODS:
                self._open(root, path, FINE[period.source], TEMPERATURES, period)
        self.built = max(a.attrs["built"] for g in self.arrays.values() for a in g.values())
        self.simulation = self._simulation(path)
        self.references = self._references(path)
        self.masks = {fine: root[key][:].astype(bool) for fine, key in ((False, "eobs"), (True, "eobs010"))
                      if key in root}
        self.capacities = root["soil_capacity"][:] if "soil_capacity" in root else None
        self.elevations = {fine: root[key][:] for fine, key in ((False, "elevation"), (True, "elevation010"))
                           if key in root}
        for (source, name), ref in self.references.items():
            if ref.fallback and (source in FINE.values()) not in self.masks:
                raise RuntimeError(f"{path}: {source}/{name} vient de {ref.name}, sans masque des mailles")

    def _open(self, root, path, source, names, period: Period) -> None:
        group = root[source]
        arrays = {}
        # An optional array is taken once finished: one being built is left out.
        extras = [n for n in EXTRAS if names is FIELDS and n in group and "built" in group[n].attrs]
        for name in (*names, *extras):
            if name not in group:
                raise RuntimeError(f"{path}: {source}/{name} absent")
            arr = group[name]
            if "built" not in arr.attrs:
                raise RuntimeError(f"{path}: {source}/{name} incomplet")
            arrays[name] = arr
            self.packing[source, name] = (arr.attrs["scale_factor"], arr.attrs["_FillValue"])
        self.arrays[source] = arrays
        time = group["time"]
        if time.attrs["units"] != "days since 1970-01-01 00:00:00":
            raise RuntimeError(f"{path}: {source}/time, unite {time.attrs['units']}")
        self.first[source] = EPOCH + timedelta(days=int(time[0]))
        if source in ("cordex", FINE["cordex"]):
            order = calendar_days(self.first[source], time.shape[0])
            if order is not None:
                self.order[source] = order
        last = EPOCH + timedelta(days=int(time[-1]))
        if self.first[source] > period.start or last < period.end:
            raise RuntimeError(f"{path}: {source} couvre {self.first[source]}..{last}, "
                               f"la periode servie est {period.start}..{period.end}")

    def _simulation(self, path) -> Simulation:
        """The run every CORDEX array describes: one, the same for all."""
        found = {}
        for source in ("cordex", FINE["cordex"]):
            for name, arr in self.arrays.get(source, {}).items():
                if "simulation" not in arr.attrs:
                    raise RuntimeError(f"{path}: {source}/{name} ne dit pas quelle simulation il contient")
                found[f"{source}/{name}"] = dict(arr.attrs["simulation"])
        first = next(iter(found.values()))
        differ = [k for k, v in found.items() if v != first]
        if differ:
            raise RuntimeError(f"{path}: simulations differentes ({', '.join(differ)} contre "
                               f"{next(iter(found))})")
        return Simulation.read(first)

    def _references(self, path) -> dict[tuple[str, str], Reference]:
        """The dataset of each array; the temperatures of a group must share one."""
        out = {}
        for source, arrays in self.arrays.items():
            for name, arr in arrays.items():
                if "reference" not in arr.attrs:
                    raise RuntimeError(f"{path}: {source}/{name} ne dit pas de quelles donnees il vient")
                out[source, name] = Reference(**arr.attrs["reference"])
            if len({out[source, n] for n in TEMPERATURES if n in arrays}) > 1:
                raise RuntimeError(f"{path}: {source}, temperatures de sources differentes")
        return out

    def capacity(self, cell: Cell) -> float:
        """The available water of the soil at the cell, in mm: the store's,
        or thresholds.SOIL_CAPACITY_MM where it has none."""
        if self.capacities is None:
            return thresholds.SOIL_CAPACITY_MM
        value = float(self.capacities[cell.coarse])
        return thresholds.SOIL_CAPACITY_MM if np.isnan(value) else value

    def has(self, name: str) -> bool:
        """Whether every served period holds that variable (EXTRAS are optional)."""
        return all(name in self.arrays[p.source] for p in PERIODS)

    def datasets(self, source: str, cell: Cell) -> str:
        """The datasets a day of ``source`` is read from at ``cell``:
        "E-OBS (températures), ERA5", or "ERA5" when one serves everything."""
        fine = cell.fine is not None
        ref = self.references[FINE[source] if fine else source, "tasmax"]
        temperatures = ref.name
        if ref.fallback and not self.masks[fine][cell.fine if fine else cell.coarse]:
            temperatures = ref.fallback
        rest = self.references[source, "pr"].name
        return rest if temperatures == rest else f"{temperatures} (températures), {rest}"

    def cell(self, latitude: float, longitude: float, elevation: float | None = None) -> Cell | None:
        """Where to read a place, or None outside the domain. With the altitude
        of the place, the temperatures are brought to it (Cell.lift) where the
        cell is a 0.1 deg one of known altitude served from E-OBS."""
        step = abs(self.latitude[1] - self.latitude[0])
        i = int(np.abs(self.latitude - latitude).argmin())
        j = int(np.abs(self.longitude - longitude).argmin())
        if abs(self.latitude[i] - latitude) > step / 2 or abs(self.longitude[j] - longitude) > step / 2:
            return None
        if not self.domain[i, j]:
            return None
        cell = Cell((i, j), self._fine_cell(latitude, longitude) if self.fine else None)
        if elevation is None or not self.corrects(cell):
            return cell
        return Cell(cell.coarse, cell.fine, altitude.lift(self.elevation(cell), elevation))

    def corrects(self, cell: Cell) -> bool:
        """Whether the temperatures of the cell can be brought to an altitude:
        a 0.1 deg cell, of known altitude, served from E-OBS (the lapse rates
        were fitted there, not on the fallback)."""
        if cell.fine is None or self.elevation(cell) is None:
            return False
        ref = self.references[FINE["era5"], "tasmax"]
        return ref.name == "E-OBS" and True in self.masks and bool(self.masks[True][cell.fine])

    def _fine_cell(self, latitude: float, longitude: float) -> tuple[int, int] | None:
        """The nearest 0.1 deg cell with data, within FINE_RADIUS, or None."""
        i = int(np.abs(self.latitude010 - latitude).argmin())
        j = int(np.abs(self.longitude010 - longitude).argmin())
        best, dist = None, None
        for a in range(max(i - 1, 0), min(i + 2, self.latitude010.size)):
            for b in range(max(j - 1, 0), min(j + 2, self.longitude010.size)):
                dlat = abs(self.latitude010[a] - latitude)
                dlon = abs(self.longitude010[b] - longitude)
                if not self.domain010[a, b] or max(dlat, dlon) > FINE_RADIUS + 1e-6:
                    continue
                d = dlat**2 + (dlon * np.cos(np.deg2rad(latitude))) ** 2
                if dist is None or d < dist:
                    best, dist = (a, b), d
        return best

    def position(self, cell: Cell) -> tuple[float, float]:
        """Centre of the cell the temperatures are read at."""
        if cell.fine:
            return float(self.latitude010[cell.fine[0]]), float(self.longitude010[cell.fine[1]])
        return float(self.latitude[cell.coarse[0]]), float(self.longitude[cell.coarse[1]])

    def elevation(self, cell: Cell) -> float | None:
        """Altitude of the cell the temperatures are read at, in metres, or None
        where the store has none."""
        fine = cell.fine is not None
        if fine not in self.elevations:
            return None
        value = float(self.elevations[fine][cell.fine if fine else cell.coarse])
        return None if np.isnan(value) else value

    def values(self, source: str, cell: Cell, start: date, end: date,
               names: tuple[str, ...] = tuple(FIELDS)) -> dict[str, np.ndarray]:
        """Each variable over start..end, in its stored unit, as floats, NaN for
        a gap. The temperatures from the 0.1 deg cell if there is one."""
        out = self._read(source, cell.coarse, start, end, names)
        fine = [n for n in TEMPERATURES if n in names]
        if cell.fine and fine:
            out |= self._read(FINE[source], cell.fine, start, end, fine)
        if cell.lift:
            n = (end - start).days + 1
            for name in fine:
                out[name] = np.round(out[name] + altitude.shift(name, start, n, cell.lift), 2)
        return out

    def series(self, source: str, cell: Cell, start: date, end: date,
               names: tuple[str, ...] = tuple(FIELDS)) -> dict[str, list]:
        """The same as lists, None for a gap: what a daily record is made of."""
        return {name: [None if np.isnan(v) else float(v) for v in values]
                for name, values in self.values(source, cell, start, end, names).items()}

    def _read(self, source, at, start, end, names) -> dict[str, np.ndarray]:
        k0 = (start - self.first[source]).days
        k1 = (end - self.first[source]).days + 1
        out = {}
        for name in names:
            scale, fill = self.packing[source, name]
            raw = self._whole(source, name, at)[k0:k1]
            values = np.round(raw * scale, 2)
            values[raw == fill] = np.nan
            out[name] = values
        return out

    def _whole(self, source: str, name: str, at: tuple[int, int]) -> np.ndarray:
        """Every day of one variable at one cell, in the stored integers: read
        once (one chunk), then kept for the calls that follow."""
        key = (source, name, at)
        with self._lock:
            found = self._kept.get(key)
            if found is not None:
                self._kept.move_to_end(key)
                return found
        # Read outside the lock: two visitors must not wait on each other's disk.
        found = self.arrays[source][name][:, at[0], at[1]]
        if source in self.order:
            found = found[self.order[source]]
        with self._lock:
            self._kept[key] = found
            while len(self._kept) > KEPT:
                self._kept.popitem(last=False)
        return found
