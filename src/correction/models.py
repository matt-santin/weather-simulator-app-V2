"""The CORDEX runs the correction chain can work on, chosen by WSA_MODEL.

    python -m src.correction.remap tas 1970-2100                  mpi, the default
    WSA_MODEL=rca4 python -m src.correction.remap tas 1970-2100

    mpi   MPI-ESM1-2-HR r1i1p1f1 / ICON-CLM-202407-1-1 (CLMcom-DWD), EUR-12,
          historical then ssp370 (docs/choix_modele_cmip6.md): the run the
          site serves
    mpi585  the same run, historical then ssp585: the reordered year
          calendar draws on both scenarios (figures/climat/calendrier_tracc.py).
          Its historical years are those of mpi, so it reads their remapped
          files from the mpi folders instead of remapping them again
    rca4  EC-EARTH r12i1p1 / SMHI-RCA4, EUR-11, historical then rcp45: the
          former run, its serving store kept on the drive

Both runs share the same rotated grid (412 x 424 cells, pole 39.25 N, 162 W;
coordinates equal to 4e-15 deg), so the remapping weights onto ERA5 and
ERA5-Land are computed once and serve both.

Each run writes to its own folders: remapped and corrected files on the drive
(cordex/<out>_025, <out>_025_qdm, <out>_025_qdm_eobs, <out>_010,
<out>_010_qdm_eobs), tables and logs
under data/correction/<tables>. The files of the derived chain are always one
per year, named after the run.

The serving store (src.store.build) copies the run's description (Model.
simulation) onto every array it builds from it: the site names the simulation
it serves from the store, never from its own code.
"""

import os
from dataclasses import dataclass
from pathlib import Path

from src.config import ARCHIVE


@dataclass(frozen=True)
class Model:
    key: str
    domain: str  # as in the file names
    src: Path  # downloaded daily files
    stem: str  # file name between the domain and the time step, {exp} for the experiment
    hist_end: int  # last year of the historical experiment
    scenario: str
    out: str  # prefix of the remapped and corrected folders on the drive
    tables: str  # sub-folder of data/correction, "" for the first run
    # As the site names them.
    driving: str  # global model, short name
    driving_id: str  # global model, as in CORDEX
    member: str  # ensemble member of the global model
    regional: str  # regional model, short name
    regional_id: str  # regional model, as in CORDEX
    institute: str  # of the regional model
    scenario_label: str
    provider: str  # where the files were downloaded from
    # Prefix of another run's remapped folders that hold the historical years,
    # when they are the same simulation ("" for none).
    hist_out: str = ""

    def remapped_dir(self, suffix: str, year: int) -> Path:
        """Folder on the drive of the remapped files of that year (suffix
        "_025" or "_010")."""
        prefix = self.hist_out if self.hist_out and year <= self.hist_end else self.out
        return ARCHIVE / "cordex" / (prefix + suffix)

    def yearly(self, name: str, year: int) -> str:
        exp = "historical" if year <= self.hist_end else self.scenario
        return (f"{name}_{self.domain}_{self.stem.format(exp=exp)}_day_"
                f"{year}0101-{year}1231.nc")

    def source(self, name: str, year: int) -> Path:
        """The downloaded file that holds that year: one per year from the CDS,
        several per file from ESGF."""
        path = self.src / self.yearly(name, year)
        if path.exists():
            return path
        stem = self.yearly(name, year).rsplit("_", 1)[0]
        for p in self.src.glob(stem + "_*.nc"):
            start, end = p.stem.rsplit("_", 1)[1].split("-")
            if int(start[:4]) <= year <= int(end[:4]):
                return p
        raise FileNotFoundError(f"{name} {year} absent de {self.src}")

    def simulation(self) -> dict[str, str]:
        """What the site shows of the run. The correction is calibrated on
        1970 to the end of the historical experiment (src.correction.qdm.CAL)."""
        return {
            "driving": self.driving,
            "driving_id": self.driving_id,
            "member": self.member,
            "regional": self.regional,
            "regional_id": self.regional_id,
            "institute": self.institute,
            "domain": self.domain,
            "scenario": self.scenario_label,
            "provider": self.provider,
            "calibration_start": "1970-01-01",
            "calibration_end": f"{self.hist_end}-12-31",
        }


MODELS = {
    "rca4": Model("rca4", "EUR-11", ARCHIVE / "cordex" / "eur11",
                  "ICHEC-EC-EARTH_{exp}_r12i1p1_SMHI-RCA4_v1", 2005, "rcp45", "eur11", "",
                  driving="EC-EARTH", driving_id="ICHEC-EC-EARTH", member="r12i1p1",
                  regional="RCA4", regional_id="SMHI-RCA4", institute="SMHI",
                  scenario_label="RCP 4.5", provider="Copernicus Climate Data Store"),
    "mpi": Model("mpi", "EUR-12", ARCHIVE / "cordex" / "eur12_mpi-esm1-2-hr_icon-clm",
                 "MPI-ESM1-2-HR_{exp}_r1i1p1f1_CLMcom-DWD_ICON-CLM-202407-1-1_v1-r1",
                 2014, "ssp370", "eur12_mpi", "mpi",
                 driving="MPI-ESM1-2-HR", driving_id="MPI-ESM1-2-HR", member="r1i1p1f1",
                 regional="ICON-CLM", regional_id="ICON-CLM-202407-1-1", institute="CLMcom-DWD",
                 scenario_label="SSP3-7.0", provider="ESGF (DKRZ)"),
    "mpi585": Model("mpi585", "EUR-12", ARCHIVE / "cordex" / "eur12_mpi-esm1-2-hr_icon-clm",
                    "MPI-ESM1-2-HR_{exp}_r1i1p1f1_CLMcom-DWD_ICON-CLM-202407-1-1_v1-r1",
                    2014, "ssp585", "eur12_mpi585", "mpi585",
                    driving="MPI-ESM1-2-HR", driving_id="MPI-ESM1-2-HR", member="r1i1p1f1",
                    regional="ICON-CLM", regional_id="ICON-CLM-202407-1-1",
                    institute="CLMcom-DWD", scenario_label="SSP5-8.5",
                    provider="ESGF (DKRZ)", hist_out="eur12_mpi"),
}

MODEL = MODELS[os.environ.get("WSA_MODEL", "mpi")]
