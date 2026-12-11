"""The HTTP layer: the endpoints of the API and four pages, no state.

    uvicorn src.app.api.app:app --port 8765

``/api/config`` serves the constants the form shares with the API: served
periods, maximum range, temperature scale. ``/api/days``
reads one series from the store and returns the classified days;
``/api/normals`` serves the seasonal normals of the same dates (1971-2000,
1981-2010 or 1991-2020). ``/api/climate`` serves the climate diagram
of the place around the year searched. ``/api/years`` serves the same dates in every
year from 1970 to 2100; ``/api/kinds`` sorts the seasons of each epoch of the
home form into cool, normal and warm. ``/api/map/cells`` and ``/api/map/{name}`` serve the
maps of the page /cartes (src.app.maps), when the map store is there;
``/api/place`` names the town nearest a point clicked on a map (places.py).

The store is opened at start-up, not on the first visit: a missing or
unfinished array stops the boot rather than failing on a visitor. Geocoding
is the site's own too (``/api/geocode``, GeoNames; Open-Meteo until 27/11/2026).
"""

from __future__ import annotations

import hashlib
import html
import logging
import math
import re
from contextlib import asynccontextmanager
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Annotated
from urllib.parse import urlencode

from fastapi import Depends, FastAPI, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ValidationError
from starlette.responses import Response

from src.app import maps
from src.app.api import climate, errors, geocode, kinds, normals, pipeline, places, share, summary, validation, years
from src.app.api.contract import Climate, Kinds, Normals, Place, Series, Summary, Years
from src.app.domain import thresholds
from src.app.maps import MapStore
from src.app.store import PERIODS, STORE, Simulation, Store

WEB = Path(__file__).resolve().parents[3] / "web"


@lru_cache(maxsize=1)
def get_store() -> Store:
    return Store()


# A test substitutes its own store through app.dependency_overrides[get_store].
StoreDep = Annotated[Store, Depends(get_store)]


log = logging.getLogger("src.app")


def _log_to_stderr() -> None:
    """The server's own lines, dated, beside uvicorn's: once, and only if nobody
    has set the logging up (a host that does keeps its own format)."""
    if not log.handlers and not logging.getLogger().handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s : %(message)s"))
        log.addHandler(handler)
        log.setLevel(logging.INFO)


@asynccontextmanager
async def lifespan(app: FastAPI):
    _log_to_stderr()
    store, map_store, found = get_store(), get_map_store(), get_places()
    log.info("stockage %s, construit le %s, %s", STORE, store.built[:10], store.simulation.model)
    log.info("cartes : %s ; lieux : %s",
             ", ".join(map_store.variables) + (", isobares" if map_store.isobars else "")
             if map_store else "non servies",
             len(found.names) if found else "non servis")
    yield


app = FastAPI(
    title="Météo 2100",
    summary="Météo journalière : réanalyse ERA5 et observations E-OBS (1970-2025), simulation CORDEX corrigée "
    "(2026-2100). Ce n'est pas une prévision.",
    lifespan=lifespan,
)

# The maps travel as megabytes of integers that compress threefold; the JSON
# answers gain too. Under a kilobyte, compressing costs more than it saves.
app.add_middleware(GZipMiddleware, minimum_size=1000)

# An answer of the API only changes when a store is rebuilt or the server's code
# is: it may be kept an hour without asking (a browser, a cache in front of the
# server), then asked again with its mark, and a mark that still holds is
# answered 304 before anything is read. The maps, the heaviest, keep their day.
API_CACHE = "public, max-age=3600"


@lru_cache(maxsize=1)
def _code_mark() -> str:
    """The server's own files, hashed: new code is a new answer, same store or not."""
    digest = hashlib.sha1()
    for path in sorted(Path(__file__).resolve().parents[1].rglob("*.py")):
        digest.update(path.read_bytes())
    return digest.hexdigest()


