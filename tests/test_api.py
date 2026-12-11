"""The two endpoints, on the small store of conftest.py."""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from conftest import GAP, expected
from src.app.api.app import app, get_store
from src.app.store import Store

GRENOBLE = {"latitude": 45.18, "longitude": 5.72}


@pytest.fixture
def client(store_path) -> TestClient:
    store = Store(store_path)
    app.dependency_overrides[get_store] = lambda: store
    yield TestClient(app)
    app.dependency_overrides.clear()


def days(client: TestClient, start: str, end: str, where: dict = GRENOBLE):
    return client.get("/api/days", params={**where, "start": start, "end": end})


def test_config_serves_the_two_periods(client: TestClient) -> None:
    config = client.get("/api/config").json()
    assert config["coverage_start"] == "1970-01-01"
    assert config["coverage_end"] == "2100-12-31"
    assert config["periods"] == [
        {"start": "1970-01-01", "end": "2025-12-31", "origin": "observed"},
        {"start": "2025-12-21", "end": "2100-12-31", "origin": "simulated"},
    ]
    assert config["max_days"] == 92
    assert config["normals"] == [
        {"first": 1971, "label": "1971-2000"},
        {"first": 1981, "label": "1981-2010"},
        {"first": 1991, "label": "1991-2020"},
    ]
    assert config["normals_default"] == 1991


def test_a_past_range_is_era5_and_carries_no_warning(client: TestClient) -> None:
    response = days(client, "1985-01-01", "1985-01-31")
    assert response.status_code == 200
    series = response.json()
    assert series["has_simulated"] is False
    assert series["grid"] is None
    assert len(series["days"]) == 31
    assert {d["origin"] for d in series["days"]} == {"observed"}
    assert {d["source"] for d in series["days"]} == {"E-OBS (températures), ERA5"}


def test_a_future_range_is_cordex_and_says_so(client: TestClient) -> None:
    series = days(client, "2044-06-21", "2044-09-20").json()
    assert series["has_simulated"] is True
    assert {d["origin"] for d in series["days"]} == {"simulated"}
    assert series["grid"]["projection_start"] == "2025-12-21"
    assert series["grid"]["step"] == 0.25
    assert series["grid"]["temperature_step"] == 0.1
    assert series["grid"]["reference"] == "E-OBS (températures), ERA5"
    assert series["grid"]["generated"] == "2026-10-02"
    assert len(series["days"]) == 92


def test_each_day_is_read_at_its_own_date(client: TestClient) -> None:
    """The small store holds the day index: a shift of one day would show."""
    for source, start in (("era5", date(1999, 12, 30)), ("cordex", date(2080, 2, 28))):
        served = days(client, start.isoformat(), start.replace(day=start.day + 1).isoformat())
        first = served.json()["days"][0]
        assert first["date"] == start.isoformat()
        assert first["temperature_max"] == pytest.approx(round(expected(source, start, "tasmax", fine=True), 1))
        assert first["precipitation"] == pytest.approx(round(expected(source, start, "pr"), 1))


def test_the_wind_is_served_in_kmh(client: TestClient) -> None:
    day = date(2044, 7, 1)
    served = days(client, day.isoformat(), day.isoformat()).json()["days"][0]
    assert served["wind_speed_mean"] == pytest.approx(round(expected("cordex", day, "sfcWind") * 3.6, 1))


def test_the_relative_humidity_is_served_in_percent(client: TestClient) -> None:
    for source, day in (("era5", date(1999, 7, 1)), ("cordex", date(2044, 7, 1))):
        served = days(client, day.isoformat(), day.isoformat()).json()["days"][0]
        assert served["relative_humidity_mean"] == pytest.approx(round(expected(source, day, "hurs"), 1))


def test_a_gap_stays_a_gap(client: TestClient) -> None:
    served = days(client, GAP.isoformat(), GAP.isoformat()).json()["days"][0]
    assert served["precipitation"] is None
    assert served["sky"] is None
    assert served["temperature_max"] is not None


def test_the_temperatures_come_from_the_nearest_fine_cell(client: TestClient) -> None:
    series = days(client, "2044-07-01", "2044-07-02").json()
    assert (series["latitude"], series["longitude"]) == (45.2, 5.7)


def test_a_place_without_a_fine_cell_is_served_at_025(client: TestClient) -> None:
    day = date(2044, 7, 1)
    where = {"latitude": 45.0, "longitude": 6.0}
    series = days(client, day.isoformat(), day.isoformat(), where).json()
    assert (series["latitude"], series["longitude"]) == (45.0, 6.0)
    assert series["grid"]["temperature_step"] is None
    assert series["grid"]["reference"] == "ERA5"  # 45.0 N 6.0 E: E-OBS fallback
    served = series["days"][0]
    assert served["source"] == "CORDEX EUR-11 corrigé"
    assert served["temperature_max"] == pytest.approx(round(expected("cordex", day, "tasmax"), 1))


@pytest.mark.parametrize(
    ("start", "end"),
    [
        ("2025-12-15", "2026-01-10"),  # straddling the end of ERA5, starting before CORDEX
        ("1969-12-20", "1970-01-10"),  # before the first
        ("2100-12-20", "2101-01-10"),  # after the last
    ],
)
def test_a_range_outside_one_period_is_refused_whole(client: TestClient, start, end) -> None:
    response = days(client, start, end)
    assert response.status_code == 400
    message = response.json()["message"]
    assert message.startswith("Données indisponibles")
    assert "1970-2025 et 2026-2100" in message


def test_more_than_a_season_is_refused(client: TestClient) -> None:
    response = days(client, "2044-06-01", "2044-09-01")
    assert response.status_code == 400
    assert "92 jours" in response.json()["message"]


def test_a_backward_range_is_refused(client: TestClient) -> None:
    response = days(client, "2044-07-10", "2044-07-01")
    assert response.status_code == 400
    assert "précède" in response.json()["message"]


