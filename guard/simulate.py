"""Synthetic arrow-puzzle snapshots. Parameters have no empirical calibration."""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .metrics import schema

GAME = "arrows"
START = datetime(2026, 1, 1, tzinfo=timezone.utc)
CLOSE = START + timedelta(days=1)
EARLY_LOOK = START + timedelta(days=3)
READOUT = CLOSE + timedelta(days=10)
MAX_DELAY = timedelta(hours=36)


@dataclass(frozen=True)
class Settings:
    installs: int = 60_000
    treatment_probability: float = .5
    connectivity: float = .8
    exposed_return_shift: float = 0
    # Mutually exclusive synthetic responses to each online pre-D7 ad below level 20.
    early_exit: float = 0
    early_extension: float = 0

    def __post_init__(self):
        if not (0 <= self.early_exit <= 1 and 0 <= self.early_extension <= 1
                and self.early_exit + self.early_extension <= 1):
            raise ValueError("Early ad response probabilities must be nonnegative and sum to at most one")


def simulate(db, seed, experiment, settings=Settings(), as_of=READOUT):
    schema(db)
    db.execute("""
        INSERT INTO experiments VALUES (?, ?, ?, ?, 0.5, ?, ?, 'revenue_d0_d7', 'retention_d7')
    """, [GAME, experiment, START, CLOSE, READOUT, as_of - MAX_DELAY])
    variables = dict(simulation_seed=seed, installs=settings.installs,
                     treatment_probability=settings.treatment_probability,
                     connectivity=settings.connectivity, return_shift=settings.exposed_return_shift,
                     early_exit=settings.early_exit, early_extension=settings.early_extension)
    for key, value in variables.items():
        db.execute(f"SET VARIABLE {key} = ?", [value])
    db.execute(Path(__file__).with_name("simulate.sql").read_text())
    for key in variables:
        db.execute(f"RESET VARIABLE {key}")