def _dependency(dependency):
    """What the endpoints are given for ``dependency``: a test's substitute, or it."""
    return app.dependency_overrides.get(dependency, dependency)()


def api_mark() -> str:
    """The ETag of every answer of the API: the stores as built, the list of
    places, the code. Weak: the same answer travels compressed or not."""
    store, map_store, found = (_dependency(d) for d in (get_store, get_map_store, get_places))
    parts = (store.built, map_store.built if map_store else "", found.stamp if found else "",
             _code_mark())
    return 'W/"' + hashlib.sha1("|".join(parts).encode()).hexdigest()[:20] + '"'


@app.middleware("http")
async def cache_api(request: Request, call_next):
    path = request.url.path
    if request.method != "GET" or not path.startswith("/api/") or path == "/api/health":
        return await call_next(request)
    mark = api_mark()
    if mark in request.headers.get("if-none-match", ""):
        return Response(status_code=304, headers={"ETag": mark, "Cache-Control": API_CACHE})
    response = await call_next(request)
    if response.status_code == 200:
        response.headers["ETag"] = mark
        response.headers.setdefault("Cache-Control", API_CACHE)
    return response


class Coverage(BaseModel):
    start: str
    end: str
    origin: str


class Reference(BaseModel):
    first: int
    label: str


class EpochInfo(BaseModel):
    id: str
    first: int
    last: int


class SimulationInfo(BaseModel):
    """The CORDEX run served from 21/12/2025, as the store describes it."""

    model: str
    source: str
    driving: str
    regional: str
    institute: str
    domain: str
    scenario: str
    calibration_start: str
    calibration_end: str


class Config(BaseModel):
    coverage_start: str
    coverage_end: str
    periods: list[Coverage]
    max_days: int
    normals: list[Reference]
    normals_default: int
    temperature_band_edges: list[float]
    # The ladder of the minima, ten degrees lower (thresholds.py).
    temperature_min_band_edges: list[float]
    temperature_band_step: float
    epochs: list[EpochInfo]
    epochs_default: str
    simulation: SimulationInfo
    # The frame of the map page (maps.BOX), or None without a map store: the
    # results page links to the map only where it shows the place.
    map_box: dict[str, float] | None


@lru_cache(maxsize=1)
def get_map_store() -> MapStore | None:
    found = maps.open_store()
    if found is not None and found.simulation != get_store().simulation:
        raise RuntimeError(f"{maps.STORE}: simulation {found.simulation.model}, "
                           f"le site sert {get_store().simulation.model}")
    return found


MapStoreDep = Annotated[MapStore | None, Depends(get_map_store)]


@lru_cache(maxsize=1)
def get_places() -> places.Places | None:
    return places.open_places()


PlacesDep = Annotated[places.Places | None, Depends(get_places)]


@lru_cache(maxsize=1)
def get_geocoder() -> geocode.Geocoder | None:
    return geocode.open_geocoder()


GeocoderDep = Annotated[geocode.Geocoder | None, Depends(get_geocoder)]


@app.get("/api/config", response_model=Config)
def config(store: StoreDep, map_store: MapStoreDep) -> Config:
    sim = store.simulation
    return Config(
        coverage_start=PERIODS[0].start.isoformat(),
        coverage_end=PERIODS[-1].end.isoformat(),
        periods=[
            Coverage(
                start=p.start.isoformat(),
                end=p.end.isoformat(),
                origin="simulated" if p.source == "cordex" else "observed",
            )
            for p in PERIODS
        ],
        max_days=validation.MAX_DAYS,
        normals=[Reference(first=f, label=normals.label(f)) for f in normals.REFERENCES],
        normals_default=normals.DEFAULT,
        temperature_band_edges=list(thresholds.TEMPERATURE_BAND_EDGES),
        temperature_min_band_edges=list(thresholds.TEMPERATURE_MIN_BAND_EDGES),
        temperature_band_step=thresholds.TEMPERATURE_BAND_STEP_C,
        epochs=[EpochInfo(id=e.id, first=e.first, last=e.last) for e in kinds.EPOCHS],
        epochs_default=kinds.DEFAULT,
        map_box=dict(maps.BOX) if map_store is not None else None,
        simulation=SimulationInfo(
            model=sim.model,
            source=sim.source,
            driving=sim.driving,
            regional=sim.regional,
            institute=sim.institute,
            domain=sim.domain,
            scenario=sim.scenario,
            calibration_start=sim.calibration_start.isoformat(),
            calibration_end=sim.calibration_end.isoformat(),
        ),
    )


