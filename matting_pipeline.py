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
from pymatting import estimate_alpha_cf, estimate_foreground_ml
from skimage.metrics import peak_signal_noise_ratio, structural_similarity

PROJECT_DIR = Path(__file__).resolve().parent
DEFAULT_IMAGE = PROJECT_DIR / "image" / "20261216_110319.jpg"
Image = NDArray[np.uint8]
Rectangle = tuple[int, int, int, int]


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

    def from_grabcut(self, rect: Rectangle) -> Image:
        x, y, width, height = self._validate_rect(rect)
        scale = min(1.0, 1024 / max(self.width, self.height))
        small_width = round(self.width * scale)
        small_height = round(self.height * scale)
        small_image = cv2.resize(
            self.image, (small_width, small_height), interpolation=cv2.INTER_AREA
        )
        left = round(x * scale)
        top = round(y * scale)
        right = round((x + width) * scale)
        bottom = round((y + height) * scale)
        if right <= left or bottom <= top:
            raise ValueError("Kotak terlalu kecil setelah perubahan ukuran gambar")
        small_rect = (left, top, right - left, bottom - top)
        labels = np.zeros((small_height, small_width), dtype=np.uint8)
        background = np.zeros((1, 65), dtype=np.float64)
        foreground = np.zeros((1, 65), dtype=np.float64)
        cv2.grabCut(
            small_image, labels, small_rect, background, foreground, 5,
            cv2.GC_INIT_WITH_RECT,
        )
        small_mask = np.where(
            (labels == cv2.GC_FGD) | (labels == cv2.GC_PR_FGD), 255, 0
        ).astype(np.uint8)
        return cv2.resize(
            small_mask, (self.width, self.height), interpolation=cv2.INTER_NEAREST
        )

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


def save_image(path: Path, image: Image) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not cv2.imwrite(str(path), image):
        raise OSError(f"Gagal menyimpan: {path}")


