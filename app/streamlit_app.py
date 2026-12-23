import base64
import binascii
import io
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

import streamlit as st
from PIL import Image, ImageChops, ImageOps, UnidentifiedImageError

ROOT = Path(__file__).resolve().parents[1]
MAX_BYTES = 15 * 1024 * 1024
MAX_PIXELS = 32_000_000
PREVIEW_SIZE = (1024, 720)
MIN_SELECTION_SIDE = 16
EXTENSIONS = {"JPEG": ".jpg", "PNG": ".png"}
COMPOSITES = (
    ("alpha_blending.png", "Alpha blending + feathering"),
    ("laplacian_pyramid.png", "Laplacian pyramid blending"),
    ("alpha_lab.png", "Alpha blending + Lab harmonization"),
    ("laplacian_lab.png", "Laplacian pyramid blending + Lab harmonization"),
)
STAGES = (
    ("mask.png", "Mask"), ("trimap.png", "Trimap"),
    ("alpha.png", "Alpha matte"), ("foreground.png", "Transparent foreground"),
)
ARTIFACTS = (
    *(name for name, _ in COMPOSITES + STAGES),
    "edge_zoom.png", "comparison.png", "ablation.png", "lab_scores.csv", "ablation_scores.csv",
)


def save_upload(upload, label, directory, stem, formats):
    if upload.size > MAX_BYTES:
        raise ValueError(f"{label} exceeds the 15 MB limit.")
    try:
        with Image.open(upload) as image:
            image_format = image.format
            if image_format not in formats:
                raise ValueError(f"{label} must be {' or '.join(formats)}.")
            if image.width * image.height > MAX_PIXELS:
                raise ValueError(f"{label} is too large. Use an image up to 32 megapixels.")
            image.verify()
    except (Image.DecompressionBombError, UnidentifiedImageError, OSError, SyntaxError) as error:
        raise ValueError(f"{label} is corrupt or unreadable.") from error
    path = directory / f"{stem}{EXTENSIONS[image_format]}"
    path.write_bytes(upload.getbuffer())
    return path


@st.cache_resource
def auto_mask_model():
    from rembg import new_session

    return new_session("u2netp", providers=["CPUExecutionProvider"])


def predict_binary_mask(image):
    try:
        from rembg import remove

        model = auto_mask_model()
    except (ImportError, OSError, RuntimeError) as error:
        raise ValueError(
            "Could not load the masking model. Check the installation and internet connection "
            "for the first download, or upload a mask."
        ) from error
    return remove(image, session=model, only_mask=True).point([0] * 128 + [255] * 128)


def create_auto_mask(image_path, mask_path):
    with Image.open(image_path) as image:
        binary = predict_binary_mask(image)
    if binary.getextrema() != (0, 255):
        raise ValueError("Auto mask could not find an object boundary. Try Object selection or upload a mask.")
    binary.save(mask_path)


def photo_preview(upload, label):
    cache_key = f"preview_{label}"
    cached = st.session_state.get(cache_key)
    if upload is None:
        st.session_state.pop(cache_key, None)
        return None
    if cached and cached[0] == upload.file_id:
        return cached[1]
    if upload.size > MAX_BYTES:
        raise ValueError(f"{label} exceeds the 15 MB limit.")
    try:
        with Image.open(upload) as image:
            if image.format not in EXTENSIONS or image.width * image.height > MAX_PIXELS:
                raise ValueError("Use a JPG or PNG image up to 32 megapixels.")
            preview = ImageOps.exif_transpose(image)
            original_size = preview.size
            preview.thumbnail(PREVIEW_SIZE, Image.Resampling.LANCZOS)
            if preview.mode != "RGB":
                preview = preview.convert("RGB")
            buffer = io.BytesIO()
            preview.save(buffer, format="JPEG", quality=90)
    except (Image.DecompressionBombError, UnidentifiedImageError, OSError, SyntaxError) as error:
        raise ValueError(f"{label} is corrupt or unreadable.") from error
    data = {
        "image": "data:image/jpeg;base64," + base64.b64encode(buffer.getbuffer()).decode("ascii"),
        "width": preview.width,
        "height": preview.height,
        "original_size": original_size,
    }
    st.session_state[cache_key] = (upload.file_id, data)
    return data


