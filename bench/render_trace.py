"""Read developer render samples; GPU durations belong to their source CPU cycle."""

import argparse
import csv
import json


FIELDS = dict(zip(
    [*range(4010, 4016), *range(4020, 4031)],
    ("sort_check_us", "sort_us", "emit_us", "submit_us", "present_blit_us", "swap_cpu_us",
     "items", "batches", "upload_bytes", "state_breaks", "capacity_breaks", "segment_end_breaks",
     "texture_breaks", "blend_breaks", "selected_commits", "empty_commits", "mask_passes"),
))
HIGH_TO_LOW = {tag + 100: tag for tag in FIELDS}
BREAK_BASE = 0x5000
BREAK_BINS = range(BREAK_BASE + 1, BREAK_BASE + 256)
HIGH_TO_LOW.update({tag + 256: tag for tag in BREAK_BINS})
BREAK_FACTORS = ("texture", "blend", "alpha", "vcolor", "fog", "shader", "params", "inv_size")


def decode_breaks(sample, bins):
    for field, bit in (("state_breaks", 0), ("texture_breaks", 1), ("blend_breaks", 2)):
        total = sum(n for mask, n in bins.items() if bit == 0 or mask & bit)
        if total != sample[field]:
            raise ValueError(f"break combinations total {total} disagrees with {field}={sample[field]}")
    return {"+".join(name for i, name in enumerate(BREAK_FACTORS) if mask & (1 << i)): n
            for mask, n in bins.items()}


