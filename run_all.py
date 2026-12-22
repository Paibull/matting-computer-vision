import argparse
import math
import os
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Jalankan eksperimen matting dengan foto bawaan repo, atau gunakan foto dan mask sendiri."
    )
    parser.add_argument("--image", type=Path, help="Foto objek")
    parser.add_argument("--mask", type=Path, help="Mask hitam-putih seukuran foto objek")
    parser.add_argument("--background", type=Path, help="Foto latar target")
    parser.add_argument("--output-dir", type=Path, help="Folder keluaran baru (default: results/<run>)")
    parser.add_argument("--working-max-side", type=int, default=384, help="Sisi terpanjang dalam piksel")
    parser.add_argument("--radius", type=int, default=3, help="Radius trimap dalam piksel kerja")
    parser.add_argument("--feather-sigma", type=float, default=1.0, help="Sigma Gaussian feathering")
    parser.add_argument("--pyramid-levels", type=int, default=5, help="Jumlah level Laplacian")
    args = vars(parser.parse_args())

    custom_inputs = [args[key] is not None for key in ("image", "mask", "background")]
    if any(custom_inputs) and not all(custom_inputs):
        parser.error("Gunakan --image, --mask, dan --background bersama-sama untuk demo.")
    for key in ("working_max_side", "radius", "pyramid_levels"):
        if args[key] < 1:
            parser.error(f"--{key.replace('_', '-')} harus minimal 1.")
    sigma = args["feather_sigma"]
    if not math.isfinite(sigma) or sigma < 0:
        parser.error("--feather-sigma harus berhingga dan tidak negatif.")
    output_dir = args["output_dir"]
    if output_dir is not None and output_dir.exists():
        parser.error(f"Folder keluaran sudah ada: {output_dir}")

    options = {key: value for key, value in args.items() if value is not None}
    os.environ.setdefault("MPLBACKEND", "Agg")
    from matting_pipeline import run_experiment

    try:
        run_experiment(**options)
    except (OSError, ValueError) as error:
        parser.exit(1, f"Gagal: {error}\n")


if __name__ == "__main__":
    main()