def photo_uploader(label):
    upload = st.file_uploader(label, type=["jpg", "jpeg", "png"], max_upload_size=15)
    try:
        preview = photo_preview(upload, label)
    except ValueError as error:
        st.error(str(error))
        return None, None
    if preview is not None:
        st.html(f"""
            <style>
                .st-key-photo_uploads [data-testid="stFileUploaderDropzone"][aria-label="{label}"]::before {{
                    content: "";
                    flex: none;
                    width: 100%;
                    aspect-ratio: 4 / 3;
                    border-radius: 8px;
                    background: url("{preview['image']}") center / cover no-repeat;
                }}
            </style>
        """)
    return upload, preview


def uploaded_mask_issue(upload, expected_size, *, is_trimap):
    try:
        with Image.open(upload, formats=["PNG"]) as mask:
            width, height = expected_size
            if is_trimap:
                if max(mask.size) > 2048:
                    return "Use a trimap up to 2048 px on the longest side."
                if abs(mask.width * height - mask.height * width) > max(width, height):
                    return "The trimap must have the same aspect ratio and orientation as the object photo."
                values = mask.convert("L").getcolors(3)
                if not values or {v for _, v in values} != {0, 128, 255}:
                    return "Use all three gray levels: 0 for background, 128 for unknown edges and 255 for the object."
            elif mask.size != expected_size:
                return f"Upload a mask that matches the object photo ({width} × {height} px)."
    except (Image.DecompressionBombError, OSError, SyntaxError):
        return "Could not read the PNG. Choose a different file."
    return None


def detect_region(preview, box, brush):
    if not isinstance(box, list) or len(box) != 4 or any(type(value) is not int for value in box):
        raise ValueError("Invalid selection area.")
    left, top, right, bottom = box
    if not (0 <= left < right <= preview["width"] and 0 <= top < bottom <= preview["height"]):
        raise ValueError("The selection box must stay inside the photo.")
    if min(right - left, bottom - top) < MIN_SELECTION_SIDE:
        raise ValueError("Select a larger area.")
    clip = None if brush is None else selection_alpha(brush, (right - left, bottom - top))
    content = base64.b64decode(preview["image"].split(",", 1)[1])
    with Image.open(io.BytesIO(content)) as image:
        binary = predict_binary_mask(image.crop(box))
    if binary.getextrema() != (0, 255):
        raise ValueError("No object boundary found. Select an area with some background.")
    if clip is not None:
        binary = ImageChops.multiply(binary, clip)
        if not binary.getbbox():
            raise ValueError("No object found under the brush. Try a larger stroke.")
    buffer = io.BytesIO()
    Image.merge("RGBA", (binary, binary, binary, binary)).save(buffer, format="PNG")
    return {
        "left": left,
        "top": top,
        "mask": "data:image/png;base64," + base64.b64encode(buffer.getbuffer()).decode("ascii"),
    }


def threshold_source(upload, preview):
    import cv2
    import numpy as np

    with Image.open(upload) as source:
        # Nearest-neighbor sampling preserves the threshold decision for each preview pixel.
        photo = ImageOps.exif_transpose(source).resize((preview["width"], preview["height"]), Image.Resampling.NEAREST)
        gray = Image.fromarray(cv2.cvtColor(np.asarray(photo.convert("RGB")), cv2.COLOR_RGB2GRAY))
    buffer = io.BytesIO()
    gray.save(buffer, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buffer.getbuffer()).decode("ascii")


def selection_alpha(selection, expected_size=None):
    prefix = "data:image/png;base64,"
    if not isinstance(selection, str) or not selection.startswith(prefix) or len(selection) > 1_900_000:
        raise ValueError("Invalid selection. Select the object and click Use selection.")
    try:
        content = base64.b64decode(selection[len(prefix):], validate=True)
        with Image.open(io.BytesIO(content), formats=["PNG"]) as drawn:
            if drawn.mode != "RGBA" or not (0 < drawn.width <= PREVIEW_SIZE[0] and 0 < drawn.height <= PREVIEW_SIZE[1]):
                raise ValueError("Invalid selection size or format.")
            if expected_size is not None and drawn.size != expected_size:
                raise ValueError("Invalid brush mask size.")
            return drawn.getchannel("A").point([0] * 128 + [255] * 128)
    except (binascii.Error, Image.DecompressionBombError, OSError, SyntaxError) as error:
        raise ValueError("Could not read the mask. Select the object again.") from error


