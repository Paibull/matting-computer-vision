import argparse
import math
import os
from pathlib import Path


def _print_outputs(output_dir: Path, full_experiment: bool) -> None:
    output_dir = output_dir.resolve()
    print(f"Hasil: {output_dir}")
    if full_experiment:
        outputs = {
            "result-grid": "set_grids/all_sets_grid.png",
            "zoom": "set_grids/all_sets_zoom.png",
            "metric": "survey/glass_reconstruction_scores.csv",
            "metric-alpha": "alpha_scores.csv",
            "metric-lab": "survey/lab_before_after.csv",
            "metric-level": "pyramid_ablation_scores.csv",
            "ablation-level": "pyramid_ablation.png",
            "survey": "survey/votes.csv",
            "survey-images": "survey/survey_images.zip",
            "failure-cases": "failure_cases",
        }
    else:
        outputs = {
            "result-grid": "comparison.png",
            "zoom": "edge_zoom.png",
            "alpha-matte": "alpha.png",
            "foreground": "foreground.png",
            "metric-lab": "lab_scores.csv",
        }
    outputs.update({"ablation-feathering": "ablation.png", "config": "config.json"})
    for label, filename in outputs.items():
        print(f"{label}: {output_dir / filename}")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Jalankan eksperimen matting dengan foto bawaan repo, atau gunakan foto dan mask sendiri."
    )
    parser.add_argument("--image", type=Path, help="Foto objek")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--mask", type=Path, help="Binary mask seukuran foto objek")
    source.add_argument("--trimap", type=Path, help="PNG 0/128/255. Resolusi mengikuti trimap, tanpa erosion dan dilation ulang.")
    parser.add_argument("--background", type=Path, help="Foto latar target")
    parser.add_argument("--output-dir", type=Path, help="Folder keluaran baru (default: results/runs/<run>)")
    parser.add_argument("--working-max-side", type=int, default=384, help="Sisi terpanjang dalam piksel")
    parser.add_argument("--radius", type=int, default=3, help="Radius trimap dalam piksel kerja")
    parser.add_argument("--feather-sigma", type=float, default=1.0, help="Sigma Gaussian feathering")
    parser.add_argument("--pyramid-levels", type=int, default=5, help="Jumlah level Laplacian pyramid")
    args = vars(parser.parse_args())

    inputs = (args["image"], args["mask"] or args["trimap"], args["background"])
    if any(inputs) and not all(inputs):
        parser.error("Demo memerlukan --image, --background, dan salah satu dari --mask atau --trimap.")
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
    try:
        from matting_pipeline import run_experiment

        _print_outputs(run_experiment(options), full_experiment=not any(inputs))
    except (OSError, ValueError) as error:
        parser.exit(1, f"Gagal: {error}\n")


if __name__ == "__main__":
    main()
