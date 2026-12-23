"""Pipeline CLI untuk eksperimen matting dan compositing."""

import json
from dataclasses import dataclass
from datetime import datetime
from importlib.metadata import version
from pathlib import Path
from shutil import make_archive
from typing import Literal

import cv2
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from numpy.typing import NDArray
from PIL import Image as GridImage
from pymatting import estimate_alpha_cf, estimate_foreground_ml
from skimage.metrics import peak_signal_noise_ratio, structural_similarity

PROJECT_DIR = Path(__file__).resolve().parent
RAW = PROJECT_DIR / "data" / "raw"
Image = NDArray[np.uint8]
Rectangle = tuple[int, int, int, int]

SURVEY_SEED = 42
SURVEY_SIGMA = 0.8
SURVEY_LEVELS = 3
PYRAMID_ABLATION_LEVELS = (1, 2, 3, 5)


def save_image(path: Path, image: Image) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not cv2.imwrite(str(path), image):
        raise OSError(f"Gagal menyimpan: {path}")


def _record_path(path: Path) -> str:
    resolved = path.resolve()
    return (resolved.relative_to(PROJECT_DIR) if resolved.is_relative_to(PROJECT_DIR) else resolved).as_posix()


class MaskBuilder:
    def __init__(self, image: Image) -> None:
        self.image = image
        self.height, self.width = image.shape[:2]

    @classmethod
    def from_path(cls, path: Path) -> "MaskBuilder":
        image = cv2.imread(str(path))
        if image is None:
            raise ValueError(f"Foto tidak dapat dibaca: {path}")
        return cls(image)

    def from_mask(self, path: Path) -> Image:
        mask = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
        if mask is None or mask.shape != (self.height, self.width):
            raise ValueError("Mask harus dapat dibaca dan berukuran sama dengan foto")
        _, mask = cv2.threshold(mask, 127, 255, cv2.THRESH_BINARY)
        return mask

    def from_threshold(
        self, rect: Rectangle, threshold: int, polarity: Literal["dark", "bright"]
    ) -> Image:
        if not 0 <= threshold <= 255:
            raise ValueError("Threshold harus berada dalam rentang 0–255")
        if polarity not in ("dark", "bright"):
            raise ValueError("Polarity harus 'dark' atau 'bright'")
        x, y, width, height = self._validate_rect(rect)
        region = self.image[y:y + height, x:x + width]
        gray = cv2.cvtColor(region, cv2.COLOR_BGR2GRAY)
        mode = cv2.THRESH_BINARY_INV if polarity == "dark" else cv2.THRESH_BINARY
        _, selection = cv2.threshold(gray, threshold, 255, mode)
        mask = np.zeros((self.height, self.width), dtype=np.uint8)
        mask[y:y + height, x:x + width] = selection
        return mask

    def _validate_rect(self, rect: Rectangle) -> Rectangle:
        x, y, width, height = rect
        if (
            x < 0 or y < 0 or width <= 0 or height <= 0
            or x + width > self.width or y + height > self.height
        ):
            raise ValueError(
                f"Kotak harus berada di dalam gambar {self.width}x{self.height}"
            )
        return x, y, width, height


class TrimapBuilder:
    def __init__(self, radius: int = 5) -> None:
        if radius < 1:
            raise ValueError("Radius harus minimal 1 piksel")
        self.radius = radius

    def build(self, mask: Image) -> Image:
        size = 2 * self.radius + 1
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (size, size))
        sure_foreground = cv2.erode(mask, kernel)
        expanded = cv2.dilate(mask, kernel)
        trimap = np.full(mask.shape, 128, dtype=np.uint8)
        trimap[expanded == 0] = 0
        trimap[sure_foreground == 255] = 255
        return trimap


def read_trimap(photo: Image, path: Path) -> tuple[Image, Image]:
    trimap = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
    if trimap is None or set(np.unique(trimap)) != {0, 128, 255}:
        raise ValueError("Trimap harus berisi ketiga nilai: 0 (latar), 128 (belum pasti), 255 (objek).")
    height, width = trimap.shape
    ph, pw = photo.shape[:2]
    if abs(width * ph - height * pw) > max(ph, pw):
        raise ValueError("Rasio lebar dan tinggi trimap harus sama dengan foto objek.")
    working = cv2.resize(photo, (width, height), interpolation=cv2.INTER_AREA)
    return working, trimap


class ClosedFormMatting:
    def estimate(self, image_bgr, trimap):
        image_rgb = cv2.cvtColor(image_bgr, cv2.COLOR_BGR2RGB).astype(np.float64) / 255.0
        trimap_float = trimap.astype(np.float64) / 255.0
        alpha = estimate_alpha_cf(image_rgb, trimap_float)
        foreground = estimate_foreground_ml(image_rgb, alpha)
        return np.clip(foreground, 0.0, 1.0).astype(np.float32), alpha.astype(np.float32)


@dataclass(frozen=True)
class SurveyCutout:
    foreground: NDArray[np.float32]
    alpha: NDArray[np.float32]
    extent: int
    region: tuple[slice, slice]
    trimap: Image
    source_luma: Image | None


def estimate_cutout(working, trimap, capture_shadow=False):
    height, width = trimap.shape
    x, y, w, h = cv2.boundingRect(trimap)
    margin = 24
    region = (
        slice(max(0, y - margin), min(height, y + h + margin)),
        slice(max(0, x - margin), min(width, x + w + margin)),
    )
    foreground, alpha = ClosedFormMatting().estimate(working[region], trimap[region])
    luma = cv2.cvtColor(working, cv2.COLOR_BGR2GRAY) if capture_shadow else None
    return SurveyCutout(foreground, alpha, max(w, h), region, trimap, luma)


