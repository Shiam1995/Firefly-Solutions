"""Step 15: drone platform catalogue + per-area fleet sizing
   -> web/data/drones.json and web/data/areas.json

Answers one question per area: if I put a hub here and fly daily, what would it
take, and what would it cost, to give the land that firefighters cannot reach
quickly a look from the air every day?

EVERY number is tagged. `src` is a published figure with its source; `assumed`
is a modelling assumption stated in the open so it can be argued with. Where a
manufacturer does not publish a price, capex is null and a clearly-labelled
estimate is used for the sizing instead - flagged in the output.
"""
import json, math
from config import OUT, CACHE

# ---------------------------------------------------------------- assumptions
A = {
    "daylight_hours_per_day": 10.0,       # UK annual average usable window
    "turnaround_min_electric": 15.0,      # battery swap + preflight
    "turnaround_min_fuel": 45.0,          # refuel + checks on a heavy airframe
    "reserve_fraction": 0.20,             # endurance held back as reserve
    "detect_agl_m": 120.0,                # UK standard-permission height limit
    "detect_hfov_deg": 45.0,              # wide thermal/EO horizontal field of view
    "sidelap": 0.20,                      # overlap between sweep lines
    "operator_salary_gbp": 35000.0,
    "employer_overhead": 0.25,
    "operators_per_hub_vlos": 2.0,        # observer + pilot, today's rules
    "operators_per_hub_bvlos": 1.0,       # one operator, several aircraft, post-2027
    "aircraft_per_operator_bvlos": 4.0,
    "maintenance_pct_of_capex": 0.12,     # per year
    "insurance_gbp_per_aircraft": 2500.0,
    "data_comms_gbp_per_hub": 6000.0,     # connectivity, storage, mission software
    "usd_gbp": 0.78, "eur_gbp": 0.84,
}

