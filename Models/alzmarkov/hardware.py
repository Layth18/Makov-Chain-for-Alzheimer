"""Fixed-point CTMC forecast: the exact arithmetic of the FPGA accelerator.

    python -m alzmarkov.hardware            (from the Models/ folder)

writes, from artifacts/model.json:
    hardware/rtl/ctmc_params.vh     model constants as Verilog functions
    hardware/tb/golden_vectors.mem  inputs + expected outputs for the RTL testbench
    artifacts/hardware_accuracy.json  fixed-point vs floating-point error

`ctmc_fixed` below is the specification of hardware/rtl/ctmc_core.v: every
multiply, shift and clamp happens in the same order with the same widths, so
the RTL must reproduce its output bit for bit. Python's `>>` on ints is an
arithmetic (floor) shift, like Verilog's `>>>` on signed values.

Algorithm (all integers, Qm.n = signed fixed point with n fractional bits):
  1. z_j   = clip((x_j - mean_j) * invstd_j, +-5)                      Q16.16
  2. eta_t = clamp(alpha_t + sum_j beta_tj z_j, -10, 4)                Q16.16
  3. q_t   = exp(eta_t) = 2^(eta_t log2 e): 2^frac from a 65-entry
             table with linear interpolation, then shifted by the
             integer part                                              Q8.24
  4. s     = smallest s >= 0 with ||Q dt||_inf / 2^s <= 0.5 (scaling)
  5. B     = Q * dt / 2^s                                              Q2.30
  6. T     = Taylor(exp(B)), degree 10, Horner form:
             T = I;  for k = 10..1:  T = I + (B T) / k                 Q2.30
  7. P     = T squared s times = exp(Q dt)                             Q2.30
"""

from __future__ import annotations

import json
import math

import numpy as np

from .config import ARTIFACTS_DIR, HARDWARE_DIR, MODEL_PATH, STATES
from .forecast import Forecaster

FX, FQ, FP = 16, 24, 30          # fractional bits: inputs/eta, intensities, matrices
ONE_P = 1 << FP
TAYLOR_DEGREE = 10
ETA_MIN, ETA_MAX = -10 << FX, 4 << FX
Z_MAX = 5 << FX
LOG2E = round(math.log2(math.e) * (1 << FX))
POW2_LUT = [round(2 ** (i / 64) * (1 << 29)) for i in range(65)]     # 2^(i/64), Q3.29
INV_K = [0] + [round((1 << FP) / k) for k in range(1, TAYLOR_DEGREE + 1)]

# transition index -> (from, to); must match model.json["ctmc_covariates"]["transitions"]
TRANSITIONS = [("CN", "MCI"), ("MCI", "CN"), ("MCI", "AD"), ("AD", "MCI"), ("CN", "AD")]
INT32_MIN, INT32_MAX = -(1 << 31), (1 << 31) - 1


def to_fixed(value: float, frac_bits: int) -> int:
    return int(round(value * (1 << frac_bits)))


class HardwareParams:
    """Model constants quantised exactly as they are stored in the RTL."""

    def __init__(self, model: dict):
        block = model["ctmc_covariates"]
        if [tuple(t) for t in block["transitions"]] != TRANSITIONS:
            raise ValueError("transition order in model.json does not match the hardware")
        self.covariates = block["covariates"]
        self.mean = [to_fixed(v, FX) for v in block["means"]]
        self.invstd = [to_fixed(1.0 / v, FX) for v in block["stds"]]
        self.alpha = [to_fixed(v, FX) for v in block["log_intensity_intercepts"]]
        self.beta = [[to_fixed(v, FX) for v in row] for row in block["log_intensity_slopes"]]
        self.medians = block["impute_medians"]
        for value in self.mean + self.invstd + self.alpha + sum(self.beta, []):
            assert INT32_MIN <= value <= INT32_MAX, "parameter does not fit in 32 bits"