class Health(BaseModel):
    status: str
    built: str
    maps: bool
    places: bool


@app.get("/api/health", response_model=Health)
def health(response: Response, store: StoreDep, map_store: MapStoreDep, found: PlacesDep) -> Health:
    """What a host asks to know the server is up: answered from memory, the
    stores being open since the start. Never kept by a cache."""
    response.headers["Cache-Control"] = "no-store"
    return Health(status="ok", built=store.built, maps=map_store is not None, places=found is not None)


class Covered(BaseModel):
    covered: list[bool]


@app.get("/api/geocode")
def geocode_name(
    store: StoreDep,
    found: GeocoderDep,
    name: Annotated[str, Query(min_length=1, max_length=100)],
    count: Annotated[int, Query(ge=1, le=geocode.MAX_COUNT)] = 10,
) -> dict:
    """The places a name may mean, each saying whether the site covers it
    (what /api/covered says), in one call: the home form offers those."""
    if found is None:
        raise errors.GeocoderUnavailable()
    results = found.search(name, count)
    for place in results:
        place["covered"] = store.cell(place["latitude"], place["longitude"]) is not None
    return {"results": results}


@app.get("/api/covered", response_model=Covered)
def covered(
    store: StoreDep,
    latitude: Annotated[list[float], Query(max_length=20)],
    longitude: Annotated[list[float], Query(max_length=20)],
) -> Covered:
    """Whether each point is inside the domain served: what the home form asks
    of the places a name gave, so as to offer only those a search would accept."""
    if len(latitude) != len(longitude):
        raise RequestValidationError([{"type": "value_error", "loc": ["query", "longitude"],
                                       "msg": "as many longitudes as latitudes", "input": None}])
    return Covered(covered=[
        math.isfinite(lat) and math.isfinite(lon) and store.cell(lat, lon) is not None
        for lat, lon in zip(latitude, longitude)
    ])


@app.get("/api/days", response_model=Series)
def days(
    store: StoreDep,
    latitude: Annotated[float, Query()],
    longitude: Annotated[float, Query()],
    start: Annotated[date, Query()],
    end: Annotated[date, Query()],
    elevation: Annotated[float | None, Query()] = None,
) -> Series:
    try:
        search = validation.Search(latitude=latitude, longitude=longitude, start=start, end=end,
                                   elevation=elevation)
    except ValidationError as error:
        raise RequestValidationError(error.errors()) from error
    cell = store.cell(search.latitude, search.longitude, search.elevation)
    if cell is None:
        raise errors.OutsideDomain(search.latitude, search.longitude)
    return pipeline.run(store, search.period, cell, search.start, search.end)


def located(store: Store, latitude: float, longitude: float, start: date, end: date,
            reference: int, elevation: float | None = None):
    """The checks the normals and the climate diagram share with a search, plus
    the reference period. Returns the search and the cell."""
    if reference not in normals.REFERENCES:
        labels = [normals.label(f) for f in normals.REFERENCES]
        raise errors.UnknownReference(reference, ", ".join(labels[:-1]) + " et " + labels[-1])
    try:
        search = validation.Search(latitude=latitude, longitude=longitude, start=start, end=end,
                                   elevation=elevation)
    except ValidationError as error:
        raise RequestValidationError(error.errors()) from error
    cell = store.cell(search.latitude, search.longitude, search.elevation)
    if cell is None:
        raise errors.OutsideDomain(search.latitude, search.longitude)
    return search, cell


