"""Regenerate the hardware constants + golden vectors, then simulate the RTL.

    python -m alzmarkov.simulate            (from the Models/ folder; needs Icarus Verilog)

Exits non-zero unless the RTL reproduces the Python fixed-point model bit for bit.
"""

from __future__ import annotations

import shutil
import subprocess
import sys

from . import hardware
from .config import HARDWARE_DIR, MODELS_DIR

BUILD_DIR = MODELS_DIR / "build"


def run_simulation() -> str:
    if not shutil.which("iverilog") or not shutil.which("vvp"):
        raise FileNotFoundError("Icarus Verilog (iverilog, vvp) is not on PATH")
    rtl, tb = HARDWARE_DIR / "rtl", HARDWARE_DIR / "tb"
    BUILD_DIR.mkdir(exist_ok=True)
    binary = BUILD_DIR / "tb_ctmc.vvp"
    subprocess.run(
        ["iverilog", "-g2005", "-I", str(rtl), "-I", str(tb), "-o", str(binary),
         str(tb / "tb_ctmc.v"), str(rtl / "pipe_mul.v"), str(rtl / "ctmc_core.v"),
         str(rtl / "ctmc_axi_lite.v")],
        check=True, capture_output=True, text=True,
    )
    # $readmemh paths are relative to the working directory: run from tb/
    result = subprocess.run(["vvp", "-n", str(binary)], cwd=tb, check=True, capture_output=True, text=True)
    return result.stdout


def main():
    hardware.main()
    output = run_simulation()
    print(output)
    if "PASS" not in output.splitlines():
        sys.exit(1)


if __name__ == "__main__":
    main()
