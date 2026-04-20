"""
QCOP – A Unified Framework for Calibration, Decoding, and
Resource-Aware Processing in Hybrid Quantum-Classical Machine Learning.

Implements the three-module pipeline from the QCOP paper (Akbarli, 2026):
  • SpectralCalibrationEngine  (SCE)
  • HierarchicalSyndromeDecoder (HSD)
  • ObservableCompressionLayer  (OCL)
  • StaticCircuitAnalyser       (SCA)
  • HybridLoss
  • QCOPBackend (qsdkpy-based quantum backend)

All quantum simulation is performed with qsdkpy (OriginQ QPanda3).
"""

from .backend import QCOPBackend
from .sce import SpectralCalibrationEngine
from .hsd import HierarchicalSyndromeDecoder
from .ocl import ObservableCompressionLayer
from .sca import StaticCircuitAnalyser
from .hybrid_loss import HybridLoss
from .noise_models import build_noise_model, SUPERCONDUCTING, TRAPPED_ION, PHOTONIC

__all__ = [
    "QCOPBackend",
    "SpectralCalibrationEngine",
    "HierarchicalSyndromeDecoder",
    "ObservableCompressionLayer",
    "StaticCircuitAnalyser",
    "HybridLoss",
    "build_noise_model",
    "SUPERCONDUCTING",
    "TRAPPED_ION",
    "PHOTONIC",
]