@app.get("/api/normals", response_model=Normals)
def seasonal_normals(
    store: StoreDep,
    latitude: Annotated[float, Query()],
    longitude: Annotated[float, Query()],
    start: Annotated[date, Query()],
    end: Annotated[date, Query()],
    elevation: Annotated[float | None, Query()] = None,
    reference: Annotated[int, Query()] = normals.DEFAULT,
) -> Normals:
    """The normals of the dates of a search, under the same rules, over the
    30 years starting in ``reference`` (normals.REFERENCES)."""
    search, cell = located(store, latitude, longitude, start, end, reference, elevation)
    return normals.run(store, cell, search.start, search.end, reference)


@app.get("/api/climate", response_model=Climate)
def climate_diagram(
    store: StoreDep,
    latitude: Annotated[float, Query()],
    longitude: Annotated[float, Query()],
    start: Annotated[date, Query()],
    end: Annotated[date, Query()],
    elevation: Annotated[float | None, Query()] = None,
    reference: Annotated[int, Query()] = normals.DEFAULT,
) -> Climate:
    """The climate diagram of the place over the 15 years around the year of the
    search (climate.window), beside the reference period."""
    search, cell = located(store, latitude, longitude, start, end, reference, elevation)
    middle = search.start + (search.end - search.start) / 2
    return climate.run(store, cell, middle.year, reference)


@app.get("/api/years", response_model=Years)
def every_year(
    store: StoreDep,
    latitude: Annotated[float, Query()],
    longitude: Annotated[float, Query()],
    start: Annotated[date, Query()],
    end: Annotated[date, Query()],
    elevation: Annotated[float | None, Query()] = None,
    reference: Annotated[int, Query()] = normals.DEFAULT,
) -> Years:
    """The dates of the search in every year from 1970 to 2100, beside the
    reference period (years.run)."""
    search, cell = located(store, latitude, longitude, start, end, reference, elevation)
    return years.run(store, cell, search.start, search.end, reference)


@app.get("/api/summary", response_model=Summary)
def search_summary(
    store: StoreDep,
    latitude: Annotated[float, Query()],
    longitude: Annotated[float, Query()],
    start: Annotated[date, Query()],
    end: Annotated[date, Query()],
    elevation: Annotated[float | None, Query()] = None,
    reference: Annotated[int, Query()] = normals.DEFAULT,
) -> Summary:
    """A few figures of the dates of the search beside their normal (summary.run)."""
    search, cell = located(store, latitude, longitude, start, end, reference, elevation)
    return summary.run(store, cell, search.start, search.end, reference)


@app.get("/api/kinds", response_model=Kinds)
def season_kinds(
    store: StoreDep,
    latitude: Annotated[float, Query()],
    longitude: Annotated[float, Query()],
    start: Annotated[date, Query()],
    end: Annotated[date, Query()],
    elevation: Annotated[float | None, Query()] = None,
) -> Kinds:
    """The years of each epoch of the home form, sorted into cool, normal and
    warm seasons over the dates of the search (kinds.run)."""
    search, cell = located(store, latitude, longitude, start, end, normals.DEFAULT, elevation)
    return kinds.run(store, cell, search.start, search.end)


@app.get("/api/card.png")
def card(
    store: StoreDep,
    latitude: Annotated[float, Query()],
    longitude: Annotated[float, Query()],
    start: Annotated[date, Query()],
    end: Annotated[date, Query()],
    elevation: Annotated[float | None, Query()] = None,
) -> Response:
    """The picture a shared search is previewed with: one tile per day, in the
    colour of its maximum (share.card). Refused as the search itself would be."""
    search, _ = located(store, latitude, longitude, start, end, normals.DEFAULT, elevation)
    image = share.card(store, search.latitude, search.longitude, search.start, search.end, search.elevation)
    return Response(content=image, media_type="image/png",
                    headers={"Cache-Control": "public, max-age=86400"})


