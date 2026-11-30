"""Score tactile rhythm and drift using robust scaling and PCA reconstruction."""
import numpy as np
from sklearn.decomposition import PCA
from sklearn.preprocessing import RobustScaler

from core.errors import DomainError
from domain.calibration import FEATURES


def summarize(contacts):
    dwell = [touch["dwell_ms"] for touch in contacts]
    return [
        float(np.median(dwell)),
        float(np.quantile([touch["drift_mm"] for touch in contacts], .90)),
        float(np.mean([touch["retries"] for touch in contacts])),
        max(dwell) - min(dwell),
    ]


def measure(contacts, references):
    source = np.array([[row[key] for key in FEATURES] for row in references])
    scaler = RobustScaler().fit(source)
    normalized = scaler.transform(source)
    if np.linalg.matrix_rank(normalized) < 2:
        raise DomainError(409, "Reference traces need independent tactile variation")
    model = PCA(n_components=2, svd_solver="full").fit(normalized)
    mapped = model.transform(normalized)
    scale = np.maximum(np.sqrt(model.explained_variance_), .05)

    def diagnostics(raw, projected):
        reconstruction = model.inverse_transform(projected)
        drift = np.linalg.norm(raw - reconstruction, axis=1)
        radius = np.linalg.norm(projected / scale, axis=1)
        return drift, radius

    errors, radii = diagnostics(normalized, mapped)
    limits = [max(float(np.quantile(limits, .95) * 1.25), .35) for limits in (errors, radii)]
    current = scaler.transform([summarize(contacts)])
    projection = model.transform(current)
    errors, radii = diagnostics(current, projection)
    error, radius = float(errors[0]), float(radii[0])
    return {"coordinates": projection[0].tolist(), "error": error, "radius": radius, "limits": limits,
            "explained_variance": model.explained_variance_ratio_.tolist(),
            "within_reference": error <= limits[0] and radius <= limits[1]}