@pytest.mark.parametrize(
    "where",
    [
        {"latitude": 46.0, "longitude": 5.0},  # a cell outside the domain
        {"latitude": 10.0, "longitude": 5.0},  # off the grid
    ],
)
def test_a_place_outside_the_domain_is_refused(client: TestClient, where) -> None:
    response = days(client, "2044-07-01", "2044-07-14", where)
    assert response.status_code == 400
    assert response.json()["message"] == "Lieu hors de la zone couverte (Europe)."


def test_a_malformed_search_gets_one_sentence(client: TestClient) -> None:
    response = client.get("/api/days", params={"latitude": "x", "longitude": 5, "start": "2044-07-01"})
    assert response.status_code == 422
    assert response.json()["message"].startswith("Recherche invalide")


def brute_normal(target: date, name: str, fine: bool, first: int = 1991) -> float:
    """Every day of the 30 years from `first` within 7 calendar days of the target's month and day,
    across the new year, averaged: the definition, without the server's arithmetic."""
    key = (date(2000, target.month, target.day) - date(2000, 1, 1)).days
    values = []
    day = date(first, 1, 1)
    while day <= date(first + 29, 12, 31):
        other = (date(2000, day.month, day.day) - date(2000, 1, 1)).days
        if min(abs(other - key), 366 - abs(other - key)) <= 7:
            values.append(expected("era5", day, name, fine=fine))
        day += timedelta(days=1)
    return sum(values) / len(values)


@pytest.mark.parametrize(("start", "end"), [("2044-06-21", "2044-06-23"), ("1999-12-30", "2000-01-02"),
                                            ("2048-02-28", "2048-03-01")])
def test_the_normals_are_the_1991_2020_mean_over_15_days(client: TestClient, start, end) -> None:
    response = client.get("/api/normals", params={**GRENOBLE, "start": start, "end": end})
    assert response.status_code == 200
    answer = response.json()
    assert (answer["reference_start"], answer["reference_end"]) == ("1991-01-01", "2020-12-31")
    assert answer["window_days"] == 15
    first, last = date.fromisoformat(start), date.fromisoformat(end)
    assert [d["date"] for d in answer["days"]] == [
        (first + timedelta(days=k)).isoformat() for k in range((last - first).days + 1)]
    for served in answer["days"]:
        day = date.fromisoformat(served["date"])
        # Temperatures from the 0.1 deg cell, rain from the 0.25 deg one, always ERA5.
        assert served["temperature_max"] == pytest.approx(brute_normal(day, "tasmax", True), abs=0.051)
        assert served["temperature_min"] == pytest.approx(brute_normal(day, "tasmin", True), abs=0.051)
        assert served["precipitation"] == pytest.approx(brute_normal(day, "pr", False), abs=0.006)
        assert served["cloud_cover"] == pytest.approx(brute_normal(day, "clt", False), abs=0.006)


def test_the_normals_follow_the_rules_of_a_search(client: TestClient) -> None:
    outside = client.get("/api/normals", params={"latitude": 46.0, "longitude": 5.0,
                                                 "start": "2044-06-21", "end": "2044-06-23"})
    assert outside.status_code == days(client, "2044-06-21", "2044-06-23",
                                       {"latitude": 46.0, "longitude": 5.0}).status_code != 200
    unavailable = client.get("/api/normals", params={**GRENOBLE, "start": "2025-12-15", "end": "2026-01-10"})
    assert unavailable.status_code != 200


@pytest.mark.parametrize("first", [1971, 1981])
def test_the_normals_may_be_an_older_30_years(client: TestClient, first) -> None:
    answer = client.get("/api/normals", params={**GRENOBLE, "start": "2044-07-14", "end": "2044-07-15",
                                                "reference": first}).json()
    assert (answer["reference_start"], answer["reference_end"]) == (f"{first}-01-01", f"{first + 29}-12-31")
    served = answer["days"][0]
    assert served["temperature_max"] == pytest.approx(brute_normal(date(2044, 7, 14), "tasmax", True, first),
                                                      abs=0.006)
    assert served["precipitation"] == pytest.approx(brute_normal(date(2044, 7, 14), "pr", False, first),
                                                    abs=0.006)


def test_an_unknown_reference_period_is_refused(client: TestClient) -> None:
    response = client.get("/api/normals", params={**GRENOBLE, "start": "2044-07-14", "end": "2044-07-15",
                                                  "reference": 1961})
    assert response.status_code == 400
    assert response.json()["message"] == ("Période de référence inconnue. Les normales disponibles "
                                          "sont 1971-2000, 1981-2010 et 1991-2020.")


@pytest.mark.parametrize(("year", "first", "last", "origin"), [
    (1985, 1978, 1992, "observed"), (1972, 1970, 1984, "observed"), (2020, 2011, 2025, "observed"),
    (2025, 2011, 2025, "observed"), (2026, 2026, 2040, "simulated"), (2030, 2026, 2040, "simulated"), (2084, 2077, 2091, "simulated"), (2098, 2086, 2100, "simulated"),
])
def test_the_climate_window_is_15_years_inside_one_source(year, first, last, origin) -> None:
    from src.app.api import climate
    period, start, end = climate.window(year)
    assert (start, end) == (first, last)
    assert ("simulated" if period.source == "cordex" else "observed") == origin