class ClosedFormMatting:
    def estimate(self, image_bgr, trimap):
        image_rgb = cv2.cvtColor(image_bgr, cv2.COLOR_BGR2RGB).astype(np.float64) / 255.0
        trimap_float = trimap.astype(np.float64) / 255.0
        alpha = estimate_alpha_cf(image_rgb, trimap_float)
        foreground = estimate_foreground_ml(image_rgb, alpha)
        return np.clip(foreground, 0.0, 1.0).astype(np.float32), alpha.astype(np.float32)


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
                    "Selisih mean": abs(mean[i] - bg_mean[i]),
                    "Std FG": std[i],
                    "Std BG": bg_std[i],
                    "Selisih std": abs(std[i] - bg_std[i]),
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
            raise ValueError(f"Acuan alpha harus berupa grayscale 8-bit 200 × 200 piksel: {path}")
        x, y = crop["x"], crop["y"]
        region = (slice(y, y + 200), slice(x, x + 200))
        prediction = estimate[region]
        unknown = trimap[region] == 128
        if prediction.shape != reference.shape or not unknown.any():
            raise ValueError(f"Crop harus berada dalam gambar dan memuat wilayah unknown: {path}")
        difference = prediction[unknown] - reference[unknown].astype(np.float64) / 255.0
        rows.append({
            "Acuan": path.name,
            "X": x,
            "Y": y,
            "Piksel unknown": np.count_nonzero(unknown),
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


@dataclass(frozen=True)
class SurveyCutout:
    foreground: NDArray[np.float32]
    alpha: NDArray[np.float32]
    extent: int
    region: tuple[slice, slice]
    trimap: Image
    source_luma: Image | None


class SurveyRenderer:
    def __init__(self, project_path: Path, canvas_size: int = 640) -> None:
        self.project_path = project_path
        self.canvas_size = canvas_size
        self.cutouts: dict[tuple[str, bool], SurveyCutout] = {}

    def _cutout(self, source: str, capture_shadow: bool) -> SurveyCutout:
        key = (source, capture_shadow)
        if key not in self.cutouts:
            source_path = self.project_path / "image" / f"{source}.jpg"
            trimap_path = self.project_path / "data" / "survey_trimaps" / f"{source}.png"
            photo = MaskBuilder.from_path(source_path).image
            trimap = cv2.imread(str(trimap_path), cv2.IMREAD_GRAYSCALE)
            if trimap is None or set(np.unique(trimap)) != {0, 128, 255}:
                raise ValueError(f"Trimap survei tidak valid: {trimap_path}")
            height, width = trimap.shape
            working = cv2.resize(photo, (width, height), interpolation=cv2.INTER_AREA)
            x, y, w, h = cv2.boundingRect(trimap)
            margin = 24
            region = (
                slice(max(0, y - margin), min(height, y + h + margin)),
                slice(max(0, x - margin), min(width, x + w + margin)),
            )
            foreground, alpha = ClosedFormMatting().estimate(
                working[region], trimap[region]
            )
            source_luma = cv2.cvtColor(working, cv2.COLOR_BGR2GRAY) if capture_shadow else None
            self.cutouts[key] = SurveyCutout(foreground, alpha, max(w, h), region, trimap, source_luma)
        return self.cutouts[key]

    @staticmethod
    def _apply_captured_shadow(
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

    def render(self, case: SurveyCase, sigma: float, levels: int):
        cutout = self._cutout(case.source, bool(case.shadow_outline))
        background_path = self.project_path / "image" / f"{case.background}.jpg"
        photo = MaskBuilder.from_path(background_path).image
        height, width = photo.shape[:2]

        if case.object_extent is None:
            canvas_shape = (self.canvas_size, round(self.canvas_size * height / width))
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
            canvas_shape = (self.canvas_size, self.canvas_size)
            side = min(height, width)
            top = int(np.clip(round(case.background_center_y * height - side / 2), 0, height - side))
            left = (width - side) // 2
            photo = photo[top:top + side, left:left + side]
            scale = case.object_extent / cutout.extent
            size = (round(cutout.alpha.shape[1] * scale), round(cutout.alpha.shape[0] * scale))
            sampling = cv2.INTER_AREA if scale < 1 else cv2.INTER_LINEAR
            center_x, center_y = case.object_center
            x = round(center_x * self.canvas_size - size[0] / 2)
            y = round(center_y * self.canvas_size - size[1] / 2)
            borders = (y, self.canvas_size - size[1] - y, x, self.canvas_size - size[0] - x)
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
            background = self._apply_captured_shadow(
                background, cutout.source_luma, cutout.trimap, case.shadow_outline
            )
        candidates = {
            "Alpha blending": Compositor.alpha_blend(foreground_canvas, background, alpha_canvas, sigma),
            "Laplacian pyramid": Compositor.laplacian_blend(foreground_canvas, background, alpha_canvas, levels),
            "Alpha + Lab": Compositor.alpha_blend(harmonized, background, alpha_canvas, sigma),
            "Laplacian + Lab": Compositor.laplacian_blend(harmonized, background, alpha_canvas, levels),
        }
        return candidates, lab_rows, alpha_canvas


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


SURVEY_CASES = (
    SurveyCase("set_01", "Plastik — meja gelap", "20261216_111912", "20261216_104514", 380, 0.37),
    SurveyCase("set_02", "Plastik — keset", "20261216_111912", "20261216_110338", 380),
    SurveyCase("set_03", "Earphone — meja gelap", "20261216_104509", "20261216_104514", 440, 0.37),
    SurveyCase("set_04", "Kabel USB — kain", "20261214_105522", "20261216_110652", 335, 0.44),
    SurveyCase("set_05", "Lanyard — kain", "20261216_110431", "20261216_104644", 350, 0.76, (0.45, 0.59)),
    SurveyCase(
        "set_06", "Gelas — meja terang", "20261216_010032", "20261216_010033", None, 0.51,
        shadow_outline=(
            (0.200, 0.535), (0.266, 0.495), (0.360, 0.460), (0.466, 0.464),
            (0.524, 0.501), (0.511, 0.545), (0.458, 0.574), (0.397, 0.610),
            (0.350, 0.647), (0.300, 0.655), (0.236, 0.638), (0.188, 0.607),
            (0.178, 0.571),
        ),
    ),
)
SURVEY_SEED = 42
SURVEY_SIGMA = 0.8
SURVEY_LEVELS = 3


def _record_path(path: Path) -> str:
    resolved = path.resolve()
    return (resolved.relative_to(PROJECT_DIR) if resolved.is_relative_to(PROJECT_DIR) else resolved).as_posix()


def run_experiment(
    *,
    image: Path = DEFAULT_IMAGE,
    background: Path = PROJECT_DIR / "image" / "20261216_110338.jpg",
    mask: Path | None = None,
    reference: Path | None = None,
    responses: Path | None = None,
    output_dir: Path | None = None,
    working_max_side: int = 384,
    radius: int = 3,
    feather_sigma: float = 1.0,
    pyramid_levels: int = 5,
    alpha_reference_crops: tuple[dict, ...] = (),
) -> Path:
    image_path, background_path, mask_path, reference_path = image, background, mask, reference
    respondents_path = responses
    if mask_path is None and respondents_path is None:
        respondents_path = PROJECT_DIR / "data" / "survey_responses.csv"
    if output_dir is None:
        run_id = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        output_dir = PROJECT_DIR / "results" / run_id

    rectangle = (780, 1600, 800, 800)
    threshold = 185
    polarity = "bright"
    mask_builder = MaskBuilder.from_path(image_path)

    mask = (
        mask_builder.from_threshold(rectangle, threshold, polarity)
        if mask_path is None else mask_builder.from_mask(mask_path)
    )

    height, width = mask_builder.image.shape[:2]
    scale = min(1.0, working_max_side / max(height, width))
    working_size = (max(1, round(width * scale)), max(1, round(height * scale)))
    working_image = cv2.resize(mask_builder.image, working_size, interpolation=cv2.INTER_AREA)
    working_mask = cv2.resize(mask, working_size, interpolation=cv2.INTER_NEAREST)
    trimap = TrimapBuilder(radius).build(working_mask)
    if set(np.unique(trimap)) != {0, 128, 255}:
        raise ValueError(
            "Trimap tidak memiliki ketiga wilayah. Periksa mask, radius, atau ukuran pemrosesan."
        )

    save_image(output_dir / "mask.png", working_mask)
    save_image(output_dir / "trimap.png", trimap)

    foreground, alpha = ClosedFormMatting().estimate(working_image, trimap)
    alpha_u8 = np.rint(alpha * 255).astype(np.uint8)
    save_image(output_dir / "alpha.png", alpha_u8)
    foreground_u8 = np.rint(foreground * 255).astype(np.uint8)
    save_image(output_dir / "foreground.png", np.dstack((foreground_u8[..., ::-1], alpha_u8)))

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

    lab_scores = pd.DataFrame(lab_rows)

    evaluation_crops = alpha_reference_crops
    if mask_path is None and not evaluation_crops:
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
    else:
        alpha_source_path = image_path
        alpha_trimap_path = output_dir / "trimap.png"
        evaluation_alpha, evaluation_trimap = alpha, trimap

    alpha_scores = score_alpha_crops(evaluation_alpha, evaluation_trimap, evaluation_crops)
    if not alpha_scores.empty:
        alpha_scores.to_csv(output_dir / "alpha_scores.csv", index=False)

    composite_scores = pd.DataFrame()
    metrics = None
    if reference is not None:
        metrics = ImageMetrics()
        composite_scores = pd.DataFrame([
            {"Metode": name, **metrics.compare(reference, image)}
            for name, image in results.items()
        ])

    ablation_rows = []
    for sigma in (0.0, 1.0, 2.0, 4.0):
        candidate = Compositor.alpha_blend(foreground, background, alpha, sigma)
        row = {"Sigma": sigma, "Gradien batas": Ablation.boundary_gradient(candidate, alpha)}
        if reference is not None:
            row.update(metrics.compare(reference, candidate))
        ablation_rows.append(row)
    ablation_scores = pd.DataFrame(ablation_rows)
    fig, axis = plt.subplots(figsize=(7, 4))
    axis.plot(ablation_scores["Sigma"], ablation_scores["Gradien batas"], marker="o")
    axis.set_xlabel("Sigma feathering")
    axis.set_ylabel("Rata-rata gradien batas")
    axis.set_title("Ablation Feathering")
    axis.grid(True, alpha=0.3)
    fig.tight_layout()
    fig.savefig(output_dir / "ablation.png", dpi=110)
    plt.close(fig)

    respondent_scores = pd.DataFrame()

    if mask_path is None:
        survey_dir = output_dir / "survey"
        form_dir = survey_dir / "images"
        renderer = SurveyRenderer(PROJECT_DIR)
        generator = np.random.default_rng(SURVEY_SEED)
        assignment_rows = []
        survey_lab_rows = []
        glass_rows = []

        for case in SURVEY_CASES:
            candidates, case_lab_rows, case_alpha = renderer.render(case, SURVEY_SIGMA, SURVEY_LEVELS)
            survey_lab_rows.extend({"Set": case.case_id, "Objek — latar": case.title, **row} for row in case_lab_rows)
            height, width = case_alpha.shape
            glass_reference = None
            if case.case_id == "set_06":
                glass_path = PROJECT_DIR / "image" / f"{case.source}.jpg"
                glass_photo = MaskBuilder.from_path(glass_path).image
                glass_resized = cv2.resize(glass_photo, (width, height), interpolation=cv2.INTER_AREA)
                glass_reference = cv2.cvtColor(glass_resized, cv2.COLOR_BGR2RGB).astype(np.float32) / 255
                regions = {
                    "Seluruh citra": (slice(0, height), slice(0, width)),
                    "Area gelas": object_region(case_alpha),
                }
                if metrics is None:
                    metrics = ImageMetrics()
            figure, axes = plt.subplots(2, 2, figsize=(8, 8 * height / width), layout="constrained")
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
            figure.savefig(survey_dir / f"{case.case_id}.jpg", dpi=108)
            plt.close(figure)

        assignments = pd.DataFrame(assignment_rows)
        assignments.to_csv(survey_dir / "assignments.csv", index=False)
        pd.DataFrame([vars(case) for case in SURVEY_CASES]).to_csv(survey_dir / "cases.csv", index=False)
        survey_lab_scores = pd.DataFrame(survey_lab_rows)
        survey_lab_scores.to_csv(survey_dir / "lab_scores.csv", index=False)
        glass_scores = pd.DataFrame(glass_rows)
        glass_scores.to_csv(survey_dir / "glass_reconstruction_scores.csv", index=False)
        make_archive(str(survey_dir / "survey_images"), "zip", form_dir)

        if respondents_path is not None:
            respondent_scores = summarize_responses(respondents_path, assignments)

    for name, image in results.items():
        filename = name.lower().replace(" + ", "_").replace(" ", "_") + ".png"
        image_bgr = cv2.cvtColor(np.round(image * 255).astype(np.uint8), cv2.COLOR_RGB2BGR)
        save_image(output_dir / filename, image_bgr)
    lab_scores.to_csv(output_dir / "lab_scores.csv", index=False)
    ablation_scores.to_csv(output_dir / "ablation_scores.csv", index=False)
    if not composite_scores.empty:
        composite_scores.to_csv(output_dir / "composite_scores.csv", index=False)
    if not respondent_scores.empty:
        respondent_scores.to_csv(output_dir / "respondent_scores.csv", index=False)

    config = {
        "image_path": _record_path(image_path),
        "background_path": _record_path(background_path),
        "mask_path": _record_path(mask_path) if mask_path is not None else None,
        "reference_path": _record_path(reference_path) if reference_path is not None else None,
        "alpha_source_path": _record_path(alpha_source_path) if evaluation_crops else None,
        "alpha_trimap_path": _record_path(alpha_trimap_path) if evaluation_crops else None,
        "alpha_reference_crops": [
            {"path": _record_path(crop["path"]), "x": crop["x"], "y": crop["y"]}
            for crop in evaluation_crops
        ],
        "respondents_path": _record_path(respondents_path) if respondents_path is not None else None,
        "rectangle": rectangle if mask_path is None else None,
        "threshold": threshold if mask_path is None else None,
        "polarity": polarity if mask_path is None else None,
        "working_max_side": working_max_side,
        "working_size": working_size,
        "trimap_radius": radius,
        "feather_sigma": feather_sigma,
        "pyramid_levels": pyramid_levels,
        "ablation_sigmas": [0.0, 1.0, 2.0, 4.0],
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
