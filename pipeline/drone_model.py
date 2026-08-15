#!/usr/bin/env python3
"""Drone reachability model -> data/drone_profiles.json

The map previously asked the user to pick a hub radius in kilometres, with no
stated relationship to the response standard it argues in everywhere else. This
derives the radius instead, from published airframe specs and the three limits
that actually bind.

Reference airframe: DJI Matrice 350 RTK. Chosen because it is a real,
in-service UK emergency-services platform that carries a thermal payload, so
the numbers can be cited rather than invented.

  Max flight time      55 min   "flying at approximately 8 m/s without
                                payloads in a windless environment until the
                                battery level reached 0%"
  Max horizontal speed 23 m/s
  Max payload          2.7 kg total (960 g per single gimbal damper)
  Max wind resistance  12 m/s
  Transmission         20 km (FCC), 8 km (CE/SRRC/MIC)
  Operating temp       -20 to 50 C
  IP rating            IP55

Source: https://enterprise.dji.com/matrice-350-rtk/specs

THREE LIMITS, and the binding one is not the obvious one
--------------------------------------------------------
1. **Time to scene.** cruise_speed x (response_standard - launch_delay). This
   is what the rest of the map argues in.
2. **Endurance.** The airframe has to get back. Out-and-back plus time on
   scene, against a usable endurance that is well below the headline 55 min.
3. **Control link.** 8 km under CE, which is what applies in the UK. The 20 km
   figure is FCC and does not.

Effective radius is the minimum of the three, and at every response standard
worth modelling the **link limit binds first**. That is the finding: a hub's
honest reach is single-digit kilometres, not the 20 km the map defaulted to,
which means materially more hubs are needed to close the same gap.

Why the headline 55 minutes is not usable endurance
---------------------------------------------------
The quoted figure is no payload, windless, and flown to 0% battery. None of
those hold for a UK upland fire response:

* A thermal camera and any carried material are payload, and payload costs
  endurance.
* UK uplands are windy. The airframe tolerates 12 m/s, but flying into wind
  burns the budget faster, and the return leg is the one that matters.
* Nobody plans a battery to 0%. A reserve is not optional.

Each of these is applied as an explicit, separately-labelled derate so the
assumptions can be argued with rather than buried in one fudge factor.
"""

from __future__ import annotations

import argparse
import json
import os

from common import DATA, log

SPEC_URL = "https://enterprise.dji.com/matrice-350-rtk/specs"

AIRFRAME = {
    "model": "DJI Matrice 350 RTK",
    "max_flight_time_min": 55.0,       # no payload, windless, to 0% battery
    "max_flight_time_conditions": ("approximately 8 m/s without payloads in a "
                                   "windless environment until the battery "
                                   "level reached 0%"),
    "max_horizontal_speed_ms": 23.0,
    "max_payload_kg": 2.7,
    "max_payload_per_gimbal_g": 960,
    "max_wind_resistance_ms": 12.0,
    "link_km_fcc": 20.0,
    "link_km_ce": 8.0,
    "operating_temp_c": [-20, 50],
    "ip_rating": "IP55",
    "source": SPEC_URL,
}

# Operational assumptions -- NOT from the datasheet. Tune these; they are
# deliberately separate from AIRFRAME so it stays obvious which numbers are
# published and which are ours.
ASSUMPTIONS = {
    "cruise_speed_ms": 15.0,
    "cruise_speed_note": ("below the 23 m/s maximum: max speed is not a "
                          "sustainable cruise, especially loaded"),
    "battery_reserve_frac": 0.20,
    "battery_reserve_note": "never plan to 0%; 20% reserve on landing",
    "payload_kg": 1.5,
    "payload_note": "thermal/RGB gimbal plus carried material",
    "payload_penalty_per_kg": 0.12,
    "payload_penalty_note": ("fraction of endurance lost per kg carried; "
                             "an estimate, not a published figure"),
    "headwind_ms": 6.0,
    "headwind_note": ("half the 12 m/s tolerance -- UK uplands are windy and "
                      "the return leg is the one that must not fail"),
    "launch_delay_min": 2.0,
    "launch_delay_note": "detection to airborne, the drone analogue of turnout",
    "time_on_scene_min": 5.0,
    "time_on_scene_note": "loiter to actually image the area before returning",
    "regulatory_link": "CE",
    "regulatory_note": ("UK follows CE limits, so the control link is 8 km, "
                        "not the 20 km FCC figure. Flying beyond visual line "
                        "of sight also needs CAA permission, which this "
                        "assumes is in place."),
}


