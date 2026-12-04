"""Exercise the flat-pad touchdown, relaunch and expanded VTOL hover envelope."""
import argparse
import json
import os
from pathlib import Path
import subprocess

from check_altitude import ROOT, image_digests
from check_position import Radio, braking_distance


def pad_approach():
    radio = Radio()
    radio.launch()
    radio.send(600, z=1.)
    # Hold a descent command above the pad before supplying a slow final approach.
    radio.send(1050, z=1., z_end=.18, climb=-.8)
    radio.send(400, z=.18, climb=-.8)
    return radio


def touchdown(exe):
    # Establish when continued LT first yields all three idle pulses. Compare the same
    # observed approach, releasing LT or commanding a go-around just before that point.
    reference = pad_approach()
    landed = reference.send(850, z=.18, z_end=0., climb=-.8)
    reference.send(450, climb=-.8)
    pins, states = reference.play(exe)
    idle = next((i for i in range(landed, len(pins)) if not states[i][2] and pins[i][:3]==[1000]*3), None)
    if idle is None or idle-landed < 55:
        raise ValueError("continued descent failed to establish a settled touchdown")
    result = {}
    for label, command in (("release", 0.), ("go_around", .7)):
        radio = pad_approach()
        # Preserve the original pressure trajectory through contact, changing only the stick.
        cut = idle-50
        for i in range(landed, idle+400):
            height = max(0., .18*(1.-(i-landed+1)/850))
            radio.send(1, z=height, climb=-.8 if i<cut else command)
        after = radio.send(125, z=0.)
        relaunch = radio.send(450, z=0., z_end=.7, climb=.7)
        radio.send(600, z=.7)
        pins, states = radio.play(exe)
        if not all(s[2] for s in states[landed:cut]):
            raise ValueError("airborne descent shut the motors down before completing the contact dwell")
        if label=="release":
            if not all(not s[2] for s in states[after:relaunch]):
                raise ValueError("neutral release immediately before touchdown prevented completion of landing")
            if not all(p[:3]==[1000]*3 for p in pins[after+5:relaunch]):
                raise ValueError("landed vehicle kept power on the pad")
        elif not all(s[2] for s in states[cut:after]):
            raise ValueError("a positive climb request failed to cancel pending touchdown")
        if not all(s[2] for s in states[relaunch+100:]) or min(pins[relaunch+300][:3])<=1100:
            raise ValueError("failed to relaunch and maintain powered flight")
        # Optional native observability reads the estimated target from the tested firmware;
        # independently supplied pressure is relative to the original, known flat pad.
        observed = subprocess.run([exe], input="\n".join(radio.rows)+"\n", text=True, check=True,
                                  capture_output=True, env={**os.environ,"DH_ALT_TRACE":"1"})
        altitude = [list(map(int,line.split())) for line in observed.stderr.splitlines()]
        targets = [s[3]/65536 for s in altitude[landed:relaunch]]
        result[label] = dict(command_change_before_idle_ms=2*(idle-cut), minimum_pad_target_m=min(targets),
                             relaunch_target_m=altitude[relaunch+350][3]/65536)
        if min(targets)<0 or result[label]["relaunch_target_m"]<.15:
            raise ValueError(f"pad datum or relaunch target violated: {result[label]}")

    above = pad_approach()
    begin = above.send(900,z=.18)
    pins, states = above.play(exe)
    if not all(s[2] for s in states[begin:]) or any(min(p[:3])<=1000 for p in pins[begin:]):
        raise ValueError("neutral release above the pad caused a landing")
    result["neutral_above_pad_m"] = .18
    return result


def wide_envelope(exe, out):
    released, fence = {}, {}
    for side in (-1, 1):
        with (out/f"full-{side}.log").open("w") as trace:
            m = braking_distance(exe,0,side,trace,neutral_release=True)
        released[side] = m
        if not (1.35 <= side*m["speed_at_release_m_s"] <= 1.65 and m["coast_m"] <= 2.25 and
                m["max_rebound_m_s"] <= .20 and m["max_speed_after_3s_m_s"] <= .25):
            raise ValueError(f"expanded full-stick release failed: {m}")
        # Feed actual wide-format fixes on both sides of the simulated operating fence.
        radio = Radio(east=side*970, wide=True)
        radio.launch()
        edge = radio.send(600,z=1.,forward=side)
        inward = radio.send(1100,z=1.,forward=-side)
        _, states = radio.play(exe)
        if not all(s[3] for s in states[edge:]):
            raise ValueError("valid wide GNSS at the boundary lost tracking")
        outward = side*states[inward-1][6]/65536
        inside = -side*states[-1][6]/65536
        if not (0 <= outward <= .08 and 1.35 <= inside <= 1.65):
            raise ValueError(f"wide fence failed to bound outward or permit inward movement: {outward}, {inside}")
        with (out/f"boundary-{side}.log").open("w") as trace:
            travel = braking_distance(exe,side*968,side,trace,wide=True)
        if not (1.0 <= travel["outward_m"] <= 2.75 and travel["inward_m"]>1.):
            raise ValueError(f"failed to brake before wide navigation range limit: {travel}")
        fence[side] = dict(outward_m_s=outward, inward_m_s=inside, **travel)
    return dict(releases=released, signed_fence=fence)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--firmware",type=Path,required=True)
    parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--vtol",action="store_true",help="also qualify the larger flight envelope")
    args=parser.parse_args()
    out=args.output.resolve();out.relative_to(ROOT/"build");out.mkdir(parents=True,exist_ok=False)
    exe=args.firmware.resolve()/"rt-sil"
    receipt=image_digests(args.firmware)
    try:
        if args.vtol:
            metadata=json.loads((args.firmware/"board-app/expected.json").read_bytes())
            if metadata["profile"]!="gazebo-realtime-vtol500":
                raise ValueError("expanded hover checks require the VTOL profile")
            receipt["envelope"]=wide_envelope(exe,out)
        receipt["touchdown"]=touchdown(exe)
        receipt["status"]="passed"
    except (ValueError,subprocess.SubprocessError) as error:
        receipt.update(status="failed",error=str(error))
        raise
    finally:
        (out/"result.json").write_text(json.dumps(receipt,indent=2)+"\n")
    print(json.dumps(receipt))