# --- the maps ----------------------------------------------------------------


@app.get("/api/place", response_model=Place)
def nearest_place(
    found: PlacesDep,
    latitude: Annotated[float, Query(ge=-90, le=90)],
    longitude: Annotated[float, Query(ge=-180, le=180)],
) -> Place:
    """The town nearest a point, for the map page: a cell clicked is given its name."""
    if found is None:
        raise errors.PlacesUnavailable()
    near = found.nearest(latitude, longitude)
    if near is None:
        return Place(name=None, country=None, distance_km=None)
    return Place(name=near["name"], country=near["country"], distance_km=near["distance_km"])


class Contrast(BaseModel):
    name: str | None
    latitude: float | None
    longitude: float | None


@app.get("/api/contrast", response_model=Contrast)
def contrast(
    store: StoreDep,
    found: PlacesDep,
    latitude: Annotated[float, Query(ge=-90, le=90)],
    longitude: Annotated[float, Query(ge=-180, le=180)],
) -> Contrast:
    """The large city of another climate, for "À voir aussi" on the results
    page (places.Places.contrast): nulls when there is none."""
    if found is None:
        raise errors.PlacesUnavailable()
    city = found.contrast(latitude, longitude, lambda lat, lon: store.cell(lat, lon) is not None)
    if city is None:
        return Contrast(name=None, latitude=None, longitude=None)
    return Contrast(**city)


# The towns written on the map: 150 000 people or more, about 570 in the frame
# (some 15 kB). The page writes the largest at the scale of Europe and more as
# it zooms in.
CITY_MINIMUM = 150_000


@app.get("/api/cities")
def cities(found: PlacesDep) -> dict:
    """The towns to write on the map, the largest first, as columns."""
    if found is None:
        raise errors.PlacesUnavailable()
    return found.largest(CITY_MINIMUM)


@app.get("/api/map/cells")
def map_cells(store: MapStoreDep) -> dict:
    """The land cells every map is drawn on, sent once."""
    if store is None:
        raise errors.MapsUnavailable()
    return store.cells()


@app.get("/api/map/isobars")
def map_isobars(
    store: MapStoreDep,
    start: Annotated[date, Query()],
    end: Annotated[date, Query()],
) -> Response:
    """Sea-level pressure over the map's box at 0.5 deg, days x rows x columns,
    little-endian 16-bit integers in tenths of a hPa (-32768: no value), for the
    isobars the browser draws. The grid travels in headers."""
    if store is None:
        raise errors.MapsUnavailable()
    if not store.isobars:
        raise errors.UnknownMapVariable("isobars")
    try:
        dates = validation.Range(start=start, end=end)
    except ValidationError as error:
        raise RequestValidationError(error.errors()) from error
    source = dates.period.source
    values, grid = store.pressure(source, dates.start, dates.end)
    return Response(
        content=values.tobytes(),
        media_type="application/octet-stream",
        headers={
            "X-Days": str(values.shape[0]),
            "X-Rows": str(values.shape[1]),
            "X-Cols": str(values.shape[2]),
            "X-North": str(grid["north"]),
            "X-West": str(grid["west"]),
            "X-Step": str(grid["step"]),
            "X-Start": dates.start.isoformat(),
            "X-Origin": "simulated" if source == "cordex" else "observed",
            "Cache-Control": "public, max-age=86400",
        },
    )