class Compositor:
    @staticmethod
    def feather(alpha, sigma):
        if sigma <= 0:
            return alpha
        return cv2.GaussianBlur(alpha, (0, 0), sigmaX=sigma, sigmaY=sigma)

    @classmethod
    def alpha_blend(cls, foreground, background, alpha, sigma):
        weight = cls.feather(alpha, sigma)[..., None]
        return np.clip(weight * foreground + (1 - weight) * background, 0, 1)

    @staticmethod
    def laplacian_blend(foreground, background, alpha, levels):
        foreground_gaussian = [foreground]
        background_gaussian = [background]
        alpha_gaussian = [alpha]
        for _ in range(levels):
            foreground_gaussian.append(cv2.pyrDown(foreground_gaussian[-1]))
            background_gaussian.append(cv2.pyrDown(background_gaussian[-1]))
            alpha_gaussian.append(cv2.pyrDown(alpha_gaussian[-1]))

        blended_pyramid = []
        for level in range(levels):
            height, width = foreground_gaussian[level].shape[:2]
            size = (width, height)
            foreground_laplacian = foreground_gaussian[level] - cv2.pyrUp(
                foreground_gaussian[level + 1], dstsize=size
            )
            background_laplacian = background_gaussian[level] - cv2.pyrUp(
                background_gaussian[level + 1], dstsize=size
            )
            weight = alpha_gaussian[level][..., None]
            blended_pyramid.append(
                weight * foreground_laplacian + (1 - weight) * background_laplacian
            )

        weight = alpha_gaussian[-1][..., None]
        result = weight * foreground_gaussian[-1] + (1 - weight) * background_gaussian[-1]
        for level in range(levels - 1, -1, -1):
            height, width = blended_pyramid[level].shape[:2]
            result = cv2.pyrUp(result, dstsize=(width, height)) + blended_pyramid[level]
        return np.clip(result, 0, 1)


class LabHarmonizer:
    @staticmethod
    def _lab(image):
        return cv2.cvtColor(image.astype(np.float32, copy=False), cv2.COLOR_RGB2LAB)

    @classmethod
    def apply(cls, foreground, background, alpha):
        fg_region = alpha >= 0.95
        bg_region = alpha <= 0.05
        if not fg_region.any() or not bg_region.any():
            raise ValueError("Alpha harus memiliki area foreground dan background")

        foreground_lab = cls._lab(foreground)
        fg_values = foreground_lab[fg_region]
        bg_values = cls._lab(background)[bg_region]
        fg_mean, fg_std = fg_values.mean(axis=0), fg_values.std(axis=0)
        bg_mean, bg_std = bg_values.mean(axis=0), bg_values.std(axis=0)

        adjusted_lab = (foreground_lab - fg_mean) * (bg_std / np.maximum(fg_std, 1e-6)) + bg_mean
        adjusted_lab[..., 0] = np.clip(adjusted_lab[..., 0], 0, 100)
        adjusted_lab[..., 1:] = np.clip(adjusted_lab[..., 1:], -128, 127)
        adjusted = np.clip(cv2.cvtColor(adjusted_lab, cv2.COLOR_LAB2RGB), 0, 1)
        adjusted_values = cls._lab(adjusted)[fg_region]
        rows = []
        for condition, mean, std in (
            ("Sebelum", fg_mean, fg_std),
            ("Sesudah", adjusted_values.mean(axis=0), adjusted_values.std(axis=0)),
        ):
            for i, channel in enumerate(("L", "a", "b")):
                rows.append({
                    "Kondisi": condition,
                    "Kanal": channel,
                    "Mean FG": mean[i],
                    "Mean BG": bg_mean[i],
                    "Mean difference": abs(mean[i] - bg_mean[i]),
                    "Std FG": std[i],
                    "Std BG": bg_std[i],
                    "Std difference": abs(std[i] - bg_std[i]),
                })
        return adjusted, rows


def object_region(alpha, padding=12):
    x, y, width, height = cv2.boundingRect((alpha > 0.05).astype(np.uint8))
    return (
        slice(max(0, y - padding), min(alpha.shape[0], y + height + padding)),
        slice(max(0, x - padding), min(alpha.shape[1], x + width + padding)),
    )


def score_alpha_crops(estimate, trimap, crops):
    rows = []
    for crop in crops:
        path = crop["path"]
        reference = cv2.imread(str(path), cv2.IMREAD_UNCHANGED)
        if reference is None or reference.shape != (200, 200) or reference.dtype != np.uint8:
            raise ValueError(f"Alpha reference harus berupa grayscale 8-bit 200 × 200 piksel: {path}")
        x, y = crop["x"], crop["y"]
        region = (slice(y, y + 200), slice(x, x + 200))
        prediction = estimate[region]
        unknown = trimap[region] == 128
        if prediction.shape != reference.shape or not unknown.any():
            raise ValueError(f"Crop harus berada dalam gambar dan memuat unknown region: {path}")
        difference = prediction[unknown] - reference[unknown].astype(np.float64) / 255.0
        rows.append({
            "Acuan": path.name,
            "X": x,
            "Y": y,
            "Unknown pixels": np.count_nonzero(unknown),
            "SAD": np.abs(difference).sum(),
            "MSE": np.mean(difference ** 2),
        })
    return pd.DataFrame(rows)


class ImageMetrics:
    def __init__(self):
        import lpips
        import torch

        self.torch = torch
        self.perceptual = lpips.LPIPS(net="squeeze", verbose=False).eval()

    def compare(self, reference, result):
        reference_tensor = self.torch.from_numpy(
            np.ascontiguousarray(reference.transpose(2, 0, 1))
        ).unsqueeze(0)
        result_tensor = self.torch.from_numpy(
            np.ascontiguousarray(result.transpose(2, 0, 1))
        ).unsqueeze(0)
        with self.torch.no_grad():
            perceptual_score = self.perceptual(reference_tensor, result_tensor, normalize=True).item()
        return {
            "PSNR": peak_signal_noise_ratio(reference, result, data_range=1.0),
            "SSIM": structural_similarity(reference, result, channel_axis=2, data_range=1.0),
            "LPIPS": perceptual_score,
        }


