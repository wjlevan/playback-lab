"""Human-readable deterministic summary of a comparison report."""


def _side_text(side, unit):
    if side["status"] == "ok":
        return f"{side['value']} {unit}"
    label = side["status"]
    if side.get("reason"):
        return f"{label} ({side['reason']})"
    return label


def render_summary(report):
    pair = report["pair"]
    lines = []
    lines.append(f"playback-lab replay · comparator {report['comparator_version']}")
    lines.append(f"report: {report['report_id']}")
    lines.append(
        f"pair: {pair['pair_id']} · case {pair['case']['id']} rev "
        f"{pair['case']['revision']} · condition {pair['condition_id']}"
    )
    lines.append(
        f"origin: {report['replay']['input_acquisition_kind']} "
        "(derived replay; not a new trial)"
    )
    lines.append(
        f"baseline: {pair['baseline_run_id']} · build "
        f"{pair['baseline_build']['id']} rev {pair['baseline_build']['revision']}"
    )
    lines.append(
        f"candidate: {pair['candidate_run_id']} · build "
        f"{pair['candidate_build']['id']} rev {pair['candidate_build']['revision']}"
    )
    changes = pair["declared_changes"]
    if changes:
        rendered = []
        for item in changes:
            text = (
                f"{item['field']} {item['baseline']!r} -> {item['candidate']!r}"
            )
            if item.get("reason"):
                text += f" ({item['reason']})"
            rendered.append(text)
        lines.append("declared changes: " + "; ".join(rendered))
    else:
        lines.append("declared changes: none")
    lines.append("")

    for name in ("startup_ms", "rebuffer_ms", "dropped_frames"):
        if name not in report["metrics"]:
            continue
        metric = report["metrics"][name]
        unit = metric["unit"]
        base = _side_text(metric["baseline"], unit)
        cand = _side_text(metric["candidate"], unit)
        if metric["status"] == "ok":
            delta = metric["delta"]
            sign = "+" if delta > 0 else ""
            delta_text = f"{sign}{delta} {unit}"
        else:
            delta_text = "n/a"
        lines.append(
            f"metric {name} ({unit}): baseline {base} -> candidate {cand} · "
            f"delta {delta_text} · {metric['status']}"
        )
        base_exclusions = len(metric["baseline"].get("exclusions", []))
        cand_exclusions = len(metric["candidate"].get("exclusions", []))
        if base_exclusions or cand_exclusions:
            lines.append(
                f"  exclusions: baseline {base_exclusions}, candidate "
                f"{cand_exclusions} (see machine report)"
            )
        if metric["status"] != "ok" and metric.get("reason"):
            lines.append(f"  reason: {metric['reason']}")
    lines.append("")

    decision = report["decision"]
    lines.append(f"decision: {decision['outcome']} — {decision['summary']}")
    if decision["outcome"] == "inconclusive":
        lines.append(
            "validation: inputs are valid and comparable; missing or "
            "inconclusive evidence is not treated as success"
        )
    else:
        lines.append("validation: inputs valid and comparable")
    lines.append("limitations:")
    for limitation in report["limitations"]:
        lines.append(f"- {limitation}")
    return "\n".join(lines) + "\n"