def test_the_climate_diagram_is_twelve_monthly_means(client: TestClient) -> None:
    response = client.get("/api/climate", params={**GRENOBLE, "start": "2084-06-21", "end": "2084-09-20"})
    assert response.status_code == 200
    answer = response.json()
    assert answer["window"] == {"start_year": 2077, "end_year": 2091, "origin": "simulated",
                                "source": "CORDEX EUR-11 corrigé"}
    assert answer["reference"]["start_year"] == 1991 and answer["reference"]["origin"] == "observed"
    assert [m["month"] for m in answer["months"]] == list(range(1, 13))

    # July, by brute force on the small store: tas from the 0.1 deg cell, pr at 0.25 deg,
    # rain as mean daily rain x 31 days.
    july = [date(y, 7, d) for y in range(2077, 2092) for d in range(1, 32)]
    temperature = sum(expected("cordex", d, "tas", fine=True) for d in july) / len(july)
    rain = sum(expected("cordex", d, "pr") for d in july if d != GAP) / len([d for d in july if d != GAP]) * 31
    served = answer["months"][6]
    assert served["temperature_mean"] == pytest.approx(temperature, abs=0.051)
    assert served["precipitation"] == pytest.approx(rain, abs=0.051)
    assert served["dry"] is (rain <= 2 * temperature)

    # The Köppen-Geiger class of each set of twelve months, from the means served.
    from src.app.domain.koppen import of_place
    for months, key in ((answer["months"], "koppen"), (answer["reference_months"], "reference_koppen")):
        expected_class = of_place([m["temperature_mean"] for m in months], [m["precipitation"] for m in months])
        assert expected_class and answer[key] == expected_class


def test_the_climate_diagram_follows_the_reference(client: TestClient) -> None:
    answer = client.get("/api/climate", params={**GRENOBLE, "start": "1985-01-01", "end": "1985-01-31",
                                                "reference": 1971}).json()
    assert answer["window"]["start_year"] == 1978 and answer["window"]["source"] == "E-OBS (températures), ERA5"
    assert (answer["reference"]["start_year"], answer["reference"]["end_year"]) == (1971, 2000)
    refused = client.get("/api/climate", params={**GRENOBLE, "start": "2025-12-15", "end": "2026-01-10"})
    assert refused.status_code != 200


def test_the_year_classes_follow_the_thresholds() -> None:
    from src.app.api import years
    assert [years.temperature_class(s) for s in (-2, -1.5, -1, -0.49, 0, 0.5, 1.49, 1.5)] == [
        "much_colder", "much_colder", "colder", "near", "near", "warmer", "warmer", "much_warmer"]
    assert [years.rain_class(r) for r in (0.3, 0.5, 0.79, 0.8, 1.2, 1.21, 1.5, 1.6)] == [
        "much_drier", "drier", "drier", "near", "near", "wetter", "wetter", "much_wetter"]


def test_the_same_dates_move_to_every_year() -> None:
    from src.app.api import years
    assert years.shifted(date(2048, 2, 29), date(2048, 4, 30), 2047) == (date(2047, 2, 28), date(2047, 4, 30))
    assert years.shifted(date(2046, 12, 21), date(2047, 3, 20), 1991) == (date(1991, 12, 21), date(1992, 3, 20))


def test_every_year_from_1970_to_2100(client: TestClient) -> None:
    response = client.get("/api/years", params={**GRENOBLE, "start": "2044-07-01", "end": "2044-07-10"})
    assert response.status_code == 200
    answer = response.json()
    by_year = {y["year"]: y for y in answer["years"]}
    assert sorted(by_year) == list(range(1970, 2101))
    assert by_year[2025]["origin"] == "observed" and by_year[2026]["origin"] == "simulated"
    assert by_year[1985]["origin"] == "observed" and by_year[2085]["origin"] == "simulated"

    # By brute force on the small store: tas from the 0.1 deg cell, ERA5 then CORDEX.
    def mean(source, year):
        days = [date(year, 7, d) for d in range(1, 11)]
        return sum(expected(source, d, "tas", fine=True) for d in days) / len(days)

    reference = [mean("era5", y) for y in range(1991, 2021)]
    normal = sum(reference) / 30
    sigma = (sum((t - normal) ** 2 for t in reference) / 29) ** 0.5
    assert answer["temperature_normal"] == pytest.approx(normal, abs=0.051)
    assert answer["temperature_sigma"] == pytest.approx(sigma, abs=0.006)
    assert by_year[2085]["temperature_mean"] == pytest.approx(mean("cordex", 2085), abs=0.051)
    assert by_year[2085]["temperature_anomaly"] == pytest.approx(mean("cordex", 2085) - normal, abs=0.11)


def test_the_winter_2025_is_simulated_and_the_year_2025_observed(client: TestClient) -> None:
    """ERA5 and CORDEX overlap from 21 to 31/12/2025: what ERA5 holds whole is ERA5."""
    answer = client.get("/api/years", params={**GRENOBLE, "start": "2044-12-21", "end": "2045-03-20"}).json()
    by_year = {y["year"]: y for y in answer["years"]}
    assert by_year[2025]["origin"] == "simulated"  # 21/12/2025 to 20/03/2026
    assert by_year[2024]["origin"] == "observed"
    assert by_year[2100]["temperature_mean"] is None  # runs into 2101
    december = client.get("/api/years", params={**GRENOBLE, "start": "2044-12-01", "end": "2044-12-31"}).json()
    assert {y["year"]: y for y in december["years"]}[2025]["origin"] == "observed"
    assert days(client, "2025-12-21", "2025-12-31").json()["has_simulated"] is False
    assert days(client, "2025-12-21", "2026-01-10").json()["has_simulated"] is True


def test_kinds_split_20_60_20() -> None:
    from src.app.api import kinds
    values = {1996 + i: float(v) for i, v in enumerate([5, 3, 9, 1, 7, 2, 8, 4, 6, 0])}
    cool, normal, warm = kinds.split(values)
    assert cool == [1999, 2005]  # 1 and 0
    assert warm == [1998, 2002]  # 9 and 8
    assert len(normal) == 6
    assert [len(part) for part in kinds.split({y: float(y) for y in range(30)})] == [6, 18, 6]
    assert [len(part) for part in kinds.split({y: float(y) for y in range(29)})] == [6, 17, 6]