def save_pyramid_ablation(candidates, reference, regions, compare, output_dir):
    rows = []
    for level, candidate in candidates:
        image = np.rint(candidate * 255).astype(np.float32) / 255
        for scope, region in regions.items():
            rows.append({"Level": level, "Wilayah": scope, **compare(reference[region], image[region])})
    scores = pd.DataFrame(rows)
    scores.to_csv(output_dir / "pyramid_ablation_scores.csv", index=False)

    area = scores.loc[scores["Wilayah"] == "Area gelas"]
    metrics = {"PSNR": "PSNR (dB) ↑", "SSIM": "SSIM ↑", "LPIPS": "LPIPS ↓"}
    fig, axes = plt.subplots(1, 3, figsize=(10, 3.2), sharex=True, layout="constrained")
    fig.suptitle("Ablation level Laplacian · Area gelas (set 06)", fontweight="semibold")
    for axis, (metric, title) in zip(axes, metrics.items(), strict=True):
        axis.plot(area["Level"], area[metric], marker="o")
        axis.set(ylabel=title, xlabel="Level Laplacian", xticks=area["Level"].to_numpy())
        axis.grid(alpha=0.25)
    fig.savefig(output_dir / "pyramid_ablation.png", dpi=120)
    plt.close(fig)
    return scores


class Ablation:
    @staticmethod
    def boundary_gradient(image, alpha):
        foreground_mask = (alpha >= 0.5).astype(np.uint8)
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
        boundary = cv2.morphologyEx(foreground_mask, cv2.MORPH_GRADIENT, kernel) > 0
        gray = cv2.cvtColor(image.astype(np.float32), cv2.COLOR_RGB2GRAY)
        gradient_x = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
        gradient_y = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
        return float(np.hypot(gradient_x, gradient_y)[boundary].mean())


def polygon(canvas, points):
    cv2.fillPoly(canvas, [np.array(points, dtype=np.int32)], 255)


def line(canvas, points, width):
    cv2.polylines(canvas, [np.array(points, dtype=np.int32)], False, 255, width)


def kernel(radius):
    return cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * radius + 1,) * 2)


@dataclass(frozen=True)
class SurveyCase:
    case_id: str
    title: str
    source: str
    background: str
    object_extent: int | None
    background_center_y: float = 0.5
    object_center: tuple[float, float] = (0.5, 0.5)
    shadow_outline: tuple[tuple[float, float], ...] = ()


SURVEY_CASES = (
    SurveyCase("set_01", "Plastik — meja gelap", "fg_plastik_latar_gelap", "bg_meja_gelap", 380, 0.37),
    SurveyCase("set_02", "Plastik — keset", "fg_plastik_latar_gelap", "bg_keset", 380),
    SurveyCase("set_03", "Earphone — meja gelap", "fg_earphone", "bg_meja_gelap", 440, 0.37),
    SurveyCase("set_04", "Kabel USB — kain", "fg_kabel_usb", "bg_kain", 335, 0.44),
    SurveyCase("set_05", "Lanyard — lantai terang", "fg_lanyard", "bg_lantai_terang", 350, 0.76, (0.45, 0.59)),
    SurveyCase(
        "set_06", "Gelas — meja terang", "fg_gelas", "bg_meja_terang_gelas", None, 0.51,
        shadow_outline=(
            (0.200, 0.535), (0.266, 0.495), (0.360, 0.460), (0.466, 0.464),
            (0.524, 0.501), (0.511, 0.545), (0.458, 0.574), (0.397, 0.610),
            (0.350, 0.647), (0.300, 0.655), (0.236, 0.638), (0.188, 0.607),
            (0.178, 0.571),
        ),
    ),
)


def apply_captured_shadow(
    background: NDArray[np.float32],
    source_luma: Image,
    trimap: Image,
    outline: tuple[tuple[float, float], ...],
) -> NDArray[np.float32]:
    height, width = background.shape[:2]
    size = (width, height)
    source = cv2.resize(source_luma, size, interpolation=cv2.INTER_LINEAR)
    target = cv2.cvtColor(background, cv2.COLOR_RGB2GRAY)
    available = cv2.resize(trimap, size, interpolation=cv2.INTER_NEAREST) == 0
    mask = np.zeros((height, width), dtype=np.uint8)
    polygon = np.rint(np.asarray(outline) * (width - 1, height - 1)).astype(np.int32)
    cv2.fillPoly(mask, [polygon], 1)
    ratio = source / (255 * np.maximum(target, 0.05))
    exposure = np.median(ratio[available & (mask == 0) & (target > 0.12)])
    loss = np.clip(1 - ratio / exposure - 0.015, 0, 0.45)
    loss *= available & (mask != 0)
    loss = cv2.GaussianBlur(loss, (0, 0), sigmaX=1.5)
    return background * (1 - loss[..., None])