def summarize(rows):
    samples = {}
    active = None
    break_bins = None
    metric_prefix = None
    counter_bits = None  # A ring capture may start after the one-time declaration.
    gpu_source = gpu_low = None
    gpu_context = None
    retiring = False
    previous_time = -1
    for row in rows:
        timestamp = int(row["t_ns"])
        if timestamp < previous_time:
            raise ValueError("trace timestamps are not ordered")
        previous_time = timestamp
        tag, value = int(row["a"]), int(row["b"])
        context = (int(row["frame"]), row["stage"])
        if metric_prefix is not None and (tag, context) != metric_prefix[:2]:
            raise ValueError("metric high word lacks adjacent matching low word in the same context")
        if gpu_source is not None and (
                tag != (4051 if gpu_low is None else 4052) or context != gpu_context
                or (row["kind"], row["domain"]) != ("event", "draw")):
            raise ValueError("incomplete or mixed-context GPU result payload")
        if not (4000 <= tag <= 4060 or BREAK_BASE <= tag < BREAK_BASE + 512 or tag in HIGH_TO_LOW):
            continue
        if (row["kind"], row["domain"]) != ("event", "draw") or not 0 <= value < 2**32:
            raise ValueError(f"invalid render event {tag}")
        if metric_prefix is not None:
            value |= metric_prefix[2] << 32
            metric_prefix = None
        if active is not None and (tag < 4050 or tag >= BREAK_BASE) and context[0] != active["logical_frame"]:
            raise ValueError("CPU counter belongs to another logical frame")
        if tag == 4000:
            if retiring or active is not None or value in samples or (samples and value <= max(samples)):
                raise ValueError("duplicate or overlapping render sample")
            active = dict(cpu_frame=value, logical_frame=int(row["frame"]), gpu_status=None,
                          gpu_ns=None, target_binds=[], target_restores=[])
            samples[value] = active
            break_bins = None
        elif tag == 4001:
            if active is None or active["cpu_frame"] != value:
                raise ValueError("render sample end without matching begin")
            missing = set(FIELDS.values()) - active.keys()
            if missing or active["gpu_status"] is None:
                raise ValueError(f"incomplete render sample {value}: {sorted(missing)}")
            active["batch_us"] = active["emit_us"] - active["submit_us"]
            if active["batch_us"] < 0:
                raise ValueError("submission time exceeds enclosing emit time")
            if active["batches"] != sum(active[k] for k in
                                        ("state_breaks", "capacity_breaks", "segment_end_breaks")):
                raise ValueError("nonempty batch reasons do not cover submissions")
            if break_bins is not None:
                active["state_break_combinations"] = decode_breaks(active, break_bins)
            active = None
        elif tag == BREAK_BASE:
            if active is None or value != active["cpu_frame"] or break_bins is not None:
                raise ValueError("invalid break histogram sample identity")
            break_bins = {}
        elif tag in BREAK_BINS:
            mask = tag - BREAK_BASE
            if active is None or break_bins is None or value == 0 or mask in break_bins:
                raise ValueError(f"unexpected or duplicate state break mask {mask}")
            break_bins[mask] = value
        elif tag in HIGH_TO_LOW:
            if active is None or value == 0:
                raise ValueError(f"unexpected metric high word {tag}")
            metric_prefix = (HIGH_TO_LOW[tag], context, value)
        elif tag in FIELDS:
            if active is None or FIELDS[tag] in active:
                raise ValueError(f"missing sample or duplicate counter {tag}")
            active[FIELDS[tag]] = value
        elif tag in (4031, 4032):
            # Resource initialization can bind targets before the first render sample.
            if active is not None:
                active["target_binds" if tag == 4031 else "target_restores"].append(value)
        elif tag in (4040, 4041, 4042):
            if active is None or active["cpu_frame"] != value or active["gpu_status"] is not None:
                raise ValueError("invalid GPU issue identity")
            if counter_bits is not None and (counter_bits == 0) != (tag == 4042):
                raise ValueError(f"GPU issue status {tag} contradicts timestamp counter width {counter_bits}")
            active["gpu_status"] = {4040: "issued", 4041: "skipped", 4042: "unsupported"}[tag]
        elif tag in (4050, 4053, 4054):
            if value not in samples or samples[value]["gpu_status"] != "issued":
                raise ValueError("unknown or already completed GPU source")
            # end_gpu issues the second timestamp in present. The producer first
            # polls it after sample_end; older sources may complete out of order.
            if samples[value] is active:
                raise ValueError(f"GPU source {value} retired before its source sample ended")
            if tag == 4053:
                if active is not None:
                    raise ValueError("query retirement inside active render sample")
                retiring = True
                samples[value]["gpu_status"] = "pending_at_exit"
            elif tag == 4054:
                if counter_bits == 64:
                    raise ValueError("ambiguous GPU wrap contradicts timestamp counter width 64")
                samples[value]["gpu_status"] = "wrap_ambiguous"
            else:
                gpu_source = value
                gpu_context = context
        elif tag == 4051:
            if gpu_source is None or gpu_low is not None:
                raise ValueError("GPU low word without source")
            gpu_low = value
        elif tag == 4052:
            if gpu_source is None or gpu_low is None:
                raise ValueError("GPU high word without source/low word")
            elapsed_ns = gpu_low | (value << 32)
            if counter_bits is not None and elapsed_ns.bit_length() > counter_bits:
                raise ValueError(f"GPU source {gpu_source}: {elapsed_ns} ns exceeds timestamp counter width {counter_bits}")
            samples[gpu_source]["gpu_ns"] = elapsed_ns
            samples[gpu_source]["gpu_status"] = "ready"
            gpu_source = gpu_low = None
        elif tag == 4060:
            if counter_bits is not None or samples or value > 64:
                raise ValueError("invalid, duplicate or late timestamp counter width")
            counter_bits = value
        else:
            raise ValueError(f"unknown render event {tag}")
    if active is not None or gpu_source is not None or not samples:
        raise ValueError("incomplete or missing render trace")
    if any(sample["gpu_status"] == "issued" for sample in samples.values()):
        raise ValueError("GPU query missing result or explicit pending-at-exit record")
    return list(samples.values())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trace")
    args = parser.parse_args()
    with open(args.trace, encoding="utf-8-sig", newline="") as stream:
        print(json.dumps(summarize(csv.DictReader(stream)), indent=2))


if __name__ == "__main__":
    main()