def test_the_seasons_of_each_epoch_are_ranked_by_tasmax(client: TestClient) -> None:
    response = client.get("/api/kinds", params={**GRENOBLE, "start": "2030-06-21", "end": "2030-09-20"})
    assert response.status_code == 200
    epochs = {e["id"]: e for e in response.json()["epochs"]}
    assert list(epochs) == ["old", "new", "future"]
    today, later = epochs["old"], epochs["future"]
    assert today["origin"] == "observed" and later["origin"] == "simulated"
    assert epochs["new"]["origin"] is None  # 2011-2025 past, 2026-2050 simulated
    assert sorted(today["cool"] + today["normal"] + today["warm"]) == list(range(1970, 2011))
    assert (len(today["cool"]), len(today["warm"])) == (8, 8)
    new = epochs["new"]["cool"] + epochs["new"]["normal"] + epochs["new"]["warm"]
    assert 2026 in new and len(new) == 40
    values = {int(y): v for y, v in today["values"].items()}
    assert max(values[y] for y in today["cool"]) <= min(values[y] for y in today["normal"])
    assert max(values[y] for y in today["normal"]) <= min(values[y] for y in today["warm"])

    # By brute force on the small store: tasmax from the 0.1 deg cell.
    def mean(source, year):
        days = [date(year, 6, 21) + timedelta(days=k) for k in range(92)]
        return sum(expected(source, d, "tasmax", fine=True) for d in days) / len(days)

    assert values[2010] == pytest.approx(mean("era5", 2010), abs=0.051)
    assert {int(y): v for y, v in later["values"].items()}[2070] == pytest.approx(
        mean("cordex", 2070), abs=0.051)


def test_the_winters_running_into_2101_are_left_out(client: TestClient) -> None:
    answer = client.get("/api/kinds", params={**GRENOBLE, "start": "2030-12-21", "end": "2031-03-20"}).json()
    epochs = {e["id"]: e for e in answer["epochs"]}
    new = epochs["new"]["cool"] + epochs["new"]["normal"] + epochs["new"]["warm"]
    assert 2025 in new and 2026 in new and 2024 in new and len(new) == 40
    end = epochs["future"]["cool"] + epochs["future"]["normal"] + epochs["future"]["warm"]
    assert 2100 not in end and 2099 in end


def test_the_config_serves_the_epochs(client: TestClient) -> None:
    config = client.get("/api/config").json()
    assert [(e["id"], e["first"], e["last"]) for e in config["epochs"]] == [
        ("old", 1970, 2010), ("new", 2011, 2050), ("future", 2051, 2100)]
    assert config["epochs_default"] == "new"


@pytest.fixture
def map_client(store_path, map_store_path) -> TestClient:
    from src.app.api.app import get_map_store
    from src.app.maps import MapStore
    store, maps_store = Store(store_path), MapStore(map_store_path)
    app.dependency_overrides[get_store] = lambda: store
    app.dependency_overrides[get_map_store] = lambda: maps_store
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_the_map_cells_are_the_land_cells(map_client: TestClient) -> None:
    cells = map_client.get("/api/map/cells").json()
    assert cells["step"] == 0.25 and cells["north"] == 46.0 and cells["west"] == 5.0
    assert len(cells["rows"]) == 24  # 25 cells, the north-west one is sea
    assert (0, 0) not in set(zip(cells["rows"], cells["cols"]))


def test_a_map_is_days_by_cells_in_tenths(map_client: TestClient) -> None:
    import numpy as np
    response = map_client.get("/api/map/tasmax", params={"start": "2044-07-14", "end": "2044-07-16"})
    assert response.status_code == 200
    assert response.headers["x-days"] == "3" and response.headers["x-cells"] == "24"
    assert response.headers["x-origin"] == "simulated" and response.headers["x-start"] == "2044-07-14"
    values = np.frombuffer(response.content, dtype="<i2").reshape(3, 24)
    rows = map_client.get("/api/map/cells").json()["rows"]
    k = (date(2044, 7, 14) - date(2025, 12, 21)).days % 3000
    # Hundredths in the store, tenths on the wire.
    assert values[0].tolist() == [round((k + 10 * r) / 10) for r in rows]
    assert values[1, 0] - values[0, 0] in (0, 1)


def test_a_map_follows_the_rules_of_a_search(map_client: TestClient) -> None:
    past = map_client.get("/api/map/tasmax", params={"start": "1985-07-14", "end": "1985-07-14"})
    assert past.headers["x-origin"] == "observed"
    assert map_client.get("/api/map/tasmax", params={"start": "2025-12-15", "end": "2026-01-10"}).status_code == 400
    assert map_client.get("/api/map/tasmax", params={"start": "2044-01-01", "end": "2044-06-30"}).status_code == 400
    assert map_client.get("/api/map/sfcWind", params={"start": "2044-07-01", "end": "2044-07-02"}).status_code == 404


def test_without_a_map_store_the_maps_say_so(client: TestClient) -> None:
    from src.app.api.app import get_map_store
    app.dependency_overrides[get_map_store] = lambda: None
    response = client.get("/api/map/cells")
    assert response.status_code == 503
    assert response.json()["message"] == "Les cartes ne sont pas disponibles sur ce serveur."


def test_rain_maps_are_tenths_of_a_mm_and_unbuilt_variables_are_absent(map_client: TestClient) -> None:
    import numpy as np
    assert map_client.get("/api/map/cells").json()["variables"] == ["tasmax", "pr", "soil_anomaly"]
    response = map_client.get("/api/map/pr", params={"start": "1970-01-01", "end": "1970-01-02"})
    values = np.frombuffer(response.content, dtype="<i2").reshape(2, 24)
    assert (values[0] == -32768).all()  # no value on the first day
    assert (values[1] == 1).all()  # day index 1, 0.1 mm
    assert map_client.get("/api/map/clt", params={"start": "2044-07-01", "end": "2044-07-02"}).status_code == 404


def test_soil_anomaly_maps_are_signed_tenths_of_a_point(map_client: TestClient) -> None:
    import numpy as np
    response = map_client.get("/api/map/soil_anomaly", params={"start": "1970-01-01", "end": "1970-01-03"})
    values = np.frombuffer(response.content, dtype="<i2").reshape(3, 24)
    assert (values[0] == -32768).all()  # no value on the first day
    assert (values[2] == -20).all()  # -2 points


# --- the simulation is named by the store --------------------------------------