def _exp_q824(eta: int) -> int:
    y = (eta * LOG2E) >> FX                 # eta * log2(e), Q16.16
    k = y >> FX                             # integer part (floor), -15..5
    f = y & 0xFFFF                          # fractional part, 16 bits
    idx, frac = f >> 10, f & 0x3FF
    lo, hi = POW2_LUT[idx], POW2_LUT[idx + 1]
    p = lo + (((hi - lo) * frac) >> 10)     # 2^(f/65536), Q3.29
    return p >> (5 - k)                     # * 2^k, Q3.29 -> Q8.24


def _matmul(X, Y):
    return [[sum(X[r][i] * Y[i][c] for i in range(3)) >> FP for c in range(3)] for r in range(3)]


def scaling_exponent(n_raw: int) -> int:
    """Smallest s >= 0 with n_raw <= 2^(s+14), i.e. ||B||_inf <= 0.5."""
    return max(0, (n_raw - 1).bit_length() - 14) if n_raw > 0 else 0


def ctmc_fixed(params: HardwareParams, x_fixed: list[int], dt_fixed: int):
    """One forecast. x_fixed: covariates in Q16.16; dt_fixed: horizon in years, Q16.16.

    Returns (P, info): P is the 3x3 transition matrix in Q2.30 (row = start state).
    """
    z = []
    for j, x in enumerate(x_fixed):
        v = ((x - params.mean[j]) * params.invstd[j]) >> FX
        z.append(max(-Z_MAX, min(Z_MAX, v)))

    q = []
    for t in range(len(TRANSITIONS)):
        acc = params.alpha[t] << FX
        for j in range(len(z)):
            acc += params.beta[t][j] * z[j]
        eta = max(ETA_MIN, min(ETA_MAX, acc >> FX))
        q.append(_exp_q824(eta))

    exit_rate = [q[0] + q[4], q[1] + q[2], q[3]]          # leaving CN, MCI, AD
    n_raw = (max(exit_rate) * dt_fixed) >> FQ              # Q16.16
    s = scaling_exponent(n_raw)

    b = [(qt * dt_fixed) >> (FX + FQ - FP + s) for qt in q]    # Q2.30
    B = [[0, b[0], b[4]],
         [b[1], 0, b[2]],
         [0, b[3], 0]]
    for r in range(3):
        B[r][r] = -sum(B[r])

    identity = [[ONE_P if r == c else 0 for c in range(3)] for r in range(3)]
    T = [row[:] for row in identity]
    for k in range(TAYLOR_DEGREE, 0, -1):
        M = _matmul(B, T)
        T = [[identity[r][c] + ((M[r][c] * INV_K[k]) >> FP) for c in range(3)] for r in range(3)]
    for _ in range(s):
        T = _matmul(T, T)
    return T, {"z": z, "q": q, "s": s, "B": B}


def inputs_to_fixed(params: HardwareParams, covariates: dict, months: float):
    """Driver side: impute missing values with training medians, convert to Q16.16."""
    x = []
    for name, median in zip(params.covariates, params.medians):
        value = covariates.get(name)
        x.append(to_fixed(median if value is None or value != value else value, FX))
    return x, to_fixed(months / 12.0, FX)


# ---- Verilog parameter file -------------------------------------------------

def _case_function(name, width_in, values, comment):
    lines = [f"// {comment}", f"function signed [31:0] {name};",
             f"    input [{width_in - 1}:0] i;", "    begin", "        case (i)"]
    for i, v in enumerate(values):
        lines.append(f"            {width_in}'d{i}: {name} = {'-' if v < 0 else ''}32'sd{abs(v)};")
    lines += [f"            default: {name} = 32'sd0;", "        endcase", "    end", "endfunction", ""]
    return "\n".join(lines)


