"""Forecasts computed by the FPGA accelerator.

Two backends share one interface, so the rest of the system does not care which
one is used:

* ``SimulatedChip`` (default, no board needed): runs the real Verilog design in
  Icarus Verilog through its AXI4-Lite registers, exactly as the Zynq CPU would.
  The result is bit-identical to what the chip computes; only the speed differs.
* A board backend would write the same registers through /dev/mem or PYNQ's
  MMIO on the Zynq; see ``ChipBackend`` for the three calls it must provide.

The chip's MODEL_ID register is checked against the deployed model, so a chip
programmed with an older model is refused instead of silently giving other numbers.
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .config import HARDWARE_DIR, MODELS_DIR
from .forecast import Forecaster
from .hardware import ONE_P, HardwareParams, inputs_to_fixed

BUILD_DIR = MODELS_DIR / "build"
RTL_DIR = HARDWARE_DIR / "rtl"
TB_DIR = HARDWARE_DIR / "tb"
SOURCES = [TB_DIR / "tb_request.v", RTL_DIR / "pipe_mul.v", RTL_DIR / "ctmc_core.v",
           RTL_DIR / "ctmc_axi_lite.v", RTL_DIR / "ctmc_params.vh"]
CLOCK_MHZ = 100.0


class ChipError(RuntimeError):
    pass


@dataclass
class ChipForecast:
    matrix: np.ndarray          # 3x3, rows = current state, probabilities
    cycles: int                 # clock cycles reported by the accelerator
    scaling: int                # scaling exponent s used
    model_id: str               # MODEL_ID register (first 32 bits of the model sha256)
    backend: str

    @property
    def latency_us(self) -> float:
        return self.cycles / CLOCK_MHZ


def _to_signed(word: int) -> int:
    return word - (1 << 32) if word & 0x80000000 else word


class SimulatedChip:
    """The accelerator, simulated cycle by cycle in Icarus Verilog."""

    name = "fpga-simulation"

    def __init__(self, forecaster: Forecaster | None = None):
        self.forecaster = forecaster or Forecaster.load()
        self.params = HardwareParams(self.forecaster.params)
        self.binary = BUILD_DIR / "tb_request.vvp"

    # -- build ---------------------------------------------------------------
    def available(self) -> bool:
        return bool(shutil.which("iverilog") and shutil.which("vvp"))

    def _ensure_built(self):
        if not self.available():
            raise ChipError("Icarus Verilog (iverilog, vvp) is not on PATH")
        newest = max(p.stat().st_mtime for p in SOURCES)
        if self.binary.exists() and self.binary.stat().st_mtime >= newest:
            return
        BUILD_DIR.mkdir(exist_ok=True)
        cmd = ["iverilog", "-g2005", "-I", str(RTL_DIR), "-o", str(self.binary)]
        cmd += [str(p) for p in SOURCES if p.suffix == ".v"]
        result = subprocess.run(cmd, capture_output=True, text=True)
        if result.returncode != 0:
            raise ChipError(f"RTL compilation failed: {result.stderr.strip()}")

    # -- forecasts -------------------------------------------------------------
    def forecast_many(self, requests: list[tuple[dict, float]]) -> list[ChipForecast]:
        """requests: (covariates by name, horizon in months). One simulator run for all."""
        self._ensure_built()
        lines = []
        for covariates, months in requests:
            if not 0 <= months <= 120:
                raise ChipError("horizon must be between 0 and 120 months")
            x, dt = inputs_to_fixed(self.params, covariates, months)
            lines.append(" ".join(f"{w & 0xFFFFFFFF:08X}" for w in x + [dt]))

        with tempfile.TemporaryDirectory() as tmp:
            req = Path(tmp) / "request.mem"
            req.write_text("\n".join(lines) + "\n")
            # forward slashes: Verilog string handling and Windows paths
            result = subprocess.run(["vvp", "-n", str(self.binary), f"+req={req.as_posix()}"],
                                    capture_output=True, text=True, timeout=120)
        out = [line.split() for line in result.stdout.splitlines() if line.startswith("RESULT")]
        if result.returncode != 0 or len(out) != len(requests) or "DONE" not in result.stdout:
            raise ChipError(f"simulation failed: {result.stdout[-500:]} {result.stderr[-500:]}")

        expected_id = self.forecaster.version[:8].lower()
        forecasts = []
        for words in out:
            values = [int(w, 16) for w in words[1:]]
            matrix = np.array([_to_signed(v) for v in values[:9]], dtype=float).reshape(3, 3) / ONE_P
            model_id = f"{values[11]:08x}"
            if model_id != expected_id:
                raise ChipError(f"chip holds model {model_id}, the deployed model is {expected_id}: "
                                "regenerate the constants (python -m alzmarkov.simulate)")
            forecasts.append(ChipForecast(matrix, values[9], values[10], model_id, self.name))
        return forecasts

    def forecast(self, covariates: dict, months: float) -> ChipForecast:
        return self.forecast_many([(covariates, months)])[0]


ChipBackend = SimulatedChip     # the interface a board backend must reproduce


def get_chip(forecaster: Forecaster | None = None) -> SimulatedChip:
    return SimulatedChip(forecaster)
