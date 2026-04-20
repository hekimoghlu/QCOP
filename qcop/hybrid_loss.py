"""
hybrid_loss.py – Hybrid Loss Function  L_hyb(θ, φ).

Implements Equations (2)–(4) from the QCOP paper (Section 2.6):

  L_hyb(θ, φ) = α L_Q(θ) + (1−α) L_C(φ) + μ Ω_obs(θ, φ)

where:
  L_Q(θ)         = quantum task loss (VQE energy or classification cross-entropy)
  L_C(φ)         = classical network reconstruction loss
  Ω_obs(θ, φ)   = observable compression regulariser  (Eq. 3)
                  = (1/M) Σ (⟨O_i⟩ − g_φ(x_i))²  +  ν R_shot(θ)
  R_shot(θ)      = Σ_k (∂⟨O⟩/∂θ_k)² σ²_shot(θ_k)    (Eq. 4)
"""

from __future__ import annotations

import numpy as np
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple


@dataclass
class LossComponents:
    """Breakdown of the hybrid loss into its constituent terms."""
    total:       float = 0.0
    quantum:     float = 0.0   # α L_Q
    classical:   float = 0.0   # (1−α) L_C
    obs_reg:     float = 0.0   # μ Ω_obs
    shot_pen:    float = 0.0   # ν R_shot (inside Ω_obs)

    def __str__(self) -> str:
        return (
            f"L_hyb={self.total:.6f}  "
            f"[LQ={self.quantum:.6f}  "
            f"LC={self.classical:.6f}  "
            f"Ωobs={self.obs_reg:.6f}  "
            f"Rshot={self.shot_pen:.6f}]"
        )


class HybridLoss:
    """
    Evaluates and records the hybrid loss L_hyb(θ, φ).

    Parameters
    ----------
    alpha : float
        Balance between quantum and classical loss (0 < α < 1).
        Default 0.6 (all experiments in the paper).
    mu    : float
        Observable-compression regularisation weight μ.
        Default 0.1.
    nu    : float
        Shot-variance penalty weight ν (inside Ω_obs).
        Default 0.05.
    """

    def __init__(
        self,
        alpha: float = 0.6,
        mu:    float = 0.1,
        nu:    float = 0.05,
    ) -> None:
        if not 0.0 < alpha < 1.0:
            raise ValueError(f"alpha must be in (0,1), got {alpha}")
        self.alpha = alpha
        self.mu    = mu
        self.nu    = nu
        self._history: List[LossComponents] = []

    # ── main evaluation ────────────────────────────────────────────────────

    def __call__(
        self,
        energy:        float,
        z:             np.ndarray,
        labels:        Optional[np.ndarray] = None,
        obs_vec:       Optional[np.ndarray] = None,
        classical_pred: Optional[np.ndarray] = None,
        grads_theta:   Optional[np.ndarray] = None,
        ocl=None,
    ) -> LossComponents:
        """
        Compute L_hyb(θ, φ) given all required quantities.

        Parameters
        ----------
        energy        : ⟨H⟩_θ – VQE energy (or task-specific quantum loss)
        z             : compressed observable vector g_φ(o), shape (K,)
        labels        : target labels for classification tasks (optional;
                        if None, quantum loss = energy directly)
        obs_vec       : ⟨O⟩_θ observable vector for Ω_obs (optional)
        classical_pred: g_φ reconstruction for Ω_obs (optional)
        grads_theta   : ∂⟨O⟩/∂θ for R_shot (optional)
        ocl           : ObservableCompressionLayer instance (for penalties)

        Returns
        -------
        LossComponents
        """
        # ── L_Q : quantum task loss ──────────────────────────────────────
        L_Q = float(energy)

        # ── L_C : classical loss ─────────────────────────────────────────
        if labels is not None and z is not None:
            # Binary or multi-class cross-entropy on compressed representation
            L_C = float(self._cross_entropy(z, labels))
        else:
            # For VQE / regression: use reconstruction MSE as L_C
            if classical_pred is not None and obs_vec is not None:
                ov = np.asarray(obs_vec, dtype=float)
                cp = np.asarray(classical_pred, dtype=float)
                n  = min(len(ov), len(cp))
                L_C = float(np.mean((ov[:n] - cp[:n]) ** 2))
            else:
                L_C = 0.0

        # ── Ω_obs : observable compression regulariser ───────────────────
        omega = 0.0
        r_shot = 0.0

        if ocl is not None and obs_vec is not None:
            ov  = np.asarray(obs_vec, dtype=float)
            # Reconstruct from z for comparison
            z_arr  = np.asarray(z, dtype=float)
            recon  = ocl.reconstruct(z_arr)
            n      = min(len(ov), len(recon))
            omega  = float(np.mean((ov[:n] - recon[:n]) ** 2))

            if grads_theta is not None:
                r_shot = ocl.shot_variance_penalty(grads_theta)
                omega  += self.nu * r_shot

        # ── total loss ───────────────────────────────────────────────────
        total = (
            self.alpha * L_Q
            + (1.0 - self.alpha) * L_C
            + self.mu  * omega
        )

        comp = LossComponents(
            total     = total,
            quantum   = self.alpha * L_Q,
            classical = (1.0 - self.alpha) * L_C,
            obs_reg   = self.mu * omega,
            shot_pen  = self.nu * r_shot,
        )
        self._history.append(comp)
        return comp

    # ── utilities ─────────────────────────────────────────────────────────

    @staticmethod
    def _cross_entropy(z: np.ndarray, labels: np.ndarray) -> float:
        """
        Binary cross-entropy between compressed logits z and labels.
        For multi-class: treats z as class logits.
        """
        z   = np.asarray(z, dtype=float)
        lbl = np.asarray(labels, dtype=float)
        if z.ndim == 0:
            # Scalar case
            p   = 1.0 / (1.0 + np.exp(-float(z)))
            y   = float(lbl.mean())
            eps = 1e-9
            return -(y * np.log(p + eps) + (1 - y) * np.log(1 - p + eps))
        # Multi-dim: softmax cross-entropy or mean binary CE
        probs = 1.0 / (1.0 + np.exp(-z))   # element-wise sigmoid
        n     = min(len(lbl), len(probs))
        eps   = 1e-9
        return float(
            -np.mean(
                lbl[:n] * np.log(probs[:n] + eps)
                + (1.0 - lbl[:n]) * np.log(1.0 - probs[:n] + eps)
            )
        )

    @property
    def history(self) -> List[LossComponents]:
        """All recorded loss breakdowns."""
        return self._history

    def total_history(self) -> np.ndarray:
        """Total loss values as a 1-D array."""
        return np.array([c.total for c in self._history])

    def item(self) -> float:
        """Most recent total loss value."""
        return self._history[-1].total if self._history else float("nan")

    def reset(self) -> None:
        """Clear loss history."""
        self._history.clear()
