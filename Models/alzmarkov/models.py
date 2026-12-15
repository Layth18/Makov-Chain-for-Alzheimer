"""Transition models for the CN -> MCI -> AD continuum.

Every model is fitted on transition pairs (see `alzmarkov.data.build_pairs`) and
returns, for each pair, the probability of each next state in `STATES` order.

  PersistenceModel   "the next diagnosis equals the current one": the floor any
                     model must beat, because ~91% of ADNI visit pairs keep their state.
  EmpiricalDTMC      the counted 3x3 matrix used during the internship. It ignores
                     how long apart the two visits are.
  MarkovCTMC         continuous-time Markov chain: P(dt) = expm(Q * dt). It handles the
                     irregular 6-120 month gaps between ADNI visits. With covariates,
                     each transition intensity is q_rs(x) = exp(a_rs + b_rs . x).
  LogisticTransition multinomial logistic regression on the start state, the gap and
                     the covariates (the internship's predictor, minus the data leaks).
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from scipy.optimize import minimize
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

K = 3  # number of states: CN, MCI, AD

# Transitions a CTMC may make in one jump. The backward ones (MCI->CN, AD->MCI)
# are needed because ADNI diagnoses do sometimes revert between visits.
CTMC_TRANSITIONS = [(0, 1), (1, 0), (1, 2), (2, 1), (0, 2)]


def expm_batch(A: np.ndarray) -> np.ndarray:
    """Matrix exponential of a stack of small matrices, shape (N, n, n).

    Scaling and squaring with a degree-12 Taylor series: each matrix is divided
    by 2^s so its 1-norm is <= 0.5 (series error < 1e-15), then squared s times.
    About 10x faster than scipy.linalg.expm on stacks of 3x3 / 6x6 matrices.
    """
    norms = np.abs(A).sum(axis=-2).max(axis=-1)
    s = np.ceil(np.log2(np.maximum(norms, 1e-300) / 0.5)).clip(0, 64).astype(int)
    A = A / np.ldexp(1.0, s)[:, None, None]
    E = np.broadcast_to(np.eye(A.shape[-1]), A.shape).copy()
    term = E.copy()
    for k in range(1, 13):
        term = term @ A / k
        E += term
    for i in range(int(s.max(initial=0))):
        idx = np.nonzero(s > i)[0]
        E[idx] = E[idx] @ E[idx]
    return E


def _years(pairs: pd.DataFrame) -> np.ndarray:
    return pairs["DELTA_MONTHS"].to_numpy(dtype=float) / 12.0


class _CovariatePrep:
    """Median imputation + standardisation, with statistics learned on training rows only."""

    def __init__(self, columns):
        self.columns = list(columns)

    def fit(self, pairs):
        X = pairs[self.columns].to_numpy(dtype=float)
        self.median_ = np.nanmedian(X, axis=0)
        X = np.where(np.isnan(X), self.median_, X)
        self.mean_ = X.mean(axis=0)
        self.std_ = X.std(axis=0)
        self.std_[self.std_ == 0] = 1.0
        return self

    def transform(self, pairs):
        X = pairs[self.columns].to_numpy(dtype=float)
        X = np.where(np.isnan(X), self.median_, X)
        return (X - self.mean_) / self.std_


class PersistenceModel:
    name = "Persistence (next = current)"

    def __init__(self, stay_probability=0.99):
        self.stay = stay_probability

    def fit(self, pairs):
        return self

    def predict_proba(self, pairs):
        P = np.full((len(pairs), K), (1 - self.stay) / (K - 1))
        P[np.arange(len(pairs)), pairs["FROM"].to_numpy()] = self.stay
        return P


class EmpiricalDTMC:
    name = "Empirical DTMC (internship baseline)"

    def fit(self, pairs):
        counts = np.zeros((K, K))
        np.add.at(counts, (pairs["FROM"].to_numpy(), pairs["TO"].to_numpy()), 1)
        counts += 0.5  # Jeffreys-style smoothing so no transition gets probability 0
        self.matrix_ = counts / counts.sum(axis=1, keepdims=True)
        return self

    def predict_proba(self, pairs):
        return self.matrix_[pairs["FROM"].to_numpy()]


class MarkovCTMC:
    """Continuous-time Markov chain fitted by maximum likelihood on panel data.

    The likelihood of a pair (r -> s after dt years) is expm(Q(x) dt)[r, s]. The
    gradient uses the Frechet derivative of expm, computed with the block-matrix
    identity expm([[A, E], [0, A]]) = [[expm(A), L(A, E)], [0, expm(A)]].
    """

    def __init__(self, covariates=(), l2=1e-2):
        self.covariates = list(covariates)
        self.l2 = l2
        self.name = "Markov CTMC" + (f" + {len(self.covariates)} covariates" if self.covariates else "")

    # ---- parameter handling --------------------------------------------
    def _unpack(self, theta):
        T, D = len(CTMC_TRANSITIONS), len(self.covariates)
        alpha = theta[:T]
        beta = theta[T:].reshape(T, D) if D else np.zeros((T, 0))
        return alpha, beta

    def _intensities(self, theta, X):
        alpha, beta = self._unpack(theta)
        # Capped at e^4 ~ 55 transitions/year: far above anything plausible, and it
        # keeps expm() from overflowing while the optimiser explores.
        return np.exp(np.minimum(alpha[None, :] + X @ beta.T, 4.0))   # (N, T)

    @staticmethod
    def _generator(q):
        N = q.shape[0]
        Q = np.zeros((N, K, K))
        for t, (r, s) in enumerate(CTMC_TRANSITIONS):
            Q[:, r, s] += q[:, t]
            Q[:, r, r] -= q[:, t]
        return Q

    def _objective(self, theta, X, dt, frm, to):
        N, T = len(dt), len(CTMC_TRANSITIONS)
        q = self._intensities(theta, X)
        A = self._generator(q) * dt[:, None, None]
        P = expm_batch(A)
        p = np.clip(P[np.arange(N), frm, to], 1e-12, None)
        nll = -np.log(p).sum() + self.l2 * np.sum(theta[T:] ** 2)

        # d log p / d alpha_t for each pair, via one block expm per transition
        dlog_dalpha = np.empty((N, T))
        block = np.zeros((N, 2 * K, 2 * K))
        block[:, :K, :K] = A
        block[:, K:, K:] = A
        for t, (r, s) in enumerate(CTMC_TRANSITIONS):
            E = np.zeros((N, K, K))
            E[:, r, s] = q[:, t] * dt
            E[:, r, r] = -q[:, t] * dt
            block[:, :K, K:] = E
            L = expm_batch(block)[:, :K, K:]
            dlog_dalpha[:, t] = L[np.arange(N), frm, to] / p
        grad_alpha = -dlog_dalpha.sum(axis=0)
        grad_beta = -(dlog_dalpha.T @ X) + 2 * self.l2 * self._unpack(theta)[1]
        return nll, np.concatenate([grad_alpha, grad_beta.ravel()])

    # ---- public API ----------------------------------------------------
    def fit(self, pairs):
        self.prep_ = _CovariatePrep(self.covariates).fit(pairs) if self.covariates else None
        X = self._design(pairs)
        T, D = len(CTMC_TRANSITIONS), len(self.covariates)
        theta0 = np.concatenate([np.log(np.full(T, 0.1)), np.zeros(T * D)])
        bounds = [(-12.0, 3.0)] * T + [(-3.0, 3.0)] * (T * D)
        res = minimize(
            self._objective, theta0,
            args=(X, _years(pairs), pairs["FROM"].to_numpy(), pairs["TO"].to_numpy()),
            jac=True, method="L-BFGS-B", bounds=bounds, options={"maxiter": 2000},
        )
        self.theta_ = res.x
        self.converged_ = bool(res.success)
        return self

    def generator(self, pairs=None):
        """Q for each pair, or the baseline Q (all covariates at their training mean)."""
        X = np.zeros((1, len(self.covariates))) if pairs is None else self._design(pairs)
        return self._generator(self._intensities(self.theta_, X))

    def _design(self, pairs):
        if not self.prep_:
            return np.zeros((len(pairs), 0))
        # standardised covariates, clipped so one extreme value cannot dominate a hazard
        return np.clip(self.prep_.transform(pairs), -5, 5)

    def predict_proba(self, pairs):
        P = expm_batch(self.generator(pairs) * _years(pairs)[:, None, None])
        return P[np.arange(len(pairs)), pairs["FROM"].to_numpy()]


class LogisticTransition:
    """Multinomial logistic regression over next states.

    Features: one-hot start state, gap in years, start-state x gap interactions
    (so the chance of changing state can grow with time differently from each
    state) and the clinical covariates.
    """

    def __init__(self, covariates=(), interactions=True, C=1.0, name=None):
        self.covariates = list(covariates)
        self.interactions = interactions
        self.C = C
        self.name = name or f"Logistic regression + {len(self.covariates)} covariates"

    def features(self, pairs):
        frm = pairs["FROM"].to_numpy()
        onehot = np.eye(K)[frm]
        years = _years(pairs)[:, None]
        cols = [onehot, years]
        if self.interactions:
            cols.append(onehot[:, :2] * years)      # CN x gap, MCI x gap
        cols.append(pairs[self.covariates].to_numpy(dtype=float))
        return np.hstack(cols)

    def feature_names(self):
        names = ["FROM_CN", "FROM_MCI", "FROM_AD", "DELTA_YEARS"]
        if self.interactions:
            names += ["FROM_CN_x_DELTA_YEARS", "FROM_MCI_x_DELTA_YEARS"]
        return names + self.covariates

    def fit(self, pairs):
        self.pipeline_ = make_pipeline(
            SimpleImputer(strategy="median"),
            StandardScaler(),
            LogisticRegression(C=self.C, max_iter=5000),
        )
        self.pipeline_.fit(self.features(pairs), pairs["TO"].to_numpy())
        return self

    def predict_proba(self, pairs):
        proba = self.pipeline_.predict_proba(self.features(pairs))
        out = np.zeros((len(pairs), K))
        out[:, self.pipeline_.classes_] = proba
        return out

    def raw_feature_parameters(self):
        """Weights and biases that act on *unscaled* features.

        The scaler is folded into the linear layer (w' = w / sd, b' = b - sum(w mu / sd)),
        so hardware can take clinical values as they are, after median imputation.
        """
        imputer, scaler, lr = self.pipeline_.named_steps.values()
        W = lr.coef_ / scaler.scale_[None, :]
        b = lr.intercept_ - (lr.coef_ * (scaler.mean_ / scaler.scale_)[None, :]).sum(axis=1)
        order = np.argsort(lr.classes_)                       # rows in STATES order
        return {
            "weights": W[order],
            "biases": b[order],
            "impute_medians": imputer.statistics_,
        }