def write_verilog_params(params: HardwareParams, model_version: str, path):
    D, T = len(params.covariates), len(TRANSITIONS)
    flat_beta = [params.beta[t][j] for t in range(T) for j in range(D)]
    parts = [
        "// Generated by `python -m alzmarkov.hardware` from artifacts/model.json. Do not edit.",
        f"// model version {model_version}",
        f"// covariates (index order): {', '.join(params.covariates)}",
        f"// transitions (index order): {', '.join(a + '->' + b for a, b in TRANSITIONS)}",
        "",
        f"localparam NCOV = {D};",
        f"localparam NTRANS = {T};",
        f"localparam TAYLOR_DEGREE = {TAYLOR_DEGREE};",
        f"localparam signed [31:0] LOG2E = 32'sd{LOG2E};",
        f"localparam [31:0] MODEL_ID = 32'h{model_version[:8]};   // first 32 bits of the model sha256",
        "",
        _case_function("p_mean", 4, params.mean, "covariate means, Q16.16"),
        _case_function("p_invstd", 4, params.invstd, "1 / covariate standard deviations, Q16.16"),
        _case_function("p_alpha", 3, params.alpha, "log-intensity intercepts, Q16.16"),
        _case_function("p_beta", 6, flat_beta, f"log-intensity slopes, Q16.16, index = t*{D} + j"),
        _case_function("p_pow2", 7, POW2_LUT, "2^(i/64), Q3.29"),
        _case_function("p_inv", 4, INV_K, "1/k, Q2.30"),
    ]
    path.write_text("\n".join(parts), encoding="utf-8")


# ---- golden vectors -----------------------------------------------------------

def test_profiles(forecaster: Forecaster, n_random: int = 200, seed: int = 0):
    """Covariate profiles spanning the training range, plus edge cases."""
    rng = np.random.default_rng(seed)
    d = forecaster.params["covariate_defaults"]
    ranges = {"AGE": (55, 95), "FEMALE": (0, 1), "PTEDUCAT": (6, 20), "APOE4": (0, 2),
              "MMSE": (15, 30), "CDRSB": (0, 10), "FAQ": (0, 25), "HIPPO_Z": (-4, 1.5)}
    profiles = [(dict(d), 12.0), (dict(d), 0.0), (dict(d), 120.0)]
    worst = {"AGE": 90, "FEMALE": 1, "PTEDUCAT": 8, "APOE4": 2, "MMSE": 15, "CDRSB": 10, "FAQ": 25, "HIPPO_Z": -4}
    best = {"AGE": 55, "FEMALE": 0, "PTEDUCAT": 20, "APOE4": 0, "MMSE": 30, "CDRSB": 0, "FAQ": 0, "HIPPO_Z": 1.5}
    profiles += [(worst, 120.0), (best, 120.0), (worst, 1.0), (best, 1.0)]
    for _ in range(n_random):
        c = {k: float(rng.uniform(*ranges[k])) for k in forecaster.covariates}
        c["FEMALE"], c["APOE4"] = float(rng.integers(0, 2)), float(rng.integers(0, 3))
        profiles.append((c, float(rng.choice([1, 6, 12, 24, 36, 60, 120]))))
    return profiles


def main():
    model = json.loads(MODEL_PATH.read_text())
    params = HardwareParams(model)
    forecaster = Forecaster(model)

    write_verilog_params(params, model["sha256"], HARDWARE_DIR / "rtl" / "ctmc_params.vh")

    lines, errors, scalings = [], [], []
    for covariates, months in test_profiles(forecaster):
        x, dt = inputs_to_fixed(params, covariates, months)
        P, info = ctmc_fixed(params, x, dt)
        reference = forecaster.adjusted(months, covariates, "ctmc")
        errors.append(np.abs(np.array(P) / ONE_P - reference).max())
        scalings.append(info["s"])
        words = x + [dt] + [P[r][c] for r in range(3) for c in range(3)]
        lines.append(" ".join(f"{w & 0xFFFFFFFF:08X}" for w in words))

    tb_dir = HARDWARE_DIR / "tb"
    (tb_dir / "golden_vectors.mem").write_text("\n".join(lines) + "\n")
    (tb_dir / "golden_count.vh").write_text(f"localparam N_VECTORS = {len(lines)};\n")

    report = {
        "model_version": model["sha256"],
        "vectors": len(lines),
        "max_abs_probability_error": float(np.max(errors)),
        "mean_abs_probability_error": float(np.mean(errors)),
        "scaling_exponent_max": int(max(scalings)),
        "formats": {"inputs": "Q16.16", "intensities": "Q8.24", "matrices": "Q2.30"},
    }
    ARTIFACTS_DIR.mkdir(exist_ok=True)
    (ARTIFACTS_DIR / "hardware_accuracy.json").write_text(json.dumps(report, indent=2))
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