def _prepare_scene(case, cutout, canvas_size=640):
    background_path = RAW / f"{case.background}.jpg"
    photo = MaskBuilder.from_path(background_path).image
    height, width = photo.shape[:2]

    if case.object_extent is None:
        canvas_shape = (canvas_size, round(canvas_size * height / width))
        trimap_height, trimap_width = cutout.trimap.shape
        scale_x = canvas_shape[0] / trimap_width
        scale_y = canvas_shape[1] / trimap_height
        y, x = cutout.region
        transform = np.array([
            [scale_x, 0, x.start * scale_x],
            [0, scale_y, y.start * scale_y],
        ])
        alpha_canvas = cv2.warpAffine(cutout.alpha, transform, canvas_shape)
        foreground_canvas = cv2.warpAffine(
            cutout.foreground, transform, canvas_shape, borderMode=cv2.BORDER_REPLICATE
        )
    else:
        canvas_shape = (canvas_size, canvas_size)
        side = min(height, width)
        top = int(np.clip(round(case.background_center_y * height - side / 2), 0, height - side))
        left = (width - side) // 2
        photo = photo[top:top + side, left:left + side]
        scale = case.object_extent / cutout.extent
        size = (round(cutout.alpha.shape[1] * scale), round(cutout.alpha.shape[0] * scale))
        sampling = cv2.INTER_AREA if scale < 1 else cv2.INTER_LINEAR
        center_x, center_y = case.object_center
        x = round(center_x * canvas_size - size[0] / 2)
        y = round(center_y * canvas_size - size[1] / 2)
        borders = (y, canvas_size - size[1] - y, x, canvas_size - size[0] - x)
        alpha_canvas = cv2.copyMakeBorder(
            cv2.resize(cutout.alpha, size, interpolation=sampling),
            *borders, cv2.BORDER_CONSTANT, value=0,
        )
        foreground_canvas = cv2.copyMakeBorder(
            cv2.resize(cutout.foreground, size, interpolation=sampling),
            *borders, cv2.BORDER_REPLICATE,
        )
    background = cv2.resize(photo, canvas_shape, interpolation=cv2.INTER_AREA)
    background = cv2.cvtColor(background, cv2.COLOR_BGR2RGB).astype(np.float32) / 255
    if case.object_extent is None:
        frame_height, frame_width = alpha_canvas.shape
        top = int(np.clip(
            round(case.background_center_y * frame_height - frame_width / 2),
            0, frame_height - frame_width,
        ))
        bottom = top + frame_width
        tabletop = slice(top, bottom)
        harmonized, lab_rows = LabHarmonizer.apply(
            foreground_canvas[tabletop], background[tabletop], alpha_canvas[tabletop]
        )
        harmonized = cv2.copyMakeBorder(
            harmonized, top, frame_height - bottom, 0, 0, cv2.BORDER_REPLICATE
        )
    else:
        harmonized, lab_rows = LabHarmonizer.apply(foreground_canvas, background, alpha_canvas)
    if cutout.source_luma is not None:
        background = apply_captured_shadow(
            background, cutout.source_luma, cutout.trimap, case.shadow_outline
        )
    return foreground_canvas, background, alpha_canvas, harmonized, lab_rows


def _save_set_grids(directory, case, working, cutout, mask, target, case_alpha, candidates):
    source_rgb = cv2.cvtColor(working, cv2.COLOR_BGR2RGB)
    alpha = np.zeros_like(cutout.trimap, dtype=np.float32)
    alpha[cutout.region] = cutout.alpha
    isolated = np.full((*alpha.shape, 3), 0.9, dtype=np.float32)
    isolated[cutout.region] += (cutout.foreground - 0.9) * cutout.alpha[..., None]

    mask_title = "Binary mask"
    if mask is None:
        mask = cutout.trimap == 255
        mask_title = "FG pasti dari trimap"
    source_panels = (
        ("Foto objek / acuan" if case.object_extent is None else "Foto objek", source_rgb),
        (mask_title, mask),
        ("Trimap", cutout.trimap),
        ("Alpha matte", alpha),
        ("Objek tanpa latar", isolated),
    )

    directory.mkdir(exist_ok=True)
    full = (slice(None), slice(None))
    for suffix, caption, source_area, target_area in (
        ("grid", "Pipeline dan hasil composite", full, full),
        ("zoom", "Zoom objek dan batas", cutout.region, object_region(case_alpha)),
    ):
        fig = plt.figure(figsize=(13, 7.5), layout="constrained")
        fig.suptitle(f"Eksperimen {case.case_id[-2:]} · {case.title}\n{caption}", fontweight="bold")
        top, bottom = fig.add_gridspec(2, 1, height_ratios=(1, 1.25))
        top_panels = [(title, image[source_area]) for title, image in source_panels]
        top_panels.append(("Latar", target[target_area]))
        bottom_panels = [(title, image[target_area]) for title, image in candidates.items()]
        for slot, panels in ((top, top_panels), (bottom, bottom_panels)):
            axes = slot.subgridspec(1, len(panels))
            for col, (title, image) in enumerate(panels):
                axis = fig.add_subplot(axes[0, col])
                limit = 255 if image.dtype == np.uint8 else 1
                axis.imshow(image, cmap="gray", vmin=0, vmax=limit, interpolation="nearest")
                axis.set_title(title, fontsize=10)
                axis.axis("off")
        fig.savefig(directory / f"{case.case_id}_{suffix}.png", dpi=110)
        plt.close(fig)


def _save_all_set_grid(directory: Path, view: str) -> Path:
    with GridImage.open(directory / f"{SURVEY_CASES[0].case_id}_{view}.png") as first:
        width, height = first.size

    columns = 2
    rows = (len(SURVEY_CASES) + columns - 1) // columns
    gap = 18
    overview = GridImage.new(
        "RGB", (columns * (width + gap) + gap, rows * (height + gap) + gap), "#e8eaed"
    )
    for index, case in enumerate(SURVEY_CASES):
        row, col = divmod(index, columns)
        with GridImage.open(directory / f"{case.case_id}_{view}.png") as grid:
            overview.paste(grid, (gap + col * (width + gap), gap + row * (height + gap)))

    path = directory / f"all_sets_{view}.png"
    overview.save(path)
    return path


def summarize_responses(path: Path, assignments: pd.DataFrame) -> pd.DataFrame:
    keys = ["case_id", "choice"]
    columns = ["respondent_id", *keys]
    responses = pd.read_csv(path, dtype=str)
    if not set(columns).issubset(responses.columns):
        raise ValueError("CSV memerlukan kolom respondent_id, case_id, dan choice")
    if responses[columns].isna().any().any() or responses.duplicated(columns[:2]).any():
        raise ValueError("Setiap responden harus memberikan satu pilihan per set")
    evaluated = responses.merge(assignments, on=keys, how="left", validate="many_to_one")
    if evaluated["method"].isna().any():
        raise ValueError("ID set atau pilihan tidak cocok dengan kunci survei")
    if not evaluated.groupby("respondent_id").size().eq(assignments["case_id"].nunique()).all():
        raise ValueError("Setiap responden harus mengisi seluruh set")
    votes = evaluated.groupby(["case_id", "method"]).size().reset_index(name="Suara")
    summary = assignments[["case_id", "method"]].merge(votes, how="left")
    summary["Suara"] = summary["Suara"].fillna(0).astype(int)
    return summary