# ------------------------------------------------------------------ platforms
# endurance_min / cruise_kmh / link_km : published unless marked assumed
P = [
  {
    "id": "dji_m30t", "name": "DJI Matrice 30T", "class": "multirotor",
    "endurance_min": 41, "cruise_kmh": 54, "link_km": 15, "fuel": "battery",
    "capex_gbp": 13500, "capex_public": True,
    "watch": True, "watch_range_km": 8,
    "notes": "Compact public-safety multirotor with thermal + 200x zoom. Already in service "
             "with several UK fire and rescue services, so no new type approval needed.",
    "src": {"endurance_min": "DJI (41 min, no payload wind-still)",
            "cruise_kmh": "assumed patrol speed, 15 m/s (max 23 m/s)",
            "link_km": "DJI OcuSync 3 Enterprise, 15 km",
            "capex_gbp": "typical UK dealer price for M30T + Enterprise care"},
  },
  {
    "id": "dji_m400", "name": "DJI Matrice 400", "class": "multirotor",
    "endurance_min": 59, "cruise_kmh": 36, "link_km": 40, "fuel": "battery",
    "capex_gbp": round(25000 * A["usd_gbp"]), "capex_public": True,
    "watch": True, "watch_range_km": 12,
    "notes": "Flagship enterprise multirotor: 59 min, 6 kg payload, 40 km video link. "
             "Body alone is $10,450; a working public-safety fit-out with H30T payload, "
             "batteries and controller is nearer $25,000.",
    "src": {"endurance_min": "DJI, 59 min at 10 m/s with H30T",
            "cruise_kmh": "DJI endurance test condition, 10 m/s",
            "link_km": "DJI O4 Enterprise Enhanced, 40 km",
            "capex_gbp": "$10,450 body (DJI) + payload/batteries/GCS, est. $25,000 system"},
  },
  {
    "id": "elistair_orion2", "name": "Elistair Orion 2 (tethered)", "class": "tethered",
    "endurance_min": 3000, "cruise_kmh": 0, "link_km": 0.1, "fuel": "mains",
    "capex_gbp": None, "capex_est_gbp": 120000, "capex_public": False,
    "watch": True, "watch_range_km": 10, "static": True,
    "notes": "Stays up for 50 hours on a 100 m tether. It cannot patrol - it watches one "
             "spot - but it is the option that is unambiguously legal to fly today, so it "
             "is the honest 'what could we do this summer' comparison.",
    "src": {"endurance_min": "Elistair, 50 h continuous flight test",
            "link_km": "100 m Kevlar micro-tether",
            "capex_est_gbp": "not published; estimate for a tethered ISR system + GCS"},
  },
  {
    "id": "ebee_x", "name": "senseFly eBee X", "class": "fixed-wing",
    "endurance_min": 90, "cruise_kmh": 80, "link_km": 8, "fuel": "battery",
    "capex_gbp": None, "capex_est_gbp": 28000, "capex_public": False,
    "ha_per_flight": 500,
    "notes": "Hand-launched fixed-wing mapper. 500 ha per flight at survey resolution.",
    "src": {"endurance_min": "senseFly, 90 min with endurance battery",
            "ha_per_flight": "senseFly, 500 ha (1,235 acres) max coverage per flight",
            "cruise_kmh": "assumed mid-range cruise (40-110 km/h envelope)",
            "capex_est_gbp": "not published; typical dealer range $25-35k"},
  },
  {
    "id": "ebee_vision", "name": "senseFly eBee VISION", "class": "fixed-wing",
    "endurance_min": 90, "cruise_kmh": 80, "link_km": 20, "fuel": "battery",
    "capex_gbp": round(58600 * A["usd_gbp"]), "capex_public": True,
    "watch": True, "watch_range_km": 15,
    "notes": "ISR variant of the eBee: EO/IR payload, 32x optical zoom plus calibrated "
             "thermal, 20 km encrypted link. Built to spot and identify at standoff "
             "distance rather than to map - which is what early fire detection actually is.",
    "src": {"endurance_min": "senseFly, 90 min", "link_km": "12-mile (20 km) encrypted data link",
            "capex_gbp": "$58,600 listed price",
            "cruise_kmh": "assumed, shared airframe with eBee X"},
  },
  {
    "id": "trinity_pro", "name": "Quantum Systems Trinity Pro", "class": "eVTOL fixed-wing",
    "endurance_min": 90, "cruise_kmh": 65, "link_km": 10, "fuel": "battery",
    "capex_gbp": round(20729 * A["eur_gbp"]), "capex_public": True,
    "ha_per_flight": 700,
    "notes": "eVTOL fixed-wing: takes off vertically, so it needs no runway or catapult - "
             "it can launch from a fire station yard. 700 ha or a 100 km corridor per flight.",
    "src": {"endurance_min": "Quantum Systems, 90 min",
            "ha_per_flight": "Quantum Systems, 700 ha (1,730 acres) per flight",
            "capex_gbp": "EUR 20,729 list", "cruise_kmh": "assumed from 100 km corridor in 90 min"},
  },
  {
    "id": "wingtra_gen2", "name": "WingtraOne Gen II", "class": "eVTOL fixed-wing",
    "endurance_min": 59, "cruise_kmh": 58, "link_km": 10, "fuel": "battery",
    "capex_gbp": round(29000 * A["usd_gbp"]), "capex_public": True,
    "ha_per_flight": 550,
    "notes": "VTOL mapper, 550 ha per flight. Superseded by WingtraRAY in 2025 but widely "
             "held by UK survey contractors, so it is realistic to hire rather than buy.",
    "src": {"endurance_min": "Wingtra, 59 min", "cruise_kmh": "Wingtra, 16 m/s",
            "ha_per_flight": "Wingtra, 550 ha (1,360 ac) in one flight",
            "capex_gbp": "$29,000 list"},
  },
  {
    "id": "windracers_ultra", "name": "Windracers ULTRA Mk2", "class": "heavy fixed-wing",
    "endurance_min": 600, "cruise_kmh": 135, "link_km": 1000, "fuel": "petrol",
    "capex_gbp": None, "capex_est_gbp": 400000, "capex_public": False,
    "watch": True, "watch_range_km": 25,
    "notes": "The airframe from the Lancashire FRS / Innovate UK wildfire swarm trial. "
             "10+ hours, 135 km/h, 1,000-2,000 km range, 100-200 kg payload - one aircraft "
             "can sweep a whole English county in a day and still carry retardant. Price is "
             "not published; the estimate below is the single softest number in this file.",
    "src": {"endurance_min": "Windracers, nominal endurance 10-12 h",
            "cruise_kmh": "Windracers, 135 km/h cruise",
            "link_km": "Windracers, 1,000 km range (2,000 km configurable)",
            "capex_est_gbp": "NOT PUBLISHED - rough order of magnitude only"},
  },
]