@app.get("/api/map/{name}")
def map_days(
    store: MapStoreDep,
    name: str,
    start: Annotated[date, Query()],
    end: Annotated[date, Query()],
) -> Response:
    """Days x cells of one variable, as little-endian 16-bit integers in tenths of
    its unit (deg C, mm, %; -32768 where there is no value), the cells in the
    order of /api/map/cells. What the browser needs to read them travels in headers."""
    if store is None:
        raise errors.MapsUnavailable()
    if name not in store.variables:
        raise errors.UnknownMapVariable(name)
    try:
        dates = validation.Range(start=start, end=end)
    except ValidationError as error:
        raise RequestValidationError(error.errors()) from error
    source = dates.period.source
    values = store.read(source, name, dates.start, dates.end)
    return Response(
        content=values.tobytes(),
        media_type="application/octet-stream",
        headers={
            "X-Days": str(values.shape[0]),
            "X-Cells": str(values.shape[1]),
            "X-Start": dates.start.isoformat(),
            "X-Origin": "simulated" if source == "cordex" else "observed",
            "Cache-Control": "public, max-age=86400",
        },
    )


# --- the pages and their files -----------------------------------------------

# Ask before reusing: the copy is kept, and a file that has not moved comes back
# as a 304. Without it the browser may reuse an edited module without asking.
REVALIDATE = {"cache-control": "no-cache"}


class RevalidatedStatic(StaticFiles):
    def file_response(self, *args: object, **kwargs: object) -> Response:
        response = super().file_response(*args, **kwargs)
        response.headers.update(REVALIDATE)
        return response


# What the scenario means for emissions, in the GIEC's words: RCP4.5 one of
# the two intermediate scenarios of AR5 (SYR, SPM 2.1), SSP3-7.0 the high one of
# AR6 (WGI, SPM, B.1.2). A scenario missing here gets no qualifier.
SCENARIO_LEVELS = {
    "RCP 4.5": ", une trajectoire intermédiaire",
    "SSP3-7.0": ", une trajectoire d'émissions élevées",
}


def fill_simulation(page: str, sim: Simulation) -> str:
    """The page with {{driving}}, {{scenario}}... replaced by the simulation the
    store serves, escaped, spaces made non-breaking. An unknown name is an error."""
    values = {
        "driving": sim.driving,
        "driving_id": sim.driving_id,
        "member": sim.member,
        "regional": sim.regional,
        "regional_id": sim.regional_id,
        "institute": sim.institute,
        "domain": sim.domain,
        "scenario": sim.scenario,
        "provider": sim.provider,
        "calibration": f"{sim.calibration_start.year}-{sim.calibration_end.year}",
        "scenario_level": SCENARIO_LEVELS.get(sim.scenario, ""),
    }
    return re.sub(r"\{\{(\w+)\}\}",
                  lambda m: html.escape(values[m.group(1)]).replace(" ", "&nbsp;"), page)


SHARE_IMAGE = "static/share.png"  # the picture of every page but a search


def with_head(page: str, request: Request, title: str, description: str,
              image: str = SHARE_IMAGE) -> str:
    """The page with its <title> replaced by what a preview of its link reads
    (share.py): the title, a description and the Open Graph tags. Addresses are
    absolute, as the robots ask; everything written is escaped."""
    e = html.escape
    shown = title.removesuffix(f" · {share.SITE}")
    tags = "\n    ".join([
        f"<title>{e(title)}</title>",
        f'<meta name="description" content="{e(description)}" />',
        '<meta property="og:type" content="website" />',
        f'<meta property="og:site_name" content="{e(share.SITE)}" />',
        '<meta property="og:locale" content="fr_FR" />',
        f'<meta property="og:title" content="{e(shown)}" />',
        f'<meta property="og:description" content="{e(description)}" />',
        f'<meta property="og:url" content="{e(str(request.url))}" />',
        f'<meta property="og:image" content="{e(str(request.base_url) + image)}" />',
        f'<meta property="og:image:width" content="{share.WIDTH}" />',
        f'<meta property="og:image:height" content="{share.HEIGHT}" />',
        '<meta name="twitter:card" content="summary_large_image" />',
    ])
    return re.sub(r"<title>.*?</title>", lambda _: tags, page, count=1, flags=re.S)


