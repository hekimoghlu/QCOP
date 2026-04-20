"""
ocl.py – Observable Compression Layer (OCL).

Implements Section 2.4 of the QCOP paper.

The OCL maps the mitigated observable vector o ∈ R^M to a low-dimensional
representation z = g_φ(o) ∈ R^K  (K ≪ M).

The projection g_φ is trained jointly with the circuit parameters to:
  (a) preserve dimensions of o most informative for the task loss;
  (b) discard shot-noise-dominated components;
  (c) minimise the regulariser Ω_obs(θ, φ) from Eq. (3) of the paper.

NumPy implementation using online gradient descent on φ.
The architecture is a single trainable linear projection with a bias,
equivalent to a learned PCA adapted to the hybrid optimisation objective.
"""

from __future__ import annotations

import math
import numpy as np
from typing import Optional, List, Tuple


class ObservableCompressionLayer:
    """
    Trainable linear compression of the observable vector.

    Parameters
    ----------
    input_dim  : M – number of observables / expectation values
    output_dim : K – compressed dimension  (K ≪ M)
    lr         : learning rate for φ updates
    nu         : shot-variance penalty weight ν (paper Eq. 4)
    seed       : RNG seed for weight initialisation
    """

    def __init__(
        self,
        input_dim:  int,
        output_dim: int,
        lr:   float = 0.01,
        nu:   float = 0.05,
        seed: int   = 0,
    ) -> None:
        self.input_dim  = input_dim
        self.output_dim = output_dim
        self.lr         = lr
        self.nu         = nu

        rng = np.random.default_rng(seed)
        # Xavier / Glorot initialisation
        limit   = math.sqrt(6.0 / (input_dim + output_dim))
        self.W  = rng.uniform(-limit, limit, (output_dim, input_dim))   # (K, M)
        self.b  = np.zeros(output_dim)

        # Running statistics for shot-variance estimation
        self._obs_history: List[np.ndarray] = []
        self._grad_phi:    Optional[np.ndarray] = None

    def forward(self, obs: np.ndarray) -> np.ndarray:
        """
        z = W @ obs_normalised + b   with stable normalisation.

        The input is L2-normalised before projection so that the compressed
        representation is scale-invariant; the original scale is cached for
        accurate reconstruction.

        Parameters
        ----------
        obs : shape (M,) – mitigated observable vector

        Returns
        -------
        z : shape (K,) – compressed representation
        """
        obs = np.asarray(obs, dtype=float)
        if obs.shape[0] != self.input_dim:
            if obs.shape[0] < self.input_dim:
                obs = np.pad(obs, (0, self.input_dim - obs.shape[0]))
            else:
                obs = obs[:self.input_dim]

        # L2-normalise for numerical stability
        self._obs_scale = float(np.linalg.norm(obs)) + 1e-12
        obs_norm = obs / self._obs_scale
        self._last_obs = obs_norm

        z = self.W @ obs_norm + self.b
        self._obs_history.append(obs_norm.copy())
        if len(self._obs_history) > 100:
            self._obs_history.pop(0)
        return z

    def __call__(self, obs: np.ndarray) -> np.ndarray:
        return self.forward(obs)

    # ── loss / regulariser ───────────────────────────────────────────────────

    def compression_loss(
        self,
        obs: np.ndarray,
        classical_pred: np.ndarray,
    ) -> float:
        """
        Observable compression regulariser Ω_obs (first term of Eq. 3):
          (1/M) Σ_i (⟨O_i⟩_θ − g_φ(x_i))²

        Parameters
        ----------
        obs            : ⟨O⟩_θ vector, shape (M,)
        classical_pred : network prediction g_φ(x), shape (M,)  (here = W @ z)

        Returns
        -------
        float – compression reconstruction loss
        """
        obs = np.asarray(obs, dtype=float)[:self.input_dim]
        pred = np.asarray(classical_pred, dtype=float)[:self.input_dim]
        return float(np.mean((obs - pred) ** 2))

    def shot_variance_penalty(self, grads_theta: np.ndarray) -> float:
        """
        Shot-noise penalty R_shot(θ) from Eq. (4):
          Σ_k (∂⟨O⟩/∂θ_k)² σ²_shot(θ_k)

        σ²_shot(θ_k) is estimated from the variance of recent gradient values.
        """
        if len(self._obs_history) < 2:
            return 0.0
        obs_mat = np.stack(self._obs_history, axis=0)    # (N, M)
        sigma2  = np.var(obs_mat, axis=0)                # (M,)
        grads   = np.asarray(grads_theta, dtype=float)
        # Use first min(M, len(grads)) elements
        n       = min(len(sigma2), len(grads))
        return float(np.sum(grads[:n] ** 2 * sigma2[:n]))

    # ── gradient step on φ ───────────────────────────────────────────────────

    def update(
        self,
        loss_grad_z: np.ndarray,
        obs: Optional[np.ndarray] = None,
    ) -> None:
        """
        One SGD step on the projection parameters (W, b) with gradient clipping.

        Parameters
        ----------
        loss_grad_z : ∂L/∂z, shape (K,) – gradient of total loss w.r.t. z
        obs         : the *normalised* observable vector (from _last_obs)
        """
        if obs is None:
            obs = getattr(self, "_last_obs", np.zeros(self.input_dim))
        obs = np.asarray(obs, dtype=float)[:self.input_dim]
        g   = np.asarray(loss_grad_z, dtype=float)     # (K,)
        # Clip gradient to prevent divergence
        g_norm = float(np.linalg.norm(g))
        if g_norm > 1.0:
            g = g / g_norm
        dW  = np.outer(g, obs)   # (K, M)
        db  = g                  # (K,)
        self.W -= self.lr * dW
        self.b -= self.lr * db
        # Clip weights to prevent explosion
        self.W = np.clip(self.W, -10.0, 10.0)
        self.b = np.clip(self.b, -10.0, 10.0)

    # ── reconstruction for loss computation ──────────────────────────────────

    def reconstruct(self, z: np.ndarray) -> np.ndarray:
        """
        Pseudo-inverse reconstruction: ô_norm = W^T @ (z − b).
        Rescaled by cached obs_scale to return same units as original obs.
        """
        scale = getattr(self, "_obs_scale", 1.0)
        return self.W.T @ (z - self.b) * scale

    # ── Theorem 3 – Joint Observable Variance Bound ──────────────────────────

    @staticmethod
    def variance_bound(
        observable_norm: float,
        n_shots: int,
        p_dec_L: float,
        sigma2_eps_prime: float,
        obs_expectation_norm: float,
    ) -> float:
        """
        Theorem 3, Eq. (8):
          Var[⟨O⟩] ≤ ‖O‖² / N_shots × (1 + p^dec_L / (1 − 2 p^dec_L))
                    + σ²_ε' ‖⟨O⟩‖²

        Parameters
        ----------
        observable_norm      : ‖O‖² operator norm squared
        n_shots              : N_shots
        p_dec_L              : logical error rate after HSD decoding
        sigma2_eps_prime     : σ²_ε' residual calibration noise variance
        obs_expectation_norm : ‖⟨O⟩‖² norm of the expected value

        Returns
        -------
        float – upper bound on observable variance
        """
        if p_dec_L >= 0.5:
            return float("inf")
        shot_term   = observable_norm / n_shots * (
            1.0 + p_dec_L / (1.0 - 2.0 * p_dec_L)
        )
        calib_term  = sigma2_eps_prime * obs_expectation_norm
        return shot_term + calib_term

    @staticmethod
    def sample_complexity_ratio(
        p_mwpm_L: float,
        p_hsd_L:  float,
        sigma2_eps:        float,
        sigma2_eps_prime:  float,
        obs_norm2: float,
        delta2:    float,
    ) -> float:
        """
        Corollary 4, Eq. (9):
          N_baseline / N_QCOP ≥
            (1 + p^MWPM_L / (1−2p^MWPM_L) + σ²_ε ‖⟨O⟩‖² / δ²)
          / (1 + p^HSD_L  / (1−2p^HSD_L)  + σ²_ε' ‖⟨O⟩‖² / δ²)

        Returns shot-count ratio (> 1 means QCOP saves shots).
        """
        def _term(p, s2, obs2, d2):
            if p >= 0.5:
                return float("inf")
            return 1.0 + p / (1.0 - 2.0 * p) + s2 * obs2 / d2

        num = _term(p_mwpm_L, sigma2_eps,       obs_norm2, delta2)
        den = _term(p_hsd_L,  sigma2_eps_prime, obs_norm2, delta2)
        return num / den