def test_config_names_the_simulation_of_the_store(client: TestClient) -> None:
    sim = client.get("/api/config").json()["simulation"]
    assert sim["model"] == "EC-EARTH (r12i1p1) / SMHI-RCA4, CORDEX EUR-11, scénario RCP 4.5"
    assert sim["source"] == "CORDEX EUR-11 corrigé"
    assert (sim["driving"], sim["regional"], sim["scenario"]) == ("EC-EARTH", "RCA4", "RCP 4.5")
    assert (sim["calibration_start"], sim["calibration_end"]) == ("1970-01-01", "2005-12-31")


def test_the_provenance_of_simulated_days_is_the_store_s(client: TestClient) -> None:
    grid = days(client, "2044-07-01", "2044-07-03").json()["grid"]
    assert grid["model"] == "EC-EARTH (r12i1p1) / SMHI-RCA4, CORDEX EUR-11, scénario RCP 4.5"
    assert (grid["calibration_start"], grid["calibration_end"]) == ("1970-01-01", "2005-12-31")


def copied(path, tmp_path, name: str):
    import shutil
    target = tmp_path / name
    shutil.copytree(path, target)
    return target


def test_a_store_that_does_not_name_its_simulation_is_refused(store_path, tmp_path) -> None:
    import zarr
    path = copied(store_path, tmp_path, "point.zarr")
    arr = zarr.open_array(path / "cordex010" / "tas", mode="r+")
    attrs = dict(arr.attrs)
    del attrs["simulation"]
    arr.attrs.clear()
    arr.attrs.update(attrs)
    with pytest.raises(RuntimeError, match="simulation"):
        Store(path)


def test_a_store_mixing_two_simulations_is_refused(store_path, tmp_path) -> None:
    import zarr
    from conftest import SIMULATION
    path = copied(store_path, tmp_path, "point.zarr")
    zarr.open_array(path / "cordex010" / "tasmax", mode="r+").attrs["simulation"] = (
        SIMULATION | {"driving": "MPI-ESM1-2-HR"})
    with pytest.raises(RuntimeError, match="simulations differentes"):
        Store(path)


# --- so are the datasets ---------------------------------------------------------

def test_a_cell_outside_e_obs_names_its_fallback(client: TestClient) -> None:
    where = {"latitude": 45.5, "longitude": 5.5}
    past = days(client, "1985-01-01", "1985-01-02", where).json()
    assert {d["source"] for d in past["days"]} == {"ERA5-Land (températures), ERA5"}
    future = days(client, "2044-07-01", "2044-07-02", where).json()
    assert future["grid"]["reference"] == "ERA5-Land (températures), ERA5"


def test_the_climate_diagram_names_the_datasets(client: TestClient) -> None:
    answer = client.get("/api/climate", params={**GRENOBLE, "start": "1985-06-01", "end": "1985-06-30"}).json()
    assert answer["window"]["source"] == "E-OBS (températures), ERA5"
    assert answer["reference"]["source"] == "E-OBS (températures), ERA5"


def test_a_store_that_does_not_name_its_datasets_is_refused(store_path, tmp_path) -> None:
    import zarr
    path = copied(store_path, tmp_path, "point.zarr")
    arr = zarr.open_array(path / "era5" / "pr", mode="r+")
    attrs = dict(arr.attrs)
    del attrs["reference"]
    arr.attrs.clear()
    arr.attrs.update(attrs)
    with pytest.raises(RuntimeError, match="de quelles donnees"):
        Store(path)


def test_e_obs_without_its_mask_is_refused(store_path, tmp_path) -> None:
    import shutil
    path = copied(store_path, tmp_path, "point.zarr")
    shutil.rmtree(path / "eobs010")
    with pytest.raises(RuntimeError, match="sans masque"):
        Store(path)


def test_maps_of_another_simulation_stop_the_start(store_path, map_store_path, tmp_path,
                                                   monkeypatch) -> None:
    import zarr
    from src.app import maps
    from src.app.api import app as api
    from conftest import SIMULATION
    path = copied(map_store_path, tmp_path, "map.zarr")
    other = SIMULATION | {"regional": "ICON-CLM"}
    for name in ("tasmax", "pr", "soil_anomaly", "psl"):
        zarr.open_array(path / "cordex" / name, mode="r+").attrs["simulation"] = other
    store = Store(store_path)
    monkeypatch.setattr(api, "get_store", lambda: store)
    monkeypatch.setattr(maps, "open_store", lambda: maps.MapStore(path))
    api.get_map_store.cache_clear()
    try:
        with pytest.raises(RuntimeError, match="le site sert"):
            api.get_map_store()
    finally:
        api.get_map_store.cache_clear()


def test_isobars_are_the_pressure_of_the_box_at_half_a_degree(map_client: TestClient, monkeypatch) -> None:
    import numpy as np
    from src.app import maps
    monkeypatch.setattr(maps, "SMOOTH", 1)  # one pass, for arithmetic that can be read
    assert map_client.get("/api/map/cells").json()["isobars"] is True
    response = map_client.get("/api/map/isobars", params={"start": "2044-07-14", "end": "2044-07-15"})
    assert response.status_code == 200
    h = response.headers
    # 5 x 5 cells of 0.25 deg: two whole blocks of 2 x 2 each way.
    assert (h["x-days"], h["x-rows"], h["x-cols"]) == ("2", "2", "2")
    assert (float(h["x-north"]), float(h["x-west"]), float(h["x-step"])) == (45.875, 5.125, 0.5)
    assert h["x-origin"] == "simulated"
    values = np.frombuffer(response.content, dtype="<i2").reshape(2, 2, 2)
    k = (date(2044, 7, 14) - date(2025, 12, 21)).days % 100
    assert values[0, 0, 0] == -32768  # the north-west block holds a cell without value
    # Tenths of a hPa, 1000 hPa + day + the column: blocks of 0.5 and 2.5 hPa,
    # then 1-2-1 smoothed, a missing neighbour left out. The rows are equal, so
    # only the columns move: (0.5 + 2 x 2.5) / 3 = 1.83 in the south-east block.
    assert values[0, 1, 1] == 10000 + 10 * k + 18
    assert values[0, 1, 0] == 10000 + 10 * k + 12  # (2 x 0.5 + 2.5) / 3
    assert values[0, 0, 1] == 10000 + 10 * k + 25  # its western neighbour is missing
    assert map_client.get("/api/map/isobars", params={"start": "2025-12-15", "end": "2026-01-10"}).status_code == 400


