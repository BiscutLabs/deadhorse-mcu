"""Rank measured D122 placement HPWL deltas and join them to actual OpenDB nets."""
import argparse
from collections import Counter, defaultdict
import csv
import gzip
import json
from pathlib import Path
import re
import time

from plan06_round2_prepare import load, require, save, sha


TOTALS = {498: 29654405937, 593: 35642862687}
DBU_PER_UM = 2000


def snapshot(samples, iteration):
    path = samples / f"iter-{iteration}.tsv"
    receipt = load(path.with_suffix(".json"))
    require(sha(path) == receipt["sha256"] and receipt["iteration"] == iteration, "Snapshot identity")
    result = {}
    with path.open(newline="") as f:
        for row in csv.DictReader(f, delimiter="\t"):
            key, degree, lx, ly, ux, uy, length = (int(row[k]) for k in
                ("dbnet_id", "degree", "lx", "ly", "ux", "uy", "hpwl_dbu"))
            require(key not in result and key > 0 and row["net"], "Missing or duplicate solver net")
            require(degree >= 0 and (degree == 0 or (ux >= lx and uy >= ly)), "Invalid net box")
            require(length == (0 if ux < lx else (ux-lx) + (uy-ly)), "Bounding box differs from HPWL")
            result[key] = (row["net"], degree, length)
    require(len(result) == receipt["nets"] and
            sum(item[2] for item in result.values()) == receipt["sum_dbu"] == receipt["native_dbu"] ==
            TOTALS[iteration], "Snapshot differs from archived integer HPWL")
    return result


def statistics(deltas):
    ordered = sorted(deltas, reverse=True)
    positive = [x for x in ordered if x > 0]
    gross = sum(positive)
    cumulative = 0
    halfway = 0
    for value in positive:
        cumulative += value
        halfway += 1
        if 2*cumulative >= gross:
            break
    return dict(nets=len(ordered), growing=len(positive), shrinking=sum(x < 0 for x in ordered),
                unchanged=ordered.count(0), gross_increase_dbu=gross, net_change_dbu=sum(ordered),
                gross_decrease_dbu=gross-sum(ordered), nets_for_half_gross_increase=halfway,
                top_gains_dbu={str(n): sum(positive[:n]) for n in (1, 10, 100, 1000)})