def run_experiment(options: dict) -> Path:
    image_path = options.get("image", RAW / "fg_objek_putih.jpg")
    background_path = options.get("background", RAW / "bg_keset.jpg")
    mask_path = options.get("mask")
    reference_path = options.get("reference")  # Opsional: foto acuan sejajar dengan latar sasaran.
    trimap_path = options.get("trimap")
    working_max_side = options.get("working_max_side", 384)
    radius = options.get("radius", 3)
    feather_sigma = options.get("feather_sigma", 1.0)
    pyramid_levels = options.get("pyramid_levels", 5)
    rectangle = (780, 1600, 800, 800)  # x, y, lebar, tinggi pada foto asli
    threshold = 185
    polarity = "bright"

    if mask_path is not None and trimap_path is not None:
        raise ValueError("Pilih satu masukan: mask atau trimap.")
    run_survey = mask_path is None and trimap_path is None
    respondents_path = PROJECT_DIR / "data/survey_responses.csv" if run_survey else None
    run_id = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    output_dir = options.get("output_dir", PROJECT_DIR / "results" / "runs" / run_id)

    # Mask dan trimap
    mask_builder = MaskBuilder.from_path(image_path)
    if trimap_path is None:
        mask = (
            mask_builder.from_threshold(rectangle, threshold, polarity)
            if mask_path is None else mask_builder.from_mask(mask_path)
        )
        height, width = mask_builder.image.shape[:2]
        scale = min(1.0, working_max_side / max(height, width))
        working_size = (max(1, round(width * scale)), max(1, round(height * scale)))
        working_image = cv2.resize(mask_builder.image, working_size, interpolation=cv2.INTER_AREA)
        working_mask = cv2.resize(mask, working_size, interpolation=cv2.INTER_NEAREST)
        save_image(output_dir / "mask.png", working_mask)

    if trimap_path is None:
        trimap = TrimapBuilder(radius).build(working_mask)
        if set(np.unique(trimap)) != {0, 128, 255}:
            raise ValueError(
                "Trimap tidak memiliki ketiga wilayah. Periksa mask, radius, atau ukuran pemrosesan."
            )
    else:
        working_image, trimap = read_trimap(mask_builder.image, trimap_path)
        working_size = trimap.shape[::-1]
    save_image(output_dir / "trimap.png", trimap)

    # Alpha matte dan warna objek
    if trimap_path is None:
        foreground, alpha = ClosedFormMatting().estimate(working_image, trimap)
    else:
        cutout = estimate_cutout(working_image, trimap)
        foreground = np.zeros(working_image.shape, dtype=np.float32)
        alpha = np.zeros(trimap.shape, dtype=np.float32)
        foreground[cutout.region] = cutout.foreground
        alpha[cutout.region] = cutout.alpha
        working_mask = (alpha >= 0.5).astype(np.uint8) * 255
        save_image(output_dir / "mask.png", working_mask)

    alpha_u8 = np.rint(alpha * 255).astype(np.uint8)
    save_image(output_dir / "alpha.png", alpha_u8)
    foreground_u8 = np.rint(foreground * 255).astype(np.uint8)
    save_image(output_dir / "foreground.png", np.dstack((foreground_u8[..., ::-1], alpha_u8)))

    # Composite dan Lab harmonization
    background_original = cv2.imread(str(background_path))
    if background_original is None:
        raise FileNotFoundError(f"Latar tidak dapat dibaca: {background_path}")
    background_resized = cv2.resize(background_original, working_size, interpolation=cv2.INTER_AREA)
    background = cv2.cvtColor(background_resized, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0

    alpha_result = Compositor.alpha_blend(foreground, background, alpha, feather_sigma)
    laplacian_result = Compositor.laplacian_blend(foreground, background, alpha, pyramid_levels)

    harmonized_foreground, lab_rows = LabHarmonizer.apply(foreground, background, alpha)
    alpha_harmonized = Compositor.alpha_blend(harmonized_foreground, background, alpha, feather_sigma)
    laplacian_harmonized = Compositor.laplacian_blend(
        harmonized_foreground, background, alpha, pyramid_levels
    )
    results = {
        "Alpha blending": alpha_result,
        "Laplacian pyramid": laplacian_result,
        "Alpha + Lab": alpha_harmonized,
        "Laplacian + Lab": laplacian_harmonized,
    }
    lab_scores = pd.DataFrame(lab_rows)
    for name, image in results.items():
        filename = name.lower().replace(" + ", "_").replace(" ", "_") + ".png"
        image_bgr = cv2.cvtColor(np.round(image * 255).astype(np.uint8), cv2.COLOR_RGB2BGR)
        save_image(output_dir / filename, image_bgr)
    lab_scores.to_csv(output_dir / "lab_scores.csv", index=False)

    # Grid hasil dan detail tepi
    reference = None
    if reference_path is not None:
        reference_original = cv2.imread(str(reference_path))
        if reference_original is None or reference_original.shape != background_original.shape:
            raise ValueError("Foto acuan harus dapat dibaca dan berukuran sama dengan latar target")
        reference_resized = cv2.resize(reference_original, working_size, interpolation=cv2.INTER_AREA)
        reference = cv2.cvtColor(reference_resized, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0

    images = {
        "Objek asal": cv2.cvtColor(working_image, cv2.COLOR_BGR2RGB) / 255.0,
        "Latar target": background,
        **results,
    }
    if reference is not None:
        images["Acuan nyata"] = reference
    rows = (len(images) + 2) // 3
    fig, axes = plt.subplots(rows, 3, figsize=(12, 5 * rows))
    for axis in axes.flat:
        axis.axis("off")
    for axis, (title, image) in zip(axes.flat, images.items()):
        axis.imshow(image)
        axis.set_title(title)
    fig.tight_layout()
    fig.savefig(output_dir / "comparison.png", dpi=110)
    plt.close(fig)

    y_slice, x_slice = object_region(alpha)
    fig, axes = plt.subplots(1, len(results), figsize=(16, 5))
    for axis, (title, image) in zip(axes, results.items()):
        axis.imshow(image[y_slice, x_slice])
        axis.set_title(title)
        axis.axis("off")
    fig.tight_layout()
    fig.savefig(output_dir / "edge_zoom.png", dpi=110)
    plt.close(fig)

    # Evaluasi alpha matte dan composite
    if run_survey:
        annotation_dir = PROJECT_DIR / "data" / "alpha_crops"
        annotations = json.loads((annotation_dir / "annotations.json").read_text(encoding="utf-8"))
        alpha_source_path = PROJECT_DIR / annotations["source"]
        alpha_trimap_path = PROJECT_DIR / annotations["trimap"]
        alpha_photo = MaskBuilder.from_path(alpha_source_path).image
        alpha_size = tuple(annotations["working_size"])
        alpha_rgb = cv2.cvtColor(
            cv2.resize(alpha_photo, alpha_size, interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2RGB
        ).astype(np.float64) / 255.0
        evaluation_trimap = cv2.imread(str(alpha_trimap_path), cv2.IMREAD_GRAYSCALE)
        if evaluation_trimap is None or evaluation_trimap.shape != alpha_rgb.shape[:2]:
            raise ValueError(f"Ukuran trimap tidak cocok dengan gambar kerja: {alpha_trimap_path}")
        evaluation_alpha = estimate_alpha_cf(alpha_rgb, evaluation_trimap.astype(np.float64) / 255.0)
        evaluation_crops = [
            {"path": annotation_dir / crop["alpha"], "x": crop["x"], "y": crop["y"]}
            for crop in annotations["crops"]
        ]
        alpha_scores = score_alpha_crops(evaluation_alpha, evaluation_trimap, evaluation_crops)
        if not alpha_scores.empty:
            alpha_scores.to_csv(output_dir / "alpha_scores.csv", index=False)

    if reference is not None:
        metrics = ImageMetrics()
        composite_scores = pd.DataFrame([
            {"Metode": name, **metrics.compare(reference, image)} for name, image in results.items()
        ])
        composite_scores.to_csv(output_dir / "composite_scores.csv", index=False)

    # Ablation feathering
    ablation_rows = []
    for sigma in (0.0, 1.0, 2.0, 4.0):
        candidate = Compositor.alpha_blend(foreground, background, alpha, sigma)
        row = {"Sigma": sigma, "Mean edge gradient": Ablation.boundary_gradient(candidate, alpha)}
        if reference is not None:
            row.update(metrics.compare(reference, candidate))
        ablation_rows.append(row)
    ablation_scores = pd.DataFrame(ablation_rows)
    fig, axis = plt.subplots(figsize=(7, 4))
    axis.plot(ablation_scores["Sigma"], ablation_scores["Mean edge gradient"], marker="o")
    axis.set_xlabel("Sigma feathering")
    axis.set_ylabel("Mean edge gradient")
    axis.set_title("Feathering ablation")
    axis.grid(True, alpha=0.3)
    fig.tight_layout()
    fig.savefig(output_dir / "ablation.png", dpi=110)
    plt.close(fig)
    ablation_scores.to_csv(output_dir / "ablation_scores.csv", index=False)

    # Anotasi earphone
    if run_survey:
        outline = np.zeros((1568, 883), dtype=np.uint8)
        polygon(outline, [(247,813), (279,790), (320,779), (361,782), (386,791), (393,778), (409,767),
                (423,768), (435,779), (440,793), (490,781), (499,764), (512,759), (528,771), (537,788),
                (557,787), (573,797), (581,819), (577,844), (561,857), (541,856), (524,850), (514,855),
                (488,846), (445,856), (418,865), (398,875), (377,871), (355,858), (334,846), (318,839),
                (290,848), (270,862), (254,857)])
        for points, width in [
            ([(451,981), (432,988), (410,998), (385,1009), (359,1022), (338,1031), (317,1041), (294,1052),
                (271,1066), (253,1087), (246,1108)], 18),
            ([(525,784), (548,755), (566,720), (577,679), (576,639), (562,606), (539,585), (506,568), (466,561),
                (422,562), (377,566), (339,578), (309,601), (298,626), (292,658), (293,693), (300,726),
                (312,764), (320,807), (323,854), (334,902), (343,949), (341,996), (328,1039), (307,1070),
                (280,1095), (251,1113), (221,1108), (214,1080), (221,1056), (230,1033)], 13),
            ([(371,805), (343,793), (309,789), (282,795), (254,819), (230,855), (212,905), (202,950), (198,990),
                (201,1031), (210,1064), (219,1086)], 12),
            ([(365,853), (330,855), (299,864), (270,883), (246,912), (226,952), (219,997), (227,1038),
                (249,1074), (279,1106), (324,1129), (373,1139), (420,1136), (468,1125), (514,1104), (548,1075),
                (562,1035), (565,988), (553,946), (531,915), (503,884), (468,862), (432,850)], 12),
            ([(363,867), (324,873), (280,894), (252,920), (237,953), (232,990), (241,1024), (262,1059),
                (296,1089), (334,1109), (381,1113), (428,1109), (472,1094), (513,1071), (540,1037), (550,1002),
                (545,968), (527,936), (504,912), (473,888), (440,874), (403,867), (363,867)], 11),
            ([(485,868), (505,901), (520,940), (525,980), (520,1019), (509,1054), (487,1093), (460,1123),
                (427,1149), (389,1162), (349,1164), (312,1153), (285,1137), (265,1119)], 14),
            ([(458,836), (467,881), (472,923), (474,965), (472,1007), (455,1050), (433,1085), (405,1114),
                (371,1127), (339,1129)], 12),
            ([(426,878), (436,915), (450,946), (467,976), (489,1003), (516,1029), (539,1059), (546,1089),
                (535,1111), (509,1130), (474,1149), (436,1155), (390,1155), (351,1145)], 12),
            ([(333,907), (375,897), (415,901), (457,918), (483,941), (503,966), (506,997), (489,1022),
                (456,1048), (420,1072), (387,1095), (348,1111), (312,1116), (280,1112)], 11),
        ]:
            line(outline, points, width)
        polygon(outline, [(439,954), (460,948), (476,978), (467,989), (448,988), (432,971)])
        polygon(outline, [(541,1016), (560,1001), (573,1013), (571,1052), (563,1084), (545,1088), (536,1074)])

    if run_survey:
        ear_dir = output_dir / "earphone"
        ear_photo = MaskBuilder.from_path(RAW / "fg_earphone.jpg").image
        ear_mask = cv2.resize(outline, ear_photo.shape[1::-1], interpolation=cv2.INTER_NEAREST)
        ear_trimap = np.zeros_like(outline)
        ear_trimap[cv2.dilate(outline, kernel(7)) > 0] = 128
        ear_trimap[cv2.erode(outline, kernel(3)) > 0] = 255
        ear_trimap = cv2.resize(ear_trimap, (577, 1024), interpolation=cv2.INTER_NEAREST)
        save_image(ear_dir / "mask.png", ear_mask)
        save_image(ear_dir / "trimap.png", ear_trimap)
        ear_working, ear_guide = read_trimap(ear_photo, ear_dir / "trimap.png")
        ear = estimate_cutout(ear_working, ear_guide)
        ear_rgba = np.zeros((*ear_trimap.shape, 4), dtype=np.uint8)
        ear_rgba[ear.region] = np.rint(np.dstack([ear.foreground, ear.alpha]) * 255).astype(np.uint8)
        save_image(ear_dir / "alpha.png", ear_rgba[..., 3])
        save_image(ear_dir / "foreground.png", cv2.cvtColor(ear_rgba, cv2.COLOR_RGBA2BGRA))
        x, y, w, h = cv2.boundingRect(ear_rgba[..., 3])
        ear_crop = ear_rgba[y:y+h, x:x+w]
        save_image(ear_dir / "earphone.png", cv2.cvtColor(ear_crop, cv2.COLOR_RGBA2BGRA))

    # Composite untuk enam set survei
    if run_survey:
        survey_dir = output_dir / "survey"
        form_dir = survey_dir / "images"
        cutouts = {"fg_earphone": ear}
        working_sources = {"fg_earphone": ear_working}
        ear_mask_working = cv2.resize(ear_mask, ear_guide.shape[::-1], interpolation=cv2.INTER_NEAREST)
        if reference is None:
            metrics = ImageMetrics()
        generator = np.random.default_rng(SURVEY_SEED)
        assignment_rows = []
        survey_lab_rows = []
        glass_rows = []

        for case in SURVEY_CASES:
            if case.source not in cutouts:
                photo = MaskBuilder.from_path(RAW / f"{case.source}.jpg").image
                path = PROJECT_DIR / "data/survey_trimaps" / f"{case.source}.png"
                working, guide = read_trimap(photo, path)
                working_sources[case.source] = working
                cutouts[case.source] = estimate_cutout(working, guide, bool(case.shadow_outline))
            cutout = cutouts[case.source]
            placed, target, case_alpha, matched, case_lab_rows = _prepare_scene(case, cutout)
            candidates = {
                "Alpha blending": Compositor.alpha_blend(placed, target, case_alpha, SURVEY_SIGMA),
                "Laplacian pyramid": Compositor.laplacian_blend(placed, target, case_alpha, SURVEY_LEVELS),
                "Alpha + Lab": Compositor.alpha_blend(matched, target, case_alpha, SURVEY_SIGMA),
                "Laplacian + Lab": Compositor.laplacian_blend(matched, target, case_alpha, SURVEY_LEVELS),
            }
            _save_set_grids(
                output_dir / "set_grids", case, working_sources[case.source], cutout,
                ear_mask_working if case.source == "fg_earphone" else None, target, case_alpha, candidates,
            )
            survey_lab_rows.extend({"Set": case.case_id, "Objek — latar": case.title, **row} for row in case_lab_rows)
            height, width = case_alpha.shape
            glass_reference = None
            if case.case_id == "set_06":
                glass_path = RAW / f"{case.source}.jpg"
                glass_photo = MaskBuilder.from_path(glass_path).image
                glass_resized = cv2.resize(glass_photo, (width, height), interpolation=cv2.INTER_AREA)
                glass_reference = cv2.cvtColor(glass_resized, cv2.COLOR_BGR2RGB).astype(np.float32) / 255
                regions = {
                    "Seluruh citra": (slice(0, height), slice(0, width)),
                    "Area gelas": object_region(case_alpha),
                }
                baseline = candidates["Laplacian pyramid"]
                pyramid_candidates = (
                    (
                        level,
                        baseline if level == SURVEY_LEVELS else
                        Compositor.laplacian_blend(placed, target, case_alpha, level),
                    )
                    for level in PYRAMID_ABLATION_LEVELS
                )
                save_pyramid_ablation(pyramid_candidates, glass_reference, regions, metrics.compare, output_dir)
            figure, axes = plt.subplots(1, 4, figsize=(12, 3 * height / width + 0.65), layout="constrained")
            figure.suptitle(f"Eksperimen {case.case_id[-2:]} · {case.title}", fontweight="semibold")
            for axis, letter, method in zip(axes.flat, "ABCD", generator.permutation(list(candidates))):
                image = np.rint(candidates[method] * 255).astype(np.uint8)
                save_image(form_dir / case.case_id / f"{letter}.png", cv2.cvtColor(image, cv2.COLOR_RGB2BGR))
                if glass_reference is not None:
                    for scope, (ys, xs) in regions.items():
                        candidate = image[ys, xs].astype(np.float32) / 255
                        glass_rows.append({
                            "Set": case.case_id,
                            "Acuan": glass_path.name,
                            "Opsi": letter,
                            "Metode": method,
                            "Wilayah": scope,
                            "X": xs.start,
                            "Y": ys.start,
                            "Lebar": xs.stop - xs.start,
                            "Tinggi": ys.stop - ys.start,
                            **metrics.compare(glass_reference[ys, xs], candidate),
                        })
                axis.imshow(image)
                axis.set_title(letter)
                axis.axis("off")
                assignment_rows.append({
                    "case_id": case.case_id,
                    "choice": letter,
                    "method": method,
                })
            figure.savefig(survey_dir / f"{case.case_id}.png", dpi=108)
            plt.close(figure)

        for view in ("grid", "zoom"):
            _save_all_set_grid(output_dir / "set_grids", view)

        assignments = pd.DataFrame(assignment_rows)
        assignments.to_csv(survey_dir / "assignments.csv", index=False)
        pd.DataFrame([vars(case) for case in SURVEY_CASES]).to_csv(survey_dir / "cases.csv", index=False)
        survey_lab_scores = pd.DataFrame(survey_lab_rows)
        survey_lab_scores.to_csv(survey_dir / "lab_scores.csv", index=False)
        glass_scores = pd.DataFrame(glass_rows)
        glass_scores.to_csv(survey_dir / "glass_reconstruction_scores.csv", index=False)
        make_archive(str(survey_dir / "survey_images"), "zip", form_dir)

    # Statistik warna dan hasil survei
    if run_survey:
        gaps = survey_lab_scores.pivot(index=["Set", "Kanal"], columns="Kondisi", values=["Mean difference", "Std difference"])
        smaller = gaps.xs("Sesudah", level=1, axis=1) < gaps.xs("Sebelum", level=1, axis=1)
        gaps.to_csv(survey_dir / "lab_before_after.csv")

    if run_survey:
        respondent_scores = summarize_responses(respondents_path, assignments)
        respondent_scores.to_csv(output_dir / "respondent_scores.csv", index=False)
        votes = respondent_scores.pivot(index="case_id", columns="method", values="Suara")
        votes.loc["Total"] = votes.sum()
        votes.to_csv(survey_dir / "votes.csv")

    # Kasus gagal
    def compare_detail(case_id, methods, box, filename):
        x0, y0, x1, y1 = box
        choices = assignments[assignments.case_id == case_id].set_index("method")["choice"]
        fig, axes = plt.subplots(2, 2, figsize=(7, 6), layout="constrained")
        for col, method in enumerate(methods):
            rgb = plt.imread(form_dir / case_id / f"{choices[method]}.png")
            axes[0, col].imshow(rgb)
            axes[0, col].add_patch(plt.Rectangle((x0, y0), x1 - x0, y1 - y0, fill=False, color="#ffcb40", lw=1.7))
            axes[0, col].set_title(method)
            axes[1, col].imshow(rgb[y0:y1, x0:x1])
        for ax in axes.flat:
            ax.axis("off")
        fig.savefig(output_dir / "failure_cases" / filename, dpi=130)
        plt.close(fig)


    if run_survey:
        (output_dir / "failure_cases").mkdir(exist_ok=True)
        with_lab = ("Alpha blending", "Alpha + Lab")
        compare_detail("set_03", with_lab, (188, 265, 448, 525), "01_earphone_kontras.png")
        compare_detail("set_02", with_lab, (160, 125, 500, 465), "02_plastik_semburat.png")
        compare_detail("set_04", ("Alpha blending", "Laplacian pyramid"), (245, 128, 509, 392), "03_usb_halo.png")

    # Konfigurasi eksperimen
    config = {
        "image_path": _record_path(image_path),
        "background_path": _record_path(background_path),
        "mask_path": _record_path(mask_path) if mask_path is not None else None,
        "trimap_path": _record_path(trimap_path) if trimap_path is not None else None,
        "reference_path": _record_path(reference_path) if reference_path is not None else None,
        "alpha_source_path": _record_path(alpha_source_path) if run_survey else None,
        "alpha_trimap_path": _record_path(alpha_trimap_path) if run_survey else None,
        "alpha_reference_crops": [
            {"path": _record_path(crop["path"]), "x": crop["x"], "y": crop["y"]}
            for crop in evaluation_crops
        ] if run_survey else [],
        "respondents_path": _record_path(respondents_path) if respondents_path is not None else None,
        "rectangle": rectangle if run_survey else None,
        "threshold": threshold if run_survey else None,
        "polarity": polarity if run_survey else None,
        "working_max_side": working_max_side if trimap_path is None else None,
        "working_size": working_size,
        "trimap_radius": radius if trimap_path is None else None,
        "feather_sigma": feather_sigma,
        "pyramid_levels": pyramid_levels,
        "ablation_sigmas": ablation_scores["Sigma"].tolist(),
        "pyramid_ablation_levels": list(PYRAMID_ABLATION_LEVELS) if run_survey else [],
        "survey_seed": SURVEY_SEED,
        "survey_feather_sigma": SURVEY_SIGMA,
        "survey_pyramid_levels": SURVEY_LEVELS,
        "versions": {
            package: version(package)
            for package in [
                "numpy", "opencv-python-headless", "pymatting", "scikit-image",
                "torch", "torchvision", "lpips", "pandas",
            ]
        },
    }
    (output_dir / "config.json").write_text(
        json.dumps(config, indent=2), encoding="utf-8"
    )

    return output_dir