def save_selection(image_path, mask_path, selection):
    binary = selection_alpha(selection)
    if binary.getextrema() != (0, 255):
        raise ValueError("The selection needs both object and background pixels.")
    with Image.open(image_path) as image:
        size = image.size[::-1] if image.getexif().get(274) in (5, 6, 7, 8) else image.size
    binary.resize(size, Image.Resampling.NEAREST).save(mask_path)


def run_demo(image_upload, background_upload, mask_upload, selection, sigma, levels, radius, size, *, threshold_mask, is_trimap):
    with TemporaryDirectory(prefix="matting-demo-") as temporary:
        directory = Path(temporary)
        image = save_upload(image_upload, "Object photo", directory, "image", ("JPEG", "PNG"))
        background = save_upload(background_upload, "Target background", directory, "background", ("JPEG", "PNG"))
        if mask_upload is not None:
            mask = save_upload(mask_upload, "Mask", directory, "mask", ("PNG",))
        elif selection is not None:
            mask = directory / ("threshold_mask.png" if threshold_mask else "selection_mask.png")
            save_selection(image, mask, selection)
        else:
            mask = directory / "auto_mask.png"
            create_auto_mask(image, mask)
        output = directory / "output"
        command = [
            sys.executable, str(ROOT / "run_all.py"),
            "--image", str(image), "--trimap" if is_trimap else "--mask", str(mask),
            "--background", str(background), "--feather-sigma", str(sigma),
            "--pyramid-levels", str(levels), "--output-dir", str(output),
        ]
        if not is_trimap:
            command.extend(["--radius", str(radius), "--working-max-side", str(size)])
        env = {**os.environ, "PYTHONUTF8": "1", "MPLBACKEND": "Agg"}
        for key in ("NUMBA_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
            env.setdefault(key, "2")
        completed = subprocess.run(
            command, cwd=ROOT, env=env, capture_output=True, encoding="utf-8",
            errors="replace", timeout=90, check=False,
        )
        if completed.returncode != 0:
            error = next((line for line in completed.stderr.splitlines() if line.startswith("Gagal:")), None)
            if error:
                message = error.removeprefix("Gagal:").strip()
                if message == "Mask harus dapat dibaca dan berukuran sama dengan foto":
                    raise ValueError("The mask must be readable and match the object photo dimensions.")
                if message.startswith("Trimap tidak memiliki ketiga wilayah"):
                    hint = (" Try Object selection or upload a mask." if mask.name == "auto_mask.png"
                            else " Refine the mask, reduce the trimap radius, or increase the processing resolution.")
                    raise ValueError("The trimap needs foreground, background, and unknown pixels." + hint)
                if message == "Alpha harus memiliki area foreground dan background":
                    raise ValueError("The alpha matte needs both foreground and background pixels.")
            raise RuntimeError("The pipeline stopped before completing.", completed.stderr)
        artifacts = {name: (output / name).read_bytes() for name in ARTIFACTS}
        if mask_upload is None:
            artifacts[mask.name] = mask.read_bytes()
        return artifacts


def zip_results(artifacts):
    archive = io.BytesIO()
    with ZipFile(archive, "w") as result:
        for name, content in artifacts.items():
            result.writestr(name, content)
    return archive.getvalue()


st.set_page_config(page_title="Demo Matting & Compositing", layout="wide")
object_selector = st.components.v2.component(
    "matting_object_selection",
    html="""
        <section class="selection" aria-label="Object selection editor">
            <div class="tools" aria-label="Selection tools" role="group">
                <button type="button" data-tool="detect" aria-label="Detect in area" title="Detect in area">
                    <svg viewBox="0 0 24 24" aria-hidden="true"><rect x="4" y="4" width="16" height="16" rx="2" stroke-dasharray="3 3"/></svg>
                </button>
                <button type="button" data-tool="brush" aria-label="Smart Brush" title="Smart Brush">
                    <svg viewBox="0 0 24 24" aria-hidden="true"><path d="m10 13 8-9a2 2 0 0 1 3 3l-9 8M10 13c-2-1-4 0-4 2 0 3-3 4-3 4s6 3 9-1c1-1 1-3 0-3z"/></svg>
                </button>
                <button type="button" data-tool="eraser" aria-label="Eraser" title="Eraser">
                    <svg viewBox="0 0 24 24" aria-hidden="true"><path d="m7 18-4-4a1 1 0 0 1 0-2l8-8a1 1 0 0 1 2 0l6 6a1 1 0 0 1 0 2l-6 6H7zm0-8 8 8m-2 0h8"/></svg>
                </button>
                <button type="button" data-tool="pan" aria-label="Hand tool" title="Hand tool">
                    <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M8 13v-8a1.5 1.5 0 0 1 3 0v5-7a1.5 1.5 0 0 1 3 0v7-5a1.5 1.5 0 0 1 3 0v6-3a1.5 1.5 0 0 1 3 0v6a7 7 0 0 1-13 4l-3-4a1.5 1.5 0 0 1 2-2l2 2"/></svg>
                </button>
                <input data-brush-size type="range" min="4" max="88" value="36" aria-label="Brush size" title="Brush size" hidden>
                <div class="tool-group" role="group" aria-label="Selection actions">
                    <button type="button" data-undo title="Undo (Ctrl/⌘+Z)" aria-label="Undo"
                        aria-keyshortcuts="Control+Z Meta+Z">↶</button>
                    <button type="button" data-redo title="Redo (Ctrl/⌘+Shift+Z or Ctrl+Y)" aria-label="Redo"
                        aria-keyshortcuts="Control+Shift+Z Meta+Shift+Z Control+Y">↷</button>
                    <button type="button" data-apply><span aria-hidden="true">✓</span> Use selection</button>
                </div>
                <div class="tool-group" role="group" aria-label="Zoom">
                    <button type="button" data-zoom="out" aria-label="Zoom out" title="Zoom out">−</button>
                    <button type="button" data-zoom="fit" aria-label="Fit to view" title="Fit to view">100%</button>
                    <button type="button" data-zoom="in" aria-label="Zoom in" title="Zoom in">+</button>
                </div>
            </div>
            <div class="tools" data-threshold-controls hidden>
                <div class="threshold-setting">
                    <label for="gray-cutoff">Threshold</label>
                    <output for="gray-cutoff">185</output>
                    <input id="gray-cutoff" type="range" min="0" max="255" value="185">
                </div>
                <label>Keep pixels
                    <select data-polarity>
                        <option value="bright">Bright</option>
                        <option value="dark">Dark</option>
                    </select>
                </label>
            </div>
            <p id="tool-hint"></p>
            <div class="viewport">
                <div class="stage">
                    <img alt="Object photo">
                    <canvas tabindex="0" aria-label="Object selection canvas" aria-describedby="tool-hint"
                        aria-description="Arrow keys and Enter mark points or move the view in Hand mode."></canvas>
                </div>
            </div>
            <div role="status"></div>
        </section>
    """,
    css="""
        .selection { display: grid; gap: .65rem; min-width: 0; }
        .tools, .tool-group { display: flex; flex-wrap: wrap; align-items: center; gap: .35rem; }
        .tools { column-gap: .6rem; }
        .tools :is([data-tool], [data-undo], [data-redo], [data-zoom]) { min-width: 2.75rem; }
        [data-zoom=fit] { min-width: 4.5rem; font-variant-numeric: tabular-nums; }
        #tool-hint { margin: 0; font-size: .9rem; }
        [data-tool] svg {
            display: block; width: 1.2rem; height: 1.2rem; fill: none; stroke: currentColor;
            stroke-width: 1.8; stroke-linecap: round; stroke-linejoin: round;
        }
        [data-tool][aria-pressed=true] { border-color: currentColor; background: var(--st-secondary-background-color); }
        .tools input { accent-color: var(--st-primary-color); }
        [data-threshold-controls][hidden] { display: none; }
        .threshold-setting, [data-threshold-controls] > label {
            display: flex; align-items: center; gap: .45rem; font-size: .9rem;
        }
        [data-threshold-controls] output { min-width: 3ch; font-variant-numeric: tabular-nums; }
        [data-polarity] {
            font: inherit; color: inherit; background: var(--st-background-color);
            border: 1px solid var(--st-border-color); border-radius: .45rem; min-height: 2rem; padding-inline: .45rem;
        }
        button {
            font: inherit; min-height: 2.75rem; padding: .35rem .65rem; border: 1px solid var(--st-border-color);
            color: var(--st-text-color); background: var(--st-background-color); border-radius: .45rem;
        }
        button:not(:disabled) { cursor: pointer; }
        button:not(:disabled):hover { border-color: currentColor; }
        button:disabled { opacity: .45; }
        .stage canvas[data-tool=brush], .stage canvas[data-tool=eraser] { cursor: none; }
        .stage canvas[data-tool=pan] { cursor: grab; }
        .stage canvas[data-panning] { cursor: grabbing; }
        .stage canvas[aria-busy=true] { cursor: progress; }
        button:focus-visible, canvas:focus-visible { outline: 2px solid var(--st-primary-color); outline-offset: 2px; }
        [data-apply] { font-weight: 600; border-color: var(--st-primary-color); }
        .viewport {
            display: flex; flex-direction: column; height: min(58dvh, 44rem); overflow: auto;
            border: 1px solid var(--st-border-color); border-radius: .6rem;
            background: var(--st-secondary-background-color); overscroll-behavior: contain;
        }
        .stage { position: relative; flex: none; margin: auto; }
        .stage img { display: block; width: 100%; height: 100%; }
        .stage canvas { position: absolute; inset: 0; width: 100%; height: 100%; opacity: .65; cursor: crosshair; touch-action: none; }
        [role=status] { font-size: .9rem; }
        [role=status]:empty { margin-block-start: -.65rem; }
    """,
    js=Path(__file__).with_name("selection_widget.js").read_text(encoding="utf-8"),
)


@st.dialog("Object selection", width="large")
def open_mask_editor(upload, preview, saved, selection_key):
    selector_key = f"{selection_key}_{upload.file_id}"
    result_key = "region_detection"
    grayscale = threshold_source(upload, preview) if selection_key == "applied_threshold" else None

    def on_region():
        request = st.session_state[selector_key].region
        if not isinstance(request, dict) or type(request.get("id")) is not int:
            return
        try:
            result = detect_region(preview, request.get("box"), request.get("brush"))
        except ValueError as error:
            result = {"error": str(error)}
        st.session_state[result_key] = {"id": request["id"], **result}

    editor = object_selector(
        key=selector_key, on_region_change=on_region if grayscale is None else None, on_applied_change=lambda: None,
        data={**preview, "saved": saved, "minSide": MIN_SELECTION_SIDE,
              "grayscale": grayscale, "detection": st.session_state.get(result_key)},
    )
    if editor.applied is not None:
        st.session_state.pop(result_key, None)
        st.session_state[selection_key] = (upload.file_id, editor.applied)
        st.rerun()


st.title("Matting & Compositing")
st.caption("Extract an object and compare four ways to blend it into a new background.")
st.html("""
    <style>
        [data-testid="stMainBlockContainer"] { max-width: 76rem; padding-top: 4rem; }
        .st-key-photo_uploads [data-testid="stFileUploaderDropzone"] {
            position: relative;
            min-block-size: 9rem;
            padding: 1rem;
            justify-content: center;
            align-items: center;
            flex-direction: column;
            gap: .65rem;
            border: 1px dashed color-mix(in srgb, currentColor 55%, transparent);
            border-radius: 14px;
        }
        .st-key-photo_uploads [data-testid="stFileUploaderDropzone"]:hover {
            border-color: currentColor;
        }
        .st-key-photo_uploads [data-testid="stFileUploaderDropzone"]:focus-within {
            outline: 2px solid var(--st-primary-color, currentColor);
            outline-offset: 2px;
        }
        .st-key-photo_uploads [data-testid="stFileUploaderDropzoneInstructions"] {
            position: absolute;
            inset-inline: 1rem;
            inset-block-end: .65rem;
            text-align: start;
        }
    </style>
""")

inputs, settings_panel = st.columns([3, 2], gap="medium")
mask = selection = mask_issue = threshold = None
with inputs:
    st.subheader("Inputs")
    with st.container(key="photo_uploads"):
        object_column, background_column = st.columns(2)
        with object_column:
            image, object_preview = photo_uploader("Object photo")
        with background_column:
            background, _ = photo_uploader("Target background")
    for key in ("applied_selection", "applied_threshold"):
        saved = st.session_state.get(key)
        if saved is not None and (image is None or saved[0] != image.file_id):
            st.session_state.pop(key)
    mask_mode = st.radio("Mask source", ["Auto mask", "Object selection", "Grayscale threshold",
                                         "Upload mask", "Upload trimap"], horizontal=True)
    is_trimap = mask_mode == "Upload trimap"
    if mask_mode == "Auto mask":
        st.caption("The mask is generated from the object photo.")
    elif mask_mode == "Upload mask" or is_trimap:
        if is_trimap:
            st.caption("Use black for the background, gray (128) for unknown edges and white for the object.")
        mask = st.file_uploader(
            "Trimap" if is_trimap else "Black-and-white mask", type=["png"], max_upload_size=15,
            help=("Match the photo’s orientation and aspect ratio. Longest side: 2048 px or less."
                  if is_trimap else "Use the same dimensions as the object photo. White marks the object."),
        )
        if mask is not None and image is not None:
            mask_issue = uploaded_mask_issue(mask, object_preview["original_size"], is_trimap=is_trimap)
            if mask_issue:
                st.error(mask_issue)
    else:
        is_threshold = mask_mode == "Grayscale threshold"
        selection_key = "applied_threshold" if is_threshold else "applied_selection"
        if is_threshold:
            st.caption("Preview and adjust a brightness-based mask in the editor. No AI is used.")
        if image is None:
            st.caption("Upload an object photo to open the editor.")
        else:
            _, saved = st.session_state.get(selection_key, (None, None))
            if saved is not None:
                selection = saved["mask"]
                if is_threshold:
                    threshold = (saved["cutoff"], saved["polarity"])
            editor_label = "Edit selection" if selection is not None else "Open mask editor"
            if st.button(editor_label, icon=":material/crop_free:", key="open_mask_editor"):
                st.session_state.pop("region_detection", None)
                open_mask_editor(image, object_preview, saved, selection_key)
            if threshold is not None:
                st.caption(f"Threshold mask ready · {threshold[0]} · {threshold[1].title()}")
            elif selection is not None:
                st.caption("Selection mask is ready.")
with settings_panel, st.container(border=True):
    st.subheader("Settings")
    sigma = st.slider("Feathering sigma", 0.0, 4.0, 1.0, 0.25,
                      help="Higher values soften edges in alpha blending. Set to 0 to disable feathering.")
    levels = st.slider("Laplacian pyramid levels", 1, 5, 5,
                       help="More levels widen the blending transition, but can blur thin edges or create halos.")
    if is_trimap:
        radius = size = None
        st.caption("The uploaded trimap sets the resolution and edge width. No extra erosion or dilation is applied.")
    else:
        radius = st.slider("Trimap radius (px)", 1, 8, 3,
                           help="A larger radius widens the unknown region around the mask boundary.")
        size = st.selectbox("Processing resolution (px)", [256, 384, 512, 640], index=1,
                            help="Caps the longest side without changing the aspect ratio or enlarging smaller photos.")

    missing = None
    if image is None and background is None:
        missing = "Upload both photos to run the pipeline."
    elif image is None:
        missing = "Upload an object photo to continue."
    elif background is None:
        missing = "Upload a target background to continue."
    elif (is_trimap or mask_mode == "Upload mask") and (mask is None or mask_issue):
        missing = "Upload a valid trimap to continue." if is_trimap else "Upload a valid black-and-white mask to continue."
    elif mask_mode in ("Object selection", "Grayscale threshold") and selection is None:
        missing = "Open the mask editor and apply a selection to continue."

    params = (sigma, levels, radius, size)
    signature = (
        image.file_id if image else None, background.file_id if background else None,
        mask_mode, mask.file_id if mask else selection, threshold, params,
    )
    if missing:
        st.caption(missing)
    if st.button("Run pipeline", type="primary", width="stretch", disabled=missing is not None,
                 icon=":material/play_arrow:"):
        progress = "Generating a mask and four composites…" if mask_mode == "Auto mask" else "Generating four composites…"
        with st.spinner(progress, show_time=True):
            try:
                artifacts = run_demo(image, background, mask, selection, *params,
                                     threshold_mask=threshold is not None, is_trimap=is_trimap)
            except ValueError as error:
                st.error(str(error))
            except subprocess.TimeoutExpired:
                st.error("Processing exceeded 90 seconds. Try a smaller trimap." if is_trimap else
                         "Processing exceeded 90 seconds. Lower the processing resolution and try again.")
            except (OSError, RuntimeError) as error:
                st.error("The pipeline failed. Check the technical details before trying again.")
                with st.expander("Technical details"):
                    st.code(str(error.args[-1]) or str(error))
            else:
                st.session_state.latest_run = (signature, artifacts, image.name, background.name)

st.divider()
st.header("Results")
if "latest_run" not in st.session_state:
    with st.container(border=True):
        st.markdown("**No results yet**")
        st.caption("Run the pipeline to compare four composites, inspect the mask, and download the results.")
else:
    used_signature, artifacts, object_name, background_name = st.session_state.latest_run
    used_sigma, used_levels, used_radius, used_size = used_signature[-1]
    generated_masks = {
        "auto_mask.png": "Auto mask (U²-Netp)", "selection_mask.png": "Object selection",
        "threshold_mask.png": "Grayscale threshold",
    }
    generated_file = next((name for name in generated_masks if name in artifacts), None)
    used_trimap = used_signature[2] == "Upload trimap"
    mask_source = "Uploaded trimap" if used_trimap else generated_masks.get(generated_file, "Uploaded mask")
    if used_signature[-2] is not None:
        cutoff, polarity = used_signature[-2]
        mask_source = f"{mask_source} {cutoff} ({polarity})"
    if signature != used_signature:
        st.warning("Inputs or settings changed. The results and downloads below are from the previous run.")
    settings = f"Last run · {mask_source} · Sigma {used_sigma:g} · {used_levels} pyramid levels"
    if not used_trimap:
        settings += f" · Radius {used_radius} px · Max processing resolution {used_size} px"
    st.caption(settings)
    st.text(f"{object_name} → {background_name}")
    st.download_button("Download all results (.zip)", data=lambda: zip_results(artifacts),
                       file_name="matting-results.zip", mime="application/zip", on_click="ignore",
                       icon=":material/download:")
    composites, stages, detail = st.tabs(["Composites", "Mask and alpha matte", "Edge close-up"])
    with composites:
        for start in (0, 2):
            for column, (name, label) in zip(st.columns(2), COMPOSITES[start:start + 2], strict=True):
                column.image(artifacts[name], caption=label, width=320)
    with stages:
        for start in (0, 2):
            for column, (name, label) in zip(st.columns(2), STAGES[start:start + 2], strict=True):
                if used_trimap and name == "mask.png":
                    label = "Mask derived from alpha ≥ 0.5"
                column.image(artifacts[name], caption=label)
        foreground_download, mask_download = st.columns(2)
        foreground_download.download_button(
            "Download foreground (.png)", artifacts["foreground.png"],
            file_name="foreground.png", mime="image/png", on_click="ignore", icon=":material/download:",
        )
        if used_trimap:
            mask_download.download_button("Download alpha matte (.png)", artifacts["alpha.png"],
                                          file_name="alpha.png", mime="image/png", on_click="ignore")
        elif generated_file:
            label = {
                "auto_mask.png": "Download auto mask (.png)",
                "selection_mask.png": "Download selection mask (.png)",
                "threshold_mask.png": "Download threshold mask (.png)",
            }[generated_file]
            mask_download.download_button(label, data=artifacts[generated_file],
                                          file_name=generated_file, mime="image/png", on_click="ignore")
    with detail:
        st.image(artifacts["edge_zoom.png"], caption="The same object region in all four composites.")