def mount_web(target: FastAPI, directory: Path = WEB) -> bool:
    """Serve the pages, when web/ sits next to the package. Says whether it did."""
    if not directory.is_dir():
        return False

    target.mount("/static", RevalidatedStatic(directory=directory / "static"), name="static")

    def read(name: str) -> str:
        return (directory / "pages" / name).read_text(encoding="utf-8")

    @target.get("/", include_in_schema=False)
    def home(request: Request) -> HTMLResponse:
        page = with_head(read("home.html"), request, share.SITE, share.PROMISE)
        return HTMLResponse(page, headers=REVALIDATE)

    @target.get("/resultats", include_in_schema=False)
    def results(
        request: Request,
        store: StoreDep,
        lieu: str | None = None,
        lat: str | None = None,
        lon: str | None = None,
        debut: str | None = None,
        fin: str | None = None,
        alt: str | None = None,
    ) -> HTMLResponse:
        """The page, its head filled for the search of the address. Whatever
        the address holds, the page is served: refusing is the API's work."""
        title, description = share.words(store, lieu, lat, lon, debut, fin, alt)
        image = SHARE_IMAGE
        found = share.searched(store, lat, lon, debut, fin, alt)
        if found is not None:
            query = urlencode({"latitude": lat, "longitude": lon, "start": debut, "end": fin}
                              | ({} if found[0].elevation is None else {"elevation": alt}))
            image = f"api/card.png?{query}"
        return HTMLResponse(with_head(read("results.html"), request, title, description, image),
                            headers=REVALIDATE)

    @target.get("/cartes", include_in_schema=False)
    def maps_page(request: Request) -> HTMLResponse:
        page = with_head(read("maps.html"), request, f"Cartes météo · {share.SITE}",
                         "La météo jour par jour sur la carte d'Europe, de 1970 à 2100 : "
                         "températures, précipitations, nébulosité. " + share.NOT_A_FORECAST)
        return HTMLResponse(page, headers=REVALIDATE)

    @target.get("/climats", include_in_schema=False)
    def climates_page(request: Request) -> HTMLResponse:
        page = with_head(read("climates.html"), request, f"Climats de Köppen-Geiger · {share.SITE}",
                         "Les climats de l'Europe en 1991-2020 et en 2071-2100, selon la classification "
                         "de Köppen-Geiger. " + share.NOT_A_FORECAST)
        return HTMLResponse(page, headers=REVALIDATE)

    @target.get("/documentation", include_in_schema=False)
    def documentation(request: Request, store: StoreDep) -> HTMLResponse:
        page = fill_simulation(read("documentation.html"), store.simulation)
        page = with_head(page, request, f"Comment ça fonctionne · {share.SITE}",
                         "D'où viennent les données, comment la simulation est corrigée, "
                         "ce que les chiffres veulent dire et ce qu'ils ne disent pas.")
        return HTMLResponse(page, headers=REVALIDATE)

    @target.get("/mentions-legales", include_in_schema=False)
    def legal(request: Request) -> HTMLResponse:
        page = with_head(read("legal.html"), request, f"Mentions légales · {share.SITE}",
                         "Éditeur, hébergeur et données personnelles du site.")
        return HTMLResponse(page, headers=REVALIDATE)

    return True


mount_web(app)


# --- how a refusal reaches the visitor ---------------------------------------


@app.exception_handler(errors.ApiError)
def _api_error(request: Request, error: errors.ApiError) -> JSONResponse:
    return JSONResponse(status_code=error.status_code, content={"message": error.message})


@app.exception_handler(RequestValidationError)
def _malformed(request: Request, error: RequestValidationError) -> JSONResponse:
    """A search the form should never have sent: a bad latitude, a missing field."""
    return JSONResponse(
        status_code=422,
        content={
            "message": "Recherche invalide : la localisation ou les dates sont mal formées.",
            "detail": jsonable_encoder(error.errors()),
        },
    )