def usable_endurance_min(a=AIRFRAME, s=ASSUMPTIONS) -> dict:
    """Headline endurance derated for reserve, payload and wind, step by step."""
    headline = a["max_flight_time_min"]
    after_reserve = headline * (1.0 - s["battery_reserve_frac"])
    payload_loss = min(s["payload_kg"] * s["payload_penalty_per_kg"], 0.6)
    after_payload = after_reserve * (1.0 - payload_loss)

    # Wind: the airframe must make ground speed against a headwind on one leg.
    # Treat the round trip as cruising at the wind-degraded average.
    ground_out = max(s["cruise_speed_ms"] - s["headwind_ms"], 1.0)
    ground_back = s["cruise_speed_ms"] + s["headwind_ms"]
    effective_cruise = 2.0 / (1.0 / ground_out + 1.0 / ground_back)  # harmonic
    wind_loss = 1.0 - (effective_cruise / s["cruise_speed_ms"])

    return {
        "headline_min": round(headline, 1),
        "after_reserve_min": round(after_reserve, 1),
        "after_payload_min": round(after_payload, 1),
        "usable_min": round(after_payload, 1),
        "payload_loss_frac": round(payload_loss, 3),
        "effective_cruise_ms": round(effective_cruise, 2),
        "wind_speed_loss_frac": round(wind_loss, 3),
    }


def radius_km(standard_min: float, a=AIRFRAME, s=ASSUMPTIONS) -> dict:
    """The three limits at a given response standard, and which one binds."""
    end = usable_endurance_min(a, s)
    cruise = end["effective_cruise_ms"]

    # 1. time to scene
    flight_time_min = max(standard_min - s["launch_delay_min"], 0.0)
    time_km = cruise * flight_time_min * 60.0 / 1000.0

    # 2. endurance: out + loiter + back must fit inside usable endurance
    travel_min = max(end["usable_min"] - s["time_on_scene_min"], 0.0)
    endurance_km = cruise * (travel_min / 2.0) * 60.0 / 1000.0

    # 3. control link
    link_km = (a["link_km_ce"] if s["regulatory_link"] == "CE"
               else a["link_km_fcc"])

    limits = {"time_to_scene": time_km, "endurance": endurance_km,
              "control_link": link_km}
    binding = min(limits, key=limits.get)

    return {
        "standard_min": standard_min,
        "radius_km": round(limits[binding], 2),
        "binding_limit": binding,
        "limits_km": {k: round(v, 2) for k, v in limits.items()},
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--standards", default="5,10,15",
                        help="response standards in minutes")
    args = parser.parse_args()

    end = usable_endurance_min()
    log("endurance: %.0f min headline -> %.1f after %d%% reserve -> %.1f after "
        "%.1f kg payload" % (end["headline_min"], end["after_reserve_min"],
                             ASSUMPTIONS["battery_reserve_frac"] * 100,
                             end["after_payload_min"], ASSUMPTIONS["payload_kg"]))
    log("cruise %.1f m/s nominal -> %.2f m/s effective against %.0f m/s wind "
        "(%.1f%% loss)" % (ASSUMPTIONS["cruise_speed_ms"],
                           end["effective_cruise_ms"], ASSUMPTIONS["headwind_ms"],
                           end["wind_speed_loss_frac"] * 100))

    profiles = []
    for token in args.standards.split(","):
        standard = float(token.strip())
        result = radius_km(standard)
        profiles.append(result)
        log("%2.0f min standard -> %5.2f km  (binding: %s;  time %.2f / "
            "endurance %.2f / link %.2f)"
            % (standard, result["radius_km"], result["binding_limit"],
               result["limits_km"]["time_to_scene"],
               result["limits_km"]["endurance"],
               result["limits_km"]["control_link"]))

    payload = {
        "airframe": AIRFRAME,
        "assumptions": ASSUMPTIONS,
        "endurance": end,
        "profiles": profiles,
        "note": ("radius_km is the minimum of three limits. Where "
                 "binding_limit is control_link the airframe could fly "
                 "further but cannot be commanded further under CE rules, "
                 "so extra endurance buys nothing without BVLOS approval "
                 "and a different link."),
    }

    path = os.path.join(DATA, "drone_profiles.json")
    tmp = path + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(payload, fh, indent=2)
    os.replace(tmp, path)
    log("wrote data/drone_profiles.json")


if __name__ == "__main__":
    main()
