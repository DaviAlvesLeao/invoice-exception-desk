"""Command line entry point: `datagen --out data`."""

import argparse
from collections.abc import Sequence
from pathlib import Path

from datagen.dataset import DEFAULT_SEED, build_dataset, write_dataset


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="datagen", description="Generate the synthetic dataset.")
    parser.add_argument("--out", type=Path, default=Path("data"))
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    args = parser.parse_args(argv)

    erp, keys = build_dataset(args.seed)
    try:
        write_dataset(erp, keys, args.out)
    except (FileExistsError, ValueError) as error:
        parser.error(str(error))
    print(f"Wrote {len(keys)} invoices to {args.out} (seed {args.seed})")