def test_isobars_are_not_a_variable_of_the_menu(map_client: TestClient) -> None:
    assert "psl" not in map_client.get("/api/map/cells").json()["variables"]


def test_the_smoothing_keeps_a_flat_or_sloping_field_and_its_gaps() -> None:
    import numpy as np
    from src.app.maps import smooth
    flat = np.full((4, 5), 1013.0)
    assert np.allclose(smooth(flat, 2), flat)
    slope = np.add.outer(np.arange(4.0), np.arange(5.0))
    assert np.allclose(smooth(slope)[1:-1, 1:-1], slope[1:-1, 1:-1])  # inside, a plane is kept
    peak = np.zeros((3, 3))
    peak[1, 1] = 16
    assert smooth(peak)[1, 1] == 4  # (2 x 2) x 16 / (4 x 4)
    gap = flat.copy()
    gap[0, 0] = np.nan
    out = smooth(gap)
    assert np.isnan(out[0, 0]) and np.allclose(out[~np.isnan(out)], 1013.0)


def test_the_summary_counts_days_and_their_normal(client: TestClient) -> None:
    response = client.get("/api/summary", params={**GRENOBLE, "start": "2044-07-01", "end": "2044-07-10"})
    assert response.status_code == 200
    answer = response.json()
    figures = answer["figures"]
    assert set(figures) == {"tasmax_mean", "tas_mean", "hot_35", "hot_40", "tropical_nights",
                            "summer_days", "frost_days", "precipitation"}

    # By brute force on the small store: tasmax from the 0.1 deg cell.
    days = [date(2044, 7, d) for d in range(1, 11)]
    tx = [expected("cordex", d, "tasmax", fine=True) for d in days]
    assert figures["tasmax_mean"]["value"] == pytest.approx(sum(tx) / 10, abs=0.051)
    assert figures["hot_35"]["value"] == sum(t >= 35 for t in tx)
    assert figures["summer_days"]["value"] == sum(t > 25 for t in tx)

    def year_tx(year):
        return [expected("era5", date(year, 7, d), "tasmax", fine=True) for d in range(1, 11)]
    normal = sum(sum(t > 25 for t in year_tx(y)) for y in range(1991, 2021)) / 30
    assert figures["summer_days"]["normal"] == pytest.approx(normal, abs=0.051)
    assert answer["reference_start"] == "1991-01-01"


def test_the_summary_of_a_winter_reads_the_year_after_the_reference(client: TestClient) -> None:
    answer = client.get("/api/summary", params={**GRENOBLE, "start": "2044-12-21", "end": "2045-03-20"}).json()
    assert answer["figures"]["frost_days"]["normal"] is not None


# --- the place nearest a point of the map ------------------------------------

PLACES = (
    "name\tlatitude\tlongitude\tcountry\tpopulation\n"
    "Lyon\t45.7485\t4.8467\tFR\t522969\n"
    "Grenoble\t45.1787\t5.7148\tFR\t158198\n"
    "Vienne\t48.2085\t16.3721\tAT\t1691468\n"
)


@pytest.fixture
def places_client(client: TestClient, tmp_path) -> TestClient:
    from src.app.api.app import get_places
    from src.app.api.places import Places
    path = tmp_path / "places.tsv"
    path.write_text(PLACES, encoding="utf-8")
    found = Places(path)
    app.dependency_overrides[get_places] = lambda: found
    return client


def test_a_point_is_named_after_the_nearest_town(places_client: TestClient) -> None:
    near = places_client.get("/api/place", params={"latitude": 45.3, "longitude": 5.6}).json()
    assert near["name"] == "Grenoble" and near["country"] == "FR"
    assert 10 < near["distance_km"] < 20
    assert places_client.get("/api/place", params={"latitude": 48.2, "longitude": 16.4}).json()["name"] == "Vienne"


def test_a_point_far_from_every_town_has_no_name(places_client: TestClient) -> None:
    far = places_client.get("/api/place", params={"latitude": 46.0, "longitude": -10.0}).json()
    assert far == {"name": None, "country": None, "distance_km": None}


def test_a_place_needs_a_point_on_the_earth(places_client: TestClient) -> None:
    assert places_client.get("/api/place", params={"latitude": 95, "longitude": 5}).status_code == 422
    assert places_client.get("/api/place", params={"latitude": 45}).status_code == 422


def test_the_cities_of_the_map_are_the_large_towns_largest_first(places_client: TestClient) -> None:
    cities = places_client.get("/api/cities").json()
    assert cities["name"] == ["Vienne", "Lyon", "Grenoble"]
    assert cities["population"] == [1691468, 522969, 158198]
    assert cities["latitude"][1] == 45.7485 and cities["longitude"][1] == 4.8467


def test_the_city_of_contrast_is_a_large_european_city_far_south() -> None:
    from src.app.api.places import Places
    import tempfile
    from pathlib import Path
    rows = (
        "name\tlatitude\tlongitude\tcountry\tpopulation\n"
        "Paris\t48.8534\t2.3488\tFR\t2138551\n"
        "Lyon\t45.7485\t4.8467\tFR\t522969\n"
        "Barcelone\t41.3888\t2.159\tES\t1620343\n"
        "Toulouse\t43.6043\t1.4437\tFR\t433055\n"
        "Alger\t36.7525\t3.042\tDZ\t1977663\n"
        "Bruxelles\t50.8505\t4.3488\tBE\t1019022\n"
    )
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "places.tsv"
        path.write_text(rows, encoding="utf-8")
        found = Places(path)
    served = lambda lat, lon: True  # noqa: E731
    # Algiers is nearer 800 km south of Paris, but not in Europe; Toulouse is too small.
    assert found.contrast(48.86, 2.35, served)["name"] == "Barcelone"
    # Lyon is less than 300 km from Lyon: never itself.
    assert found.contrast(45.76, 4.84, served)["name"] == "Barcelone"
    # A place of the south looks north.
    assert found.contrast(43.3, 5.37, served)["name"] == "Bruxelles"
    # A city whose data are not served is passed over.
    assert found.contrast(48.86, 2.35, lambda lat, lon: lat > 45)["name"] == "Lyon"
    assert found.contrast(48.86, 2.35, lambda lat, lon: False) is None


