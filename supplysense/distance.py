"""Offline distance approximation. Results are estimates, never presented as road distances."""
import numpy as np

METHOD = "haversine_x_road_factor_ESTIMATE"


def estimate_km(lat1, lon1, lat2, lon2, road_factor: float = 1.3):
    """Great-circle distance times a road winding factor."""
    a1, o1, a2, o2 = (np.radians(np.asarray(x, dtype=float)) for x in (lat1, lon1, lat2, lon2))
    h = np.sin((a2 - a1) / 2) ** 2 + np.cos(a1) * np.cos(a2) * np.sin((o2 - o1) / 2) ** 2
    return 2 * 6371.0088 * np.arcsin(np.sqrt(h)) * road_factor
