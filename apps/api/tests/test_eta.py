from app.services.eta import (
    CITY_CENTROIDS,
    canonical_city,
    city_centroid,
    eta_minutes,
    haversine_km,
    travel_minutes,
)


def test_haversine_known_distance():
    blr, bom = CITY_CENTROIDS["Bengaluru"], CITY_CENTROIDS["Mumbai"]
    km = haversine_km(*blr, *bom)
    assert 835 < km < 850  # about 845 km as the crow flies


def test_zero_distance_is_handoff_only():
    assert travel_minutes(12.97, 77.59, 12.97, 77.59) == 5


def test_travel_scales_with_distance():
    near = travel_minutes(12.97, 77.59, 12.98, 77.60)
    far = travel_minutes(12.97, 77.59, 13.10, 77.70)
    assert 5 < near < far


def test_eta_is_prep_plus_travel():
    assert eta_minutes(15, 12) == 27


def test_city_aliases():
    assert canonical_city("Bangalore") == "Bengaluru"
    assert canonical_city(" madras ") == "Chennai"
    assert canonical_city("Atlantis") is None
    assert city_centroid("Atlantis") is None
    assert city_centroid("Pune") == CITY_CENTROIDS["Pune"]
