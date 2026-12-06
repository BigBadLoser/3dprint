"""Name-based classification on part names and paths taken from real toolhead CAD."""
import numpy as np
import pytest

from tfea.cad import Part, _clean
from tfea.classify import classify, part_mass_g
from tfea.pipeline import resolve_variants


def part(pid, path, name, size, volume=None):
    size = np.array(size, dtype=float)
    return Part(id=pid, name=name, path=["Root Toolhead Assembly", *path], shape=None, n_solids=1,
                volume=float(volume if volume is not None else size.prod() * 0.5),
                com=size / 2, inertia=np.eye(3), bbox=np.array([np.zeros(3), size]),
                verts=np.zeros((0, 3)), tris=np.zeros((0, 3), dtype=int))


def role(*a, **k):
    r = classify(part(0, *a, **k))
    return r.role, r.kind


def test_instance_suffixes_are_dropped():
    assert _clean("M3x8 SHCS:3") == "M3x8 SHCS"
    assert _clean("Faceplate <1>") == "Faceplate"
    assert _clean("HF (2) (1)") == "HF"
    assert _clean("P6 Assembly (RevC)") == "P6 Assembly (RevC)"


def test_rail_block_inside_a_named_assembly():
    assert role(["X-Carriage_and_Rail", "MGN12 rail", "MGN12H"], "PRODUCT_NAME_1", (27, 45, 10)) == ("carriage", "rail block")
    assert role(["MGN12H Carriage and Hardware", "MGN12 X-Rail Assembly"], "MGN12H Carriage", (27, 45, 10)) == ("carriage", "rail block")


def test_group_named_after_the_block_does_not_swallow_its_neighbours():
    grp = ["MGN12H Carriage and Hardware"]
    assert role(grp, "Xol Carriage MGN12H - Arch-clips", (60, 40, 30), volume=19500) == ("mesh", "printed part")
    assert role(grp, "M3x8 SHCS", (5.5, 5.5, 11), volume=110)[0] == "fastener"
    assert role(grp + ["MGN12 X-Rail Assembly"], "MGN12 rail", (370, 12, 8))[0] == "ground"


def test_printed_parts_named_after_what_they_hold_stay_structural():
    mounts = ["Toolhead Assembly", "Hotend Mounts Assembly", "Hotend Mount Assembly - Dragon UHF"]
    assert role(mounts, "Xol_HE_Mount-DragonUHF_Fan", (50, 40, 60), volume=28700)[0] == "mesh"
    assert role(mounts, "Dragon UHF", (22, 22, 70), volume=11900) == ("rigid", "hotend")
    assert role(["sherpa_mini"], "housing_rear_nema14", (52, 7, 38), volume=2560)[0] == "mesh"
    assert role(["sherpa_mini"], "NEMA14_10t", (52, 24, 37), volume=18000) == ("rigid", "motor")
    assert role([], "adxl_mount_generic", (20, 20, 10), volume=5000)[0] == "mesh"


def test_fan_split_into_two_cad_parts_is_not_counted_twice():
    housing = part(1, ["Fans and Faceplate"], "4010 Blower Housing", (40, 40, 10), volume=2900)
    rotor = part(2, ["Fans and Faceplate"], "4010 Blower Fan", (30, 30, 8), volume=2300)
    total = sum(part_mass_g(p, classify(p), p.volume) for p in (housing, rotor))
    assert 8 < total < 14


