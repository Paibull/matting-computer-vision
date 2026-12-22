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

ROOT = Path(__file__).resolve().parent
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
STAGES = (("mask.png", "Mask"), ("trimap.png", "Trimap"), ("alpha.png", "Alpha matte"))
ARTIFACTS = (
    *(name for name, _ in COMPOSITES + STAGES),
    "edge_zoom.png", "comparison.png", "ablation.png", "lab_scores.csv", "ablation_scores.csv",
)


def save_upload(upload, label, directory, stem, formats):
    if upload.size > MAX_BYTES:
        raise ValueError(f"{label} melebihi batas 15 MB.")
    try:
        with Image.open(upload) as image:
            image_format = image.format
            if image_format not in formats:
                raise ValueError(f"{label} harus berformat {' atau '.join(formats)}.")
            if image.width * image.height > MAX_PIXELS:
                raise ValueError(f"{label} terlalu besar. Gunakan gambar maksimal 32 megapiksel.")
            image.verify()
    except (Image.DecompressionBombError, UnidentifiedImageError, OSError, SyntaxError) as error:
        raise ValueError(f"{label} rusak atau tidak bisa dibaca.") from error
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
        raise ValueError(f"{label} melebihi batas 15 MB.")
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
        raise ValueError(f"{label} rusak atau tidak bisa dibaca.") from error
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


def uploaded_mask_issue(upload, expected_size):
    try:
        with Image.open(upload, formats=["PNG"]) as mask:
            if mask.size != expected_size:
                width, height = expected_size
                return f"Upload a mask that matches the object photo ({width} × {height} px)."
    except (Image.DecompressionBombError, OSError):
        return "This mask is unreadable. Upload a black-and-white PNG."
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


def run_demo(image_upload, background_upload, mask_upload, selection, sigma, levels, radius, size):
    with TemporaryDirectory(prefix="matting-demo-") as temporary:
        directory = Path(temporary)
        image = save_upload(image_upload, "Foto objek", directory, "image", ("JPEG", "PNG"))
        background = save_upload(background_upload, "Foto latar", directory, "background", ("JPEG", "PNG"))
        if mask_upload is not None:
            mask = save_upload(mask_upload, "Mask", directory, "mask", ("PNG",))
        elif selection is not None:
            mask = directory / "selection_mask.png"
            save_selection(image, mask, selection)
        else:
            mask = directory / "auto_mask.png"
            create_auto_mask(image, mask)
        output = directory / "output"
        command = [
            sys.executable, str(ROOT / "run_all.py"),
            "--image", str(image), "--mask", str(mask), "--background", str(background),
            "--feather-sigma", str(sigma), "--pyramid-levels", str(levels),
            "--radius", str(radius), "--working-max-side", str(size), "--output-dir", str(output),
        ]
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
                if mask.name == "auto_mask.png" and "ketiga wilayah" in message:
                    message += " Jika Auto mask tidak sesuai, pilih Seleksi objek atau Upload mask."
                raise ValueError(message)
            raise RuntimeError("Pipeline berhenti sebelum selesai.", completed.stderr)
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
                <input type="range" min="4" max="88" value="36" aria-label="Brush size" title="Brush size" hidden>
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
    js=(ROOT / "selection_widget.js").read_text(encoding="utf-8"),
)


@st.dialog("Object selection", width="large")
def open_mask_editor(file_id, preview, selection):
    selector_key = f"object_selection_{file_id}"
    result_key = "region_detection"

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
        key=selector_key, on_region_change=on_region, on_applied_change=lambda: None,
        data={**preview, "saved": selection, "minSide": MIN_SELECTION_SIDE,
              "detection": st.session_state.get(result_key)},
    )
    if editor.applied is not None:
        st.session_state.pop(result_key, None)
        st.session_state.applied_selection = (file_id, editor.applied)
        st.rerun()


st.title("Matting & Compositing")
st.caption("Closed-form matting · Alpha blending · Laplacian pyramid blending")
st.html("""
    <style>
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
        .st-key-photo_uploads [data-testid="stFileUploaderDropzone"]:hover,
        .st-key-photo_uploads [data-testid="stFileUploaderDropzone"]:focus-within {
            border-color: currentColor;
        }
        .st-key-photo_uploads [data-testid="stFileUploaderDropzoneInstructions"] {
            position: absolute;
            inset-inline: 1rem;
            inset-block-end: .65rem;
            text-align: start;
        }
    </style>
""")