# ------------------------------------------------------------------ modelling
def derive(p):
    d = dict(p)
    end_h = p["endurance_min"] / 60.0
    turn_h = (A["turnaround_min_fuel"] if p["fuel"] == "petrol"
              else A["turnaround_min_electric"]) / 60.0
    if p.get("static"):
        sorties = 1
        fh = min(A["daylight_hours_per_day"] * 2.4, end_h)   # tethered can run overnight
    else:
        sorties = max(1, int(A["daylight_hours_per_day"] // (end_h + turn_h)))
        fh = min(sorties * end_h, A["daylight_hours_per_day"])
    d["sorties_per_day"] = sorties
    d["flight_hours_per_day"] = round(fh, 2)

    # how far it can be overhead in 15 minutes, and still get home
    r_time = p["cruise_kmh"] * 0.25
    r_end = p["cruise_kmh"] * end_h * (1 - A["reserve_fraction"]) / 2
    d["response_radius_15min_km"] = round(min(r_time, r_end, p["link_km"]), 1)

    # systematic sweep at the UK height limit
    swath = 2 * A["detect_agl_m"] * math.tan(math.radians(A["detect_hfov_deg"] / 2)) / 1000.0
    swath *= (1 - A["sidelap"])
    d["detect_swath_km"] = round(swath, 3)
    d["sweep_km2_per_day"] = round(swath * p["cruise_kmh"] * fh, 1)

    # cross-check against the manufacturer's own survey-grade figure
    d["survey_km2_per_day"] = (round(p["ha_per_flight"] / 100 * sorties, 1)
                               if p.get("ha_per_flight") else None)

    # persistent observation: area a zoom EO/IR can watch from one orbit
    d["watch_area_km2"] = (round(math.pi * p["watch_range_km"] ** 2, 0)
                           if p.get("watch") else None)

    cap = p["capex_gbp"] if p["capex_gbp"] is not None else p.get("capex_est_gbp")
    d["capex_used_gbp"] = cap
    d["capex_is_estimate"] = p["capex_gbp"] is None

    # annual running cost for ONE aircraft, excluding people (people are per hub)
    d["opex_per_aircraft_gbp"] = round(
        cap * A["maintenance_pct_of_capex"] + A["insurance_gbp_per_aircraft"])
    return d

PLAT = [derive(p) for p in P]

def crew_cost(n_aircraft, bvlos):
    per = A["operator_salary_gbp"] * (1 + A["employer_overhead"])
    if bvlos:
        return math.ceil(max(1, n_aircraft / A["aircraft_per_operator_bvlos"])) * per
    return A["operators_per_hub_vlos"] * per

def cost_for(n, area_km2, p, bvlos):
    capex = n * p["capex_used_gbp"]
    opex = n * p["opex_per_aircraft_gbp"] + crew_cost(n, bvlos) + A["data_comms_gbp_per_hub"]
    return {"aircraft": n, "capex_gbp": round(capex), "opex_gbp_per_year": round(opex),
            "cost_per_km2_per_year_gbp": round(opex / area_km2, 1) if area_km2 else None,
            "capex_is_estimate": p["capex_is_estimate"]}

def size_sweep(area_km2, p, bvlos):
    """Fly a lawnmower pattern over the whole gap, once a day.
    Thorough, and brutally expensive over big rural districts."""
    if p.get("static") or p["sweep_km2_per_day"] <= 0:
        return None
    return cost_for(max(1, math.ceil(area_km2 / p["sweep_km2_per_day"])), area_km2, p, bvlos)

def size_watch(area_km2, p, bvlos):
    """Keep the gap under observation instead of mapping it.
    A smoke column is visible from a long way off, so for *detection* this is the
    realistic model - and it is one to two orders of magnitude cheaper. Only
    applies to platforms carrying a zoom EO/IR payload."""
    if not p.get("watch"):
        return None
    return cost_for(max(1, math.ceil(area_km2 / p["watch_area_km2"])), area_km2, p, bvlos)

base = json.loads((CACHE / "areas_base.json").read_text())
out = []
for a in base:
    gap = a["gap15_km2"]
    rec = {k: a[k] for k in ("code", "name", "country", "km2", "gap15_km2", "gap15_pct",
                             "nocover_km2", "within5_km2", "within10_km2",
                             "nocrew10_km2", "nocrew10_pct")}
    rec["daily_cover_of_gap"] = {
        p["id"]: {
            "sweep": {"vlos_today": size_sweep(gap, p, False),
                      "bvlos_2027": size_sweep(gap, p, True)},
            "watch": {"vlos_today": size_watch(gap, p, False),
                      "bvlos_2027": size_watch(gap, p, True)},
        } for p in PLAT}
    # cheapest way to give this district's gap a daily look from the air
    best = {}
    for scen in ("vlos_today", "bvlos_2027"):
        cands = []
        for p in PLAT:
            for mode in ("watch", "sweep"):
                v = rec["daily_cover_of_gap"][p["id"]][mode][scen]
                if v:
                    cands.append({"platform": p["id"], "platform_name": p["name"],
                                  "mode": mode, **v})
        best[scen] = min(cands, key=lambda c: c["opex_gbp_per_year"]) if cands else None
    rec["cheapest_daily_cover"] = best
    out.append(rec)
out.sort(key=lambda r: -r["gap15_km2"])

(OUT / "drones.json").write_text(json.dumps({
    "assumptions": A,
    "method": {
        "response_radius_15min_km": "min(cruise x 0.25h, endurance-limited out-and-back with "
            "20% reserve, control-link range)",
        "sweep_km2_per_day": "swath x cruise x flight_hours_per_day, where swath = "
            "2 x 120 m x tan(22.5 deg) x (1 - 0.20 sidelap) = 0.08 km at the UK standard "
            "height limit. This is the number used for fleet sizing.",
        "survey_km2_per_day": "the manufacturer's own published ha-per-flight x sorties, at "
            "survey-grade resolution. Included as a cross-check on the sweep model, not used "
            "for sizing - it agrees within about a factor of two.",
        "watch_area_km2": "pi x r^2 for platforms with a zoom EO/IR payload: the area one "
            "orbiting aircraft can keep an eye on. Watching is not the same as systematically "
            "sweeping, so this is reported but never used for sizing.",
        "sizing_sweep": "aircraft = ceil(gap_km2 / sweep_km2_per_day). Systematically "
            "photographs every square metre of the gap daily. Thorough, and unaffordable "
            "over large rural districts - read it as the upper bound.",
        "sizing_watch": "aircraft = ceil(gap_km2 / watch_area_km2). Keeps the gap under "
            "observation from altitude rather than mapping it. A smoke column is visible "
            "tens of kilometres away, so for early detection this is the realistic model, "
            "and it costs one to two orders of magnitude less. Only for platforms with a "
            "zoom EO/IR payload.",
        "opex": "maintenance at 12% of capex + GBP 2,500 insurance per aircraft + operators "
            "+ GBP 6,000 per hub for connectivity, storage and mission software.",
        "crew": "VLOS today assumes 2 operators per hub. BVLOS from 2027 assumes 1 operator "
            "per 4 aircraft, which is where the economics actually change.",
    },
    "caveats": [
        "Prices for the Elistair Orion 2, senseFly eBee X and Windracers ULTRA are NOT "
        "published. Those use clearly-flagged estimates and every derived cost inherits that.",
        "Sizing assumes the gap area is swept once per day. Fire risk is seasonal, so a real "
        "programme would fly hard in summer and barely at all in winter - annual cost would "
        "be lower than shown.",
        "No BVLOS permission exists today for routine wide-area patrol. The vlos_today figures "
        "are what the rules allow now; bvlos_2027 is the CAA CAP3182 target state.",
        "Terrain, wind and airspace restrictions are not modelled. Highland sweeps in "
        "particular would be slower than this assumes.",
    ],
    "platforms": PLAT,
}, indent=2))

(OUT / "areas.json").write_text(json.dumps({
    "unit": "Local Authority District (ONS, Dec 2025)",
    "cell_km": 5,
    "fields": {
        "km2": "land area of the district covered by the grid",
        "gap15_km2": "land with no fire station within 15 minutes' drive",
        "nocover_km2": "land in cells that are at least 85% beyond 15 minutes",
        "within5_km2": "land within 5 minutes' drive of a station",
        "nocrew10_km2": "land with no wholetime/mixed-crewed station within 10 min (England only)",
        "daily_cover_of_gap": "per platform: fleet and cost to sweep gap15_km2 once a day",
    },
    "areas": out,
}, indent=2))

print(f"{len(out)} areas x {len(PLAT)} platforms")

# worked example: the single worst English district, so the scale is legible
ex = next(r for r in out if r["country"] == "E")
print(f"\nWORKED EXAMPLE - {ex['name']}: {ex['gap15_km2']:,.0f} km2 unreached in 15 min")
for p in PLAT:
    for mode in ("watch", "sweep"):
        v = ex["daily_cover_of_gap"][p["id"]][mode]["bvlos_2027"]
        if v:
            print(f"  {mode:5s} {p['name'][:26]:26s} {v['aircraft']:>4} aircraft  "
                  f"capex {'~' if v['capex_is_estimate'] else ' '}GBP {v['capex_gbp']:>10,}  "
                  f"run GBP {v['opex_gbp_per_year']:>9,}/yr")
print(f"\n{'platform':28s} {'resp15':>7} {'sweep/d':>9} {'survey/d':>9} {'capex':>10}")
for p in PLAT:
    print(f"{p['name'][:28]:28s} {p['response_radius_15min_km']:>6.1f}k "
          f"{p['sweep_km2_per_day']:>8.1f} "
          f"{(str(p['survey_km2_per_day']) if p['survey_km2_per_day'] else '-'):>9} "
          f"{('~' if p['capex_is_estimate'] else '') + format(p['capex_used_gbp'], ',d'):>10}")