def analyze(run, catalog, out):
    start = time.monotonic()
    place = run / "place"
    require(sha(place / "openroad-globalplacement.log") == load(run / "result.json")["log_sha256"],
            "Unbound placement log")
    verified = load(run / "result.json")["snapshots_sha256"]
    require(all(sha(place / "samples" / f"iter-{i}.tsv") == verified[str(i)] for i in TOTALS),
            "Snapshot differs from placement receipt")
    before, after = [snapshot(place / "samples", i) for i in TOTALS]
    require(before.keys() == after.keys(), "Changed sampled net set")
    meta = load(catalog / "result.json")
    require(meta["status"] == "verified" and sha(catalog / "nets.jsonl.gz") == meta["nets_sha256"] and
            sha(catalog / "terminals.tsv.gz") == meta["terminals_sha256"] and
            meta["review_sha256"] == load(run / "result.json")["seed_review_sha256"], "Wrong catalog")
    # Partition by proven sink function. Each net falls into exactly one bucket.
    reset, clock = set(), set()
    regions = defaultdict(set)
    load_modules = defaultdict(set)
    with gzip.open(catalog / "terminals.tsv.gz", "rt", newline="") as f:
        for term in csv.DictReader(f, delimiter="\t"):
            key = int(term["dbnet_id"])
            if key in before:
                regions[key].add(term["odb_region"])
            if term["direction"] == "INPUT" and "__" in term["master"]:
                if term["mapped_driver_or_sink_source"] and key in before:
                    load_modules[key].update(re.findall(r"([^/|: ]+)\.(?:sv|v):[0-9]",
                                                        term["mapped_driver_or_sink_source"]))
                if term["pin"] in ("RN", "SN", "SETN", "RESET_B", "SET_B"):
                    reset.add(key)
                if term["pin"] in ("CLK", "CK", "CLKN"):
                    clock.add(key)
    rows, groups = [], defaultdict(lambda: defaultdict(list))
    vectors = defaultdict(list)
    catalog_ids = set()
    excluded = Counter()
    with gzip.open(catalog / "nets.jsonl.gz", "rt") as f:
        for line in f:
            net = json.loads(line)
            key = net["dbnet_id"]
            require(key not in catalog_ids, "Duplicate catalog ID")
            catalog_ids.add(key)
            if key not in before:
                require(net["signal_type"] not in ("SIGNAL", "CLOCK"), f"Missing placement net {net['net']}")
                excluded[net["signal_type"]] += 1
                continue
            name, degree, early = before[key]
            late = after[key][2]
            require((name, degree) == after[key][:2] and name == net["net"], "Net identity or degree changed")
            require(degree == net["terminal_count"], f"Pin count differs from D122 OpenDB on {name}")
            delta = late - early
            if match := re.fullmatch(r"(.+)\[\d+\]", name):
                vectors[match[1]].append(delta)
            incident = "+".join(sorted(net["region_pins"])) or "neither"
            sinks = "async reset/set and clock" if key in reset and key in clock else (
                "async reset/set pin" if key in reset else "clock pin" if key in clock else "other")
            actual = regions[key]
            location = ("outside all fences" if not (actual - {""}) else
                        "inside one fence" if len(actual) == 1 else "across a fence boundary")
            modules = sorted(load_modules.get(key, ()))
            load_group = modules[0] if len(modules) == 1 else "multiple named modules" if modules else "unidentified"
            band = str(degree) if degree < 5 else "5-9" if degree < 10 else "10-31" if degree < 32 else "32+"
            drivers = "|".join(v["instance"] + "/" + v["pin"] for v in net["drivers"])
            masters = "|".join(v["master"] for v in net["drivers"])
            rows.append((key, name, degree, net["fanout_inputs"], early / DBU_PER_UM, late / DBU_PER_UM,
                         delta / DBU_PER_UM, drivers, masters, net["owner"], net["owner_basis"], incident, sinks,
                         location))
            for label, group in (("degree", band), ("focus_regions", incident), ("owner", net["owner"]),
                                 ("physical_regions", location),
                                 ("source_identified_loads", load_group),
                                 ("direct_sink_pin", sinks)):
                groups[label][group].append(delta)
    require(before.keys() <= catalog_ids and len(rows) == len(before), "Solver net missing from OpenDB")
    deltas = [after[key][2] - before[key][2] for key in before]
    stats = statistics(deltas)
    require(stats["net_change_dbu"] == TOTALS[593]-TOTALS[498], "Unaccounted wirelength change")
    out.mkdir(parents=True, exist_ok=False)
    ranked = out / "net-deltas.csv"
    with ranked.open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(("dbnet_id", "net", "solver_pin_count", "input_fanout", "hpwl_498_um", "hpwl_593_um",
                         "change_um", "driver", "driver_master", "owner", "owner_evidence", "regions_75_324",
                         "direct_sink_pin", "physical_regions"))
        writer.writerows(sorted(rows, key=lambda row: (-row[6], row[0])))
    vector_ranking = out / "vector-deltas.csv"
    with vector_ranking.open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(("physical_vector", "observed_nets", "signed_change_um"))
        for name, values in sorted(vectors.items(), key=lambda item: (-sum(item[1]), item[0])):
            writer.writerow((name, len(values), sum(values) / DBU_PER_UM))
    summary = {label: {group: statistics(values) for group, values in buckets.items()}
               for label, buckets in groups.items()}
    save(out / "result.json", dict(totals_dbu=TOTALS, dbu_per_um=DBU_PER_UM, statistics=stats,
         groups=summary, excluded_from_solver=dict(excluded), catalog_sha256=sha(catalog / "result.json"),
         run_sha256=sha(run / "result.json"), ranking_sha256=sha(ranked),
         vectors_sha256=sha(vector_ranking), seconds=time.monotonic()-start))


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    for arg in ("run", "catalog", "output"):
        ap.add_argument("--" + arg, type=Path, required=True)
    args = ap.parse_args()
    analyze(args.run, args.catalog, args.output)