inputs, parameters = st.columns([3, 2], gap="large")
mask = selection = None
with inputs:
    with st.container(key="photo_uploads"):
        object_column, background_column = st.columns(2)
        with object_column:
            image, object_preview = photo_uploader("Foto objek")
        with background_column:
            background, _ = photo_uploader("Foto latar target")
    selected_file, saved_mask = st.session_state.get("applied_selection", (None, None))
    if image is None or selected_file != image.file_id:
        st.session_state.pop("applied_selection", None)
        saved_mask = None
    mask_mode = st.radio("Sumber mask", ["Auto mask", "Seleksi objek", "Upload mask"], horizontal=True)
    if mask_mode == "Auto mask":
        st.caption("Mask dibuat otomatis dari foto objek.")
    elif mask_mode == "Upload mask":
        mask = st.file_uploader("Mask hitam-putih", type=["png"], max_upload_size=15,
                                help="Mask harus seukuran foto objek; putih = objek.")
    elif mask_mode == "Seleksi objek":
        if image is None:
            st.caption("Unggah foto objek untuk membuka editor.")
        else:
            selection = saved_mask
            editor_label = "Edit selection" if selection is not None else "Open mask editor"
            if st.button(editor_label, icon=":material/crop_free:", key="open_mask_editor"):
                st.session_state.pop("region_detection", None)
                open_mask_editor(image.file_id, object_preview, selection)
            if selection is not None:
                st.caption("Mask manual siap dipakai.")
with parameters:
    st.subheader("Parameter")
    st.caption("Ubah parameter untuk menyesuaikan tepi objek dan hasil blending.")
    sigma = st.slider("Feathering sigma", 0.0, 4.0, 1.0, 0.25,
                      help="Sigma lebih besar melembutkan tepi pada alpha blending. Nilai 0 menonaktifkan feathering.")
    levels = st.slider("Laplacian pyramid levels", 1, 5, 5,
                       help="Lebih banyak level memperluas transisi blending. Pada objek tipis, detail tepi bisa berkurang atau muncul halo effect.")
    radius = st.slider("Radius trimap (px)", 1, 8, 3,
                       help="Radius lebih besar memperlebar wilayah unknown di sekitar batas mask.")
    size = st.selectbox("Sisi terpanjang gambar kerja (px)", [256, 384, 512, 640], index=1)

submitted = st.button("Jalankan pipeline", type="primary")

if submitted:
    st.session_state.pop("demo_result", None)
    if image is None or background is None:
        st.error("Unggah foto objek dan foto latar sebelum menjalankan pipeline.")
    elif mask_mode == "Upload mask" and mask is None:
        st.error("Unggah mask hitam-putih atau pilih mode Auto mask.")
    elif mask_mode == "Seleksi objek" and selection is None:
        st.error("Buka editor mask, tandai objek, lalu klik Pakai seleksi.")
    else:
        progress = (
            "Membuat Auto mask, menghitung alpha matte, dan membuat komposit…"
            if mask_mode == "Auto mask" else "Menghitung alpha matte dan membuat empat komposit…"
        )
        with st.spinner(progress, show_time=True):
            try:
                artifacts = run_demo(image, background, mask, selection, sigma, levels, radius, size)
            except ValueError as error:
                st.error(str(error))
            except subprocess.TimeoutExpired:
                st.error("Pemrosesan melebihi 90 detik. Kurangi ukuran gambar kerja, lalu coba lagi.")
            except (OSError, RuntimeError) as error:
                st.error("Pipeline gagal. Periksa dependensi dan pesan teknis sebelum mencoba lagi.")
                with st.expander("Pesan teknis"):
                    st.code(str(error.args[-1]) or str(error))
            else:
                st.session_state.demo_result = (artifacts, (sigma, levels, radius, size))

st.divider()
st.header("Hasil")
if "demo_result" not in st.session_state:
    st.caption("Setelah pipeline selesai, empat komposit, alpha matte, dan zoom tepi tampil di sini.")
else:
    artifacts, (used_sigma, used_levels, used_radius, used_size) = st.session_state.demo_result
    generated_masks = {"auto_mask.png": "Auto mask (U²-Netp)", "selection_mask.png": "Seleksi objek"}
    generated_file = next((name for name in generated_masks if name in artifacts), None)
    mask_source = generated_masks.get(generated_file, "Mask unggahan")
    st.caption(f"Hasil terakhir · {mask_source} · Sigma {used_sigma:g} · {used_levels} pyramid levels · "
               f"Radius {used_radius} px · Sisi terpanjang {used_size} px")
    composites, stages, detail = st.tabs(["Komposit", "Mask dan alpha matte", "Zoom tepi"])
    with composites:
        for start in (0, 2):
            for column, (name, label) in zip(st.columns(2), COMPOSITES[start:start + 2], strict=True):
                column.image(artifacts[name], caption=label)
    with stages:
        for column, (name, label) in zip(st.columns(3), STAGES, strict=True):
            column.image(artifacts[name], caption=label)
        if generated_file:
            label = "Unduh Auto mask (.png)" if generated_file == "auto_mask.png" else "Unduh mask seleksi (.png)"
            st.download_button(label, data=artifacts[generated_file],
                               file_name=generated_file, mime="image/png", on_click="ignore")
    with detail:
        st.image(artifacts["edge_zoom.png"], caption="Area objek yang sama pada keempat komposit.")
    st.download_button("Unduh semua hasil (.zip)", data=zip_results(artifacts),
                       file_name="matting-results.zip", mime="application/zip", on_click="ignore")
