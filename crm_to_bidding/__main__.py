"""Run the whole pipeline.

python -m crm_to_bidding
python -m crm_to_bidding --as-of 2026-03-31 --out reports/march
python -m crm_to_bidding --data path/to/your/csv/files
"""

from __future__ import annotations

import argparse
import copy
import sys
from datetime import date, timedelta
from pathlib import Path

from . import bid_stage, contract, history, reconcile, report, upload, values
from .data import DATA_DIR, ROOT, load, load_config
from .rates import NotEnoughHistory


def run(data_dir: Path, as_of: date | None, config: dict, sent: Path | None = None) -> dict:
    data = load(data_dir, as_of)
    current = values.compute(data, config)
    earlier = (data.as_of - timedelta(days=config["change_rule"]["compare_with_days_ago"])).date()
    earlier_data = load(data_dir, earlier)
    try:
        previous = values.compute(earlier_data, config)
    except NotEnoughHistory:
        previous = None  # the data starts too recently to have earlier values
    sensitivity = {}
    for multiplier in (0.5, 2.0):
        variant = copy.deepcopy(config)
        variant["rates"]["strength_multiplier"] = multiplier
        sensitivity[multiplier] = values.compute(data, variant)
    in_platform = history.read_sent_values(sent) if sent else previous
    changes = history.apply_change_rule(current, in_platform, config)
    # With no file of sent values there is nothing in the platform to protect:
    # send today's values, and show the change rule as a simulation only.
    for r in changes["rows"]:
        if not sent:
            r["send"] = r["value"]
            r["action"] = "first send"
    to_send = {
        (r["stage"], r["market"], r["tier"], r["email_type"]): r["send"] for r in changes["rows"]
    }
    capture = reconcile.click_id_capture(data, config)
    tags = reconcile.tag_against_crm(data, config)
    return dict(
        config=config,
        data=data,
        values=current,
        sensitivity=sensitivity,
        bid_stage=bid_stage.recommend(data, config),
        capture=capture,
        power=reconcile.detection_power(capture, config),
        tags=tags,
        euros=reconcile.in_euros(data, current, capture, tags, config),
        upload=upload.build(data, current, config, to_send),
        changes=changes,
        compared_with="sent" if sent else "recomputed",
        backtest=history.backtest(data, previous, earlier_data.as_of, config) if previous else None,
        channels=history.by_channel(data, current, config),
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="crm_to_bidding", description=__doc__.splitlines()[0])
    parser.add_argument("--data", type=Path, default=DATA_DIR, help="folder with the CSV files")
    parser.add_argument("--as-of", type=date.fromisoformat, help="use only data up to this day")
    parser.add_argument("--out", type=Path, default=ROOT / "reports", help="where to write")
    parser.add_argument(
        "--sent",
        type=Path,
        help="values.csv of the run whose values are in the platform now; "
        "without it, today's values are compared with those recomputed 91 days ago",
    )
    args = parser.parse_args(argv)

    errors = contract.validate(args.data)
    if errors:
        print(f"The data does not meet the contract ({len(errors)} problems):")
        for error in errors:
            print(f"  {error}")
        return 1

    config = load_config()
    try:
        results = run(args.data, args.as_of, config, args.sent)
    except NotEnoughHistory as error:
        print(f"Not enough history: {error}")
        return 1
    problems = [e for r in results["upload"]["requests"] for e in upload.validate_request(r)]
    if problems:
        print("The upload file breaks Google's rules:")
        for problem in problems:
            print(f"  {problem}")
        return 1
    report.write(results, args.out, args.data / "ground_truth.json")

    alarms = [m for m, r in results["capture"].items() if r["alarm_week"] is not None]
    flagged = sorted({t["platform"] for t in results["tags"] if t["flagged"]})
    events = sum(v["events"] for v in results["upload"]["summary"].values())
    print(f"Data up to {results['values'].as_of}: {len(results['data'].leads):,} leads")
    print(f"Values for {len(results['values'].cells)} segments written to values.csv")
    print(f"Click-ID alarm: {', '.join(alarms) if alarms else 'none'}")
    print(f"Platforms claiming more than the CRM holds: {', '.join(flagged) or 'none'}")
    print(f"Upload file: {events} events in {len(results['upload']['requests'])} requests, valid")
    print(f"Report: {args.out / 'report.md'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