def test_the_city_of_contrast_is_served_with_its_point(places_client: TestClient) -> None:
    answer = places_client.get("/api/contrast", params={"latitude": 45.18, "longitude": 5.71}).json()
    assert set(answer) == {"name", "latitude", "longitude"}
    assert places_client.get("/api/contrast", params={"latitude": 95, "longitude": 5}).status_code == 422


def test_without_a_list_of_places_the_server_says_so(client: TestClient) -> None:
    from src.app.api.app import get_places
    app.dependency_overrides[get_places] = lambda: None
    response = client.get("/api/place", params={"latitude": 45.3, "longitude": 5.6})
    assert response.status_code == 503
    assert response.json()["message"] == "La liste des lieux n'est pas disponible sur ce serveur."


def test_the_config_gives_the_frame_of_the_maps_when_there_are_maps(client: TestClient, map_store_path) -> None:
    from src.app.api.app import get_map_store
    from src.app.maps import MapStore
    app.dependency_overrides[get_map_store] = lambda: None
    assert client.get("/api/config").json()["map_box"] is None
    found = MapStore(map_store_path)
    app.dependency_overrides[get_map_store] = lambda: found
    assert client.get("/api/config").json()["map_box"] == {"west": -25.0, "east": 45.0, "south": 34.0, "north": 72.0}


def test_each_epoch_names_its_hottest_day_and_its_coldest_night(client: TestClient) -> None:
    answer = client.get("/api/kinds", params={**GRENOBLE, "start": "2030-06-21", "end": "2030-09-20"}).json()
    old = {e["id"]: e for e in answer["epochs"]}["old"]

    # By brute force on the small store, the 0.1 deg cell, every summer of 1970-2010.
    days = [(year, date(year, 6, 21) + timedelta(days=k)) for year in range(1970, 2011) for k in range(92)]
    hot = max(days, key=lambda yd: (expected("era5", yd[1], "tasmax", fine=True), yd[1]))
    cold = max(days, key=lambda yd: (-expected("era5", yd[1], "tasmin", fine=True), yd[1]))
    assert old["hottest"]["date"] == hot[1].isoformat() and old["hottest"]["year"] == hot[0]
    assert old["hottest"]["value"] == pytest.approx(expected("era5", hot[1], "tasmax", fine=True), abs=0.051)
    assert old["coldest"]["date"] == cold[1].isoformat() and old["coldest"]["year"] == cold[0]
    assert old["coldest"]["value"] == pytest.approx(expected("era5", cold[1], "tasmin", fine=True), abs=0.051)


def test_a_missing_map_store_is_silent_and_a_broken_one_is_logged(tmp_path, caplog) -> None:
    """No map store is the ordinary case; one that is there and serves nothing
    is a fault the log names, and the site still runs without maps."""
    import zarr
    from src.app import maps
    with caplog.at_level("WARNING", logger="src.app.maps"):
        assert maps.open_store(tmp_path / "absent.zarr") is None
    assert not caplog.records
    broken = tmp_path / "map.zarr"
    zarr.open_group(broken, mode="w")
    with caplog.at_level("WARNING", logger="src.app.maps"):
        assert maps.open_store(broken) is None
    assert "cartes non servies" in caplog.text


def test_an_answer_carries_its_mark_and_a_mark_that_holds_is_answered_304(client: TestClient) -> None:
    first = client.get("/api/config")
    assert first.headers["cache-control"] == "public, max-age=3600"
    mark = first.headers["etag"]
    again = client.get("/api/config", headers={"If-None-Match": mark})
    assert again.status_code == 304 and not again.content and again.headers["etag"] == mark
    assert client.get("/api/config", headers={"If-None-Match": 'W/"autre"'}).status_code == 200


def test_a_refusal_is_not_kept(client: TestClient) -> None:
    refused = client.get("/api/days", params={"latitude": 40.7, "longitude": -74.0,
                                              "start": "2063-06-21", "end": "2063-09-20"})
    assert refused.status_code == 400
    assert "etag" not in refused.headers and "cache-control" not in refused.headers


def test_a_series_read_once_is_kept(store_path) -> None:
    """The six calls of a page read the same chunks: the second reading of a
    place does not go back to the arrays."""
    import numpy as np
    store = Store(store_path)
    i, j = (int(k[0]) for k in np.nonzero(store.domain))
    cell = store.cell(float(store.latitude[i]), float(store.longitude[j]))
    first = store.values("era5", cell, date(1991, 1, 1), date(2020, 12, 31), ("tasmax", "pr"))
    store.arrays = {}
    again = store.values("era5", cell, date(2003, 6, 21), date(2003, 9, 20), ("tasmax", "pr"))
    k = (date(2003, 6, 21) - date(1991, 1, 1)).days
    assert np.array_equal(again["tasmax"], first["tasmax"][k:k + 92], equal_nan=True)


def test_the_server_does_not_load_the_building_chain() -> None:
    """xarray, dask and the correction modules belong to the builders of the
    stores: imported by the server, they would triple its start-up."""
    import subprocess
    import sys
    from pathlib import Path
    code = ("import sys, src.app.api.app; "
            "print(sorted({'xarray', 'pandas', 'dask', 'scipy', 'netCDF4', 'src.correction'} & set(sys.modules)))")
    out = subprocess.run([sys.executable, "-W", "ignore", "-c", code], capture_output=True, text=True,
                         cwd=Path(__file__).resolve().parents[1], check=True)
    assert out.stdout.strip() == "[]"


