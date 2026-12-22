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
from PIL import Image, ImageOps, UnidentifiedImageError

ROOT = Path(__file__).resolve().parent
MAX_BYTES = 15 * 1024 * 1024
MAX_PIXELS = 32_000_000
PREVIEW_SIZE = (1024, 720)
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


def create_auto_mask(image_path, mask_path):
    try:
        from rembg import remove

        model = auto_mask_model()
    except (ImportError, OSError, RuntimeError) as error:
        raise ValueError(
            "Model Auto mask tidak bisa dimuat. Periksa instalasi dan koneksi untuk unduhan "
            "pertama, atau unggah mask sendiri."
        ) from error
    with Image.open(image_path) as image:
        prediction = remove(image, session=model, only_mask=True)
    binary = prediction.point([0] * 128 + [255] * 128)
    if binary.getextrema() != (0, 255):
        raise ValueError("Auto mask tidak menemukan batas objek. Unggah mask sendiri.")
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
                raise ValueError("Gunakan foto JPG atau PNG maksimal 32 megapiksel.")
            preview = ImageOps.exif_transpose(image).convert("RGB")
            preview.thumbnail(PREVIEW_SIZE, Image.Resampling.LANCZOS)
            buffer = io.BytesIO()
            preview.save(buffer, format="JPEG", quality=90)
    except (Image.DecompressionBombError, UnidentifiedImageError, OSError, SyntaxError) as error:
        raise ValueError(f"{label} rusak atau tidak bisa dibaca.") from error
    data = {
        "image": "data:image/jpeg;base64," + base64.b64encode(buffer.getbuffer()).decode("ascii"),
        "width": preview.width,
        "height": preview.height,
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
                    height: 11rem;
                    background: url("{preview['image']}") center / contain no-repeat;
                }}
            </style>
        """)
    return upload, preview


def save_selection(image_path, mask_path, selection):
    prefix = "data:image/png;base64,"
    if not isinstance(selection, str) or not selection.startswith(prefix) or len(selection) > 1_900_000:
        raise ValueError("Seleksi tidak valid. Tandai objek dan klik Pakai seleksi.")
    try:
        content = base64.b64decode(selection[len(prefix):], validate=True)
        with Image.open(io.BytesIO(content), formats=["PNG"]) as drawn:
            if drawn.mode != "RGBA" or not (0 < drawn.width <= PREVIEW_SIZE[0] and 0 < drawn.height <= PREVIEW_SIZE[1]):
                raise ValueError("Ukuran atau format seleksi tidak valid.")
            binary = drawn.getchannel("A").point([0] * 128 + [255] * 128)
    except (binascii.Error, Image.DecompressionBombError, UnidentifiedImageError, OSError, SyntaxError) as error:
        raise ValueError("Seleksi tidak bisa dibaca. Tandai objek lagi.") from error
    if binary.getextrema() != (0, 255):
        raise ValueError("Seleksi harus mencakup objek dan menyisakan area latar.")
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
        <section class="selection" aria-label="Editor seleksi objek">
            <div class="tools" aria-label="Alat seleksi" role="group">
                <button type="button" data-tool="brush">Brush · Tambah</button>
                <button type="button" data-tool="pen">Pen</button>
                <button type="button" data-tool="eraser">Eraser · Hapus</button>
                <label>Ukuran brush <input type="range" min="4" max="88" value="22"></label>
            </div>
            <div class="stage">
                <img alt="Foto objek untuk diseleksi">
                <canvas tabindex="0" aria-label="Area seleksi objek"
                    aria-description="Gunakan pointer, atau tombol panah dan Enter untuk menandai titik."></canvas>
            </div>
            <div class="tools">
                <button type="button" data-close>Tutup polygon</button>
                <button type="button" data-undo title="Ctrl/⌘+Z" aria-keyshortcuts="Control+Z Meta+Z">Urungkan</button>
                <button type="button" data-redo title="Ctrl/⌘+Shift+Z atau Ctrl+Y"
                    aria-keyshortcuts="Control+Shift+Z Meta+Shift+Z Control+Y">Ulangi</button>
                <button type="button" data-reset>Kosongkan</button>
                <button type="button" data-apply>Pakai seleksi</button>
            </div>
            <div role="status"></div>
        </section>
    """,
    css="""
        .selection { display: grid; gap: .6rem; }
        .tools { display: flex; flex-wrap: wrap; align-items: center; gap: .4rem; }
        .tools label { display: flex; gap: .5rem; align-items: center; font-size: .9rem; }
        button {
            font: inherit; padding: .35rem .65rem; border: 1px solid var(--st-border-color);
            color: var(--st-text-color); background: var(--st-background-color); border-radius: .45rem;
        }
        button:not(:disabled) { cursor: pointer; }
        button:disabled { opacity: .45; }
        button[aria-pressed=true] { font-weight: 600; border-color: currentColor; background: var(--st-secondary-background-color); }
        button:focus-visible, canvas:focus-visible { outline: 2px solid var(--st-primary-color); outline-offset: 2px; }
        [data-apply] { font-weight: 600; }
        .stage { position: relative; width: fit-content; max-width: 100%; margin-inline: auto; }
        .stage img { display: block; max-width: 100%; max-height: 65dvh; width: auto; height: auto; }
        .stage canvas { position: absolute; inset: 0; width: 100%; height: 100%; opacity: .55; cursor: crosshair; touch-action: none; }
        [role=status] { font-size: .9rem; }
    """,
    js=(ROOT / "selection_widget.js").read_text(encoding="utf-8"),
)


@st.dialog("Seleksi objek", width="large")
def open_mask_editor(file_id, preview, selection):
    st.caption("Hijau menandai area yang dipertahankan. Tambah dengan Brush atau Pen, lalu rapikan dengan Eraser.")
    editor = object_selector(
        key=f"object_selection_{file_id}", data={**preview, "saved": selection},
        on_applied_change=lambda: None,
    )
    if editor.applied is not None:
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
            if st.button("Buka editor mask"):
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