def test_smaller_alternate_is_ignored_as_a_whole():
    parts = [
        part(0, ["Standard", "Rail"], "MGN12H Carriage", (27, 45, 10)),
        part(1, ["Standard"], "carriage_body", (60, 40, 30), volume=20000),
        part(2, ["Standard"], "M3x8 SHCS", (5.5, 5.5, 11), volume=110),
        part(3, ["Probe option"], "probe_carriage", (60, 40, 30), volume=20000),
        part(4, ["Probe option"], "M3x8 SHCS", (5.5, 5.5, 11), volume=110),
        part(5, ["Probe option"], "M3x8 SHCS", (5.5, 5.5, 11), volume=110),
        part(6, ["Probe option"], "M3x8 SHCS", (5.5, 5.5, 11), volume=110),
    ]
    roles = {p.id: classify(p) for p in parts}
    variants = resolve_variants(parts, roles, [(1, 3)])
    # the probe option has more parts, but the standard one carries the rail block
    assert variants == [{"kept": "Standard", "kept_ids": [0, 1, 2], "dropped": "Probe option", "dropped_ids": [3, 4, 5, 6]}]
    assert all(roles[i].role == "ignore" for i in (3, 4, 5, 6))
    assert roles[1].role == "mesh" and roles[0].role == "carriage"


def test_hardware_away_from_the_toolhead_is_frame():
    from tfea.pipeline import auto_setup
    block = part(0, ["Rail"], "MGN12H Carriage", (27, 45, 10))
    near = part(1, [], "M3x8 SHCS", (5.5, 5.5, 11), volume=110)
    far = part(2, [], "M3x8 SHCS", (5.5, 5.5, 11), volume=110)
    far.bbox = far.bbox + np.array([150.0, 0, 0])
    roles = auto_setup([block, near, far])["roles"]
    assert roles["1"]["role"] == "fastener" and roles["2"]["role"] == "ground"


def test_printhead_named_after_its_hotend_is_printed():
    sb = ["Stealthburner", "Stealthburner_Printhead_Rapido"]
    assert role(sb, "SBRapido TH Front", (71, 27, 59), volume=40000)[0] == "mesh"
    assert role(sb, "SBRapido TH Rear CW2", (58, 26, 60), volume=11100)[0] == "mesh"
    assert role(["Stealthburner", "SB Face - KNOMI + Nozzle Cam"], "SB Face", (65, 32, 128), volume=39000)[0] == "mesh"
    assert role(["Stealthburner"], "Rapido Hotend HF", (37, 23, 54), volume=11200) == ("rigid", "hotend")
    assert role(["Stealthburner", "BIGTREETECH EBB SB2240 CAN V1.0"], "Board", (54, 1, 50), volume=4000) == ("mass", "electronics")


def test_mcmaster_numbers_are_screws_and_a_probe_is_weight():
    assert role([], "91292A115", (6, 6, 19), volume=170) == ("fastener", "screw")
    assert role([], "92125A126", (6, 6, 6), volume=60) == ("fastener", "screw")
    assert role([], "57155K549", (12, 12, 5), volume=220)[0] == "mass"          # a bearing
    probe = ["chariot_assembly", "Hardware", "Probes", "Beacon_RevH_Assm_Normal v1", "Beacon Module"]
    assert role(probe, "BeaconG_LP001", (18, 19, 20), volume=5020) == ("mass", "probe")
    assert role(["chariot_assembly", "Printed_Parts", "Probe_Mounts"], "[a]_probe_mount_eddy_current",
                (52, 19, 15), volume=5520)[0] == "mesh"


def test_belts_hold_the_toolhead_at_its_clamps():
    from types import SimpleNamespace

    from tfea.classify import Role
    from tfea.pipeline import find_belt_point
    frame = SimpleNamespace(origin=np.array([0.0, 40.0, 50.0]), axis=np.array([1.0, 0.0, 0.0]))
    a = part(0, [], "[a]_belt_clip", (10, 6, 8))
    a.bbox = np.array([[-20.0, 30.0, 54.0], [-10.0, 36.0, 62.0]])
    b = part(1, [], "[a]_belt_clip", (10, 6, 8))
    b.bbox = np.array([[12.0, 30.0, 54.0], [22.0, 36.0, 62.0]])
    c = part(2, [], "shroud", (60, 30, 90))
    roles = {i: Role("mesh") for i in range(3)}
    assert find_belt_point([a, b, c], roles, frame) == pytest.approx([0.0, 33.0, 58.0])   # level with the rail block along X
    assert find_belt_point([c], roles, frame) is None