def test_health_says_what_is_served_and_is_never_kept(client: TestClient) -> None:
    answer = client.get("/api/health")
    assert answer.status_code == 200
    assert answer.json()["status"] == "ok" and answer.json()["built"]
    assert answer.headers["cache-control"] == "no-store" and "etag" not in answer.headers


def test_covered_says_which_places_a_search_would_accept(client: TestClient) -> None:
    import numpy as np
    store = app.dependency_overrides[get_store]()
    i, j = (int(k[0]) for k in np.nonzero(store.domain))
    inside = (float(store.latitude[i]), float(store.longitude[j]))
    answer = client.get("/api/covered", params={"latitude": [inside[0], 40.7], "longitude": [inside[1], -74.0]})
    assert answer.status_code == 200 and answer.json() == {"covered": [True, False]}
    assert client.get("/api/covered", params={"latitude": [1.0, 2.0], "longitude": [1.0]}).status_code == 422


# --- what a shared link shows (share.py) and the rank of a season ---------------


def _inside(store) -> tuple[float, float]:
    import numpy as np
    i, j = (int(k[0]) for k in np.nonzero(store.domain))
    return float(store.latitude[i]), float(store.longitude[j])


def test_a_season_of_the_form_is_named_and_other_dates_are_not() -> None:
    from src.app.api import share
    assert share.season_title(date(2075, 6, 21), date(2075, 9, 20)) == "Été 2075"
    assert share.season_title(date(2080, 12, 21), date(2081, 3, 20)) == "Hiver 2080-2081"
    assert share.season_title(date(2075, 6, 21), date(2075, 9, 19)) is None
    assert share.season_title(date(2075, 7, 1), date(2075, 7, 31)) is None


def test_the_picture_of_a_search_wears_the_colours_of_the_calendar() -> None:
    """The ten colours are written twice, in the sheet and in share.py: held equal here."""
    import re
    from pathlib import Path
    from src.app.api import share
    sheet = (Path(__file__).resolve().parents[1] / "web/static/css/style.css").read_text()
    tiles = dict(re.findall(r'body\.results \[data-band="(\d)"\] \{ --tile: (#[0-9a-f]{6});', sheet))
    assert tuple(tiles[str(k)] for k in range(10)) == share.TILES


def test_the_head_of_a_results_page_is_filled_for_its_search(client: TestClient) -> None:
    lat, lon = _inside(app.dependency_overrides[get_store]())
    page = client.get("/resultats", params={"lieu": "Lyon", "lat": lat, "lon": lon,
                                            "debut": "2063-06-21", "fin": "2063-09-20"}).text
    assert "<title>Été 2063 à Lyon · Météo 2100</title>" in page
    assert '<meta property="og:title" content="Été 2063 à Lyon" />' in page
    assert "pas une prévision" in page.split('name="description"')[1].split("/>")[0]
    assert "api/card.png?latitude=" in page and 'name="twitter:card"' in page


def test_an_address_that_is_no_search_still_gets_its_page_and_nothing_unescaped(client: TestClient) -> None:
    answer = client.get("/resultats", params={"lieu": '<script>alert(1)</script>"', "lat": "abc",
                                              "lon": "2", "debut": "x", "fin": "y"})
    assert answer.status_code == 200
    head = answer.text.split("</head>")[0]
    assert "<script>alert" not in head and "&lt;script&gt;" in head
    assert "static/share.png" in head and "api/card.png" not in head


def test_the_other_pages_carry_a_title_a_description_and_a_picture(client: TestClient) -> None:
    for path in ("/", "/cartes", "/documentation", "/climats"):
        head = client.get(path).text.split("</head>")[0]
        assert head.count("<title>") == 1 and 'name="description"' in head
        assert 'property="og:image"' in head and "static/share.png" in head


def test_the_picture_of_a_search_is_a_png_of_the_size_previews_ask(client: TestClient) -> None:
    import struct
    lat, lon = _inside(app.dependency_overrides[get_store]())
    answer = client.get("/api/card.png", params={"latitude": lat, "longitude": lon,
                                                 "start": "2063-06-21", "end": "2063-09-20"})
    assert answer.status_code == 200 and answer.headers["content-type"] == "image/png"
    assert answer.content[:8] == b"\x89PNG\r\n\x1a\n"
    assert struct.unpack(">II", answer.content[16:24]) == (1200, 630)
    refused = client.get("/api/card.png", params={"latitude": 40.7, "longitude": -74.0,
                                                  "start": "2063-06-21", "end": "2063-09-20"})
    assert refused.status_code == 400


def test_the_rank_counts_the_observed_years_warmer_than_the_season_shown(client: TestClient) -> None:
    import numpy as np
    from src.app.api.years import shifted
    store = app.dependency_overrides[get_store]()
    lat, lon = _inside(store)
    cell = store.cell(lat, lon)

    def mean(year: int, start: date, end: date, source: str) -> float:
        first, last = shifted(start, end, year)
        return float(np.nanmean(store.values(source, cell, first, last, ("tasmax",))["tasmax"]))

    for start, end, source in ((date(2063, 6, 21), date(2063, 9, 20), "cordex"),
                               (date(2003, 6, 21), date(2003, 9, 20), "era5")):
        rank = client.get("/api/summary", params={"latitude": lat, "longitude": lon,
                                                  "start": start.isoformat(), "end": end.isoformat()}).json()["rank"]
        shown = mean(start.year, start, end, source)
        others = [y for y in range(1970, 2026) if y != start.year]
        warmer = [y for y in others if mean(y, start, end, "era5") > shown]
        assert (rank["first"], rank["last"], rank["total"]) == (others[0], others[-1], len(others))
        assert rank["warmer"] == len(warmer)
        assert rank["warmer_years"] == (warmer if len(warmer) <= 3 else [])
