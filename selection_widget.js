export default function ({ parentElement, data, setTriggerValue }) {
  const root = parentElement.querySelector('.selection');
  const stage = root.querySelector('.stage');
  const image = stage.querySelector('img');
  const canvas = stage.querySelector('canvas');
  const buttons = [...root.querySelectorAll('[data-tool]')];
  const size = root.querySelector('input');
  const status = root.querySelector('[role=status]');
  const close = root.querySelector('[data-close]');
  const undo = root.querySelector('[data-undo]');
  const redo = root.querySelector('[data-redo]');
  const reset = root.querySelector('[data-reset]');
  const apply = root.querySelector('[data-apply]');
  const view = canvas.getContext('2d');
  const { width, height } = data;
  if (!root.editor) {
    const mask = document.createElement('canvas');
    mask.width = canvas.width = width;
    mask.height = canvas.height = height;
    image.src = data.image;
    root.editor = { mask, tool: 'brush', path: [], past: [], future: [], cursor: [width / 2, height / 2] };
    if (data.saved) {
      const saved = new Image();
      saved.onload = () => {
        mask.getContext('2d').drawImage(saved, 0, 0);
        draw();
      };
      saved.src = data.saved;
    }
  }
  const editor = root.editor;
  const ink = editor.mask.getContext('2d', { willReadFrequently: true });
  let stroke = null;

  function draw() {
    view.clearRect(0, 0, width, height);
    view.drawImage(editor.mask, 0, 0);
    view.globalCompositeOperation = 'source-in';
    view.fillStyle = '#00dcaa';
    view.fillRect(0, 0, width, height);
    view.globalCompositeOperation = 'source-over';
    if (editor.path.length) {
      trace(view, editor.path, false);
      view.strokeStyle = '#15191d';
      view.lineWidth = 3;
      view.stroke();
      view.strokeStyle = '#ffffff';
      view.lineWidth = 1;
      view.stroke();
      for (const [x, y] of editor.path) {
        view.fillStyle = '#ffffff';
        view.fillRect(x - 2, y - 2, 4, 4);
      }
    }
    if (editor.keyboard) {
      const [x, y] = editor.cursor;
      view.beginPath();
      view.arc(x, y, 5, 0, Math.PI * 2);
      view.lineWidth = 3;
      view.strokeStyle = '#15191d';
      view.stroke();
      view.lineWidth = 1;
      view.strokeStyle = '#ffffff';
      view.stroke();
    }
    close.disabled = editor.path.length < 3;
    undo.disabled = !editor.past.length;
    redo.disabled = !editor.future.length;
  }

  function trace(ctx, points, closed) {
    ctx.beginPath();
    ctx.moveTo(...points[0]);
    for (const point of points.slice(1)) ctx.lineTo(...point);
    if (closed) ctx.closePath();
  }

  function snapshot(withPixels) {
    return { path: editor.path, pixels: withPixels ? ink.getImageData(0, 0, width, height) : null };
  }

  function remember(withPixels = true) {
    if (editor.past.length === 16) editor.past.shift();
    editor.past.push(snapshot(withPixels));
    editor.future.length = 0;
  }

  function restore(from, to, message) {
    if (!from.length) return;
    const entry = from.pop();
    to.push(snapshot(entry.pixels !== null));
    editor.path = entry.path;
    if (entry.pixels) ink.putImageData(entry.pixels, 0, 0);
    status.textContent = message;
    draw();
  }

  function paint(from, to) {
    ink.globalCompositeOperation = editor.tool === 'eraser' ? 'destination-out' : 'source-over';
    ink.fillStyle = ink.strokeStyle = '#ffffff';
    ink.lineCap = 'round';
    ink.lineWidth = Number(size.value);
    if (from[0] === to[0] && from[1] === to[1]) {
      ink.beginPath();
      ink.arc(...to, ink.lineWidth / 2, 0, Math.PI * 2);
      ink.fill();
    } else {
      trace(ink, [from, to], false);
      ink.stroke();
    }
    ink.globalCompositeOperation = 'source-over';
  }

  function addPoint(point) {
    if (editor.tool === 'pen') {
      remember(false);
      editor.path = [...editor.path, point];
    } else {
      remember();
      paint(point, point);
    }
    status.textContent = 'Ada perubahan. Klik Pakai seleksi untuk menerapkannya.';
    draw();
  }

  function closePolygon() {
    if (editor.path.length < 3) return false;
    remember();
    trace(ink, editor.path, true);
    ink.fillStyle = '#ffffff';
    ink.fill();
    editor.path = [];
    draw();
    return true;
  }

  function pickTool(tool) {
    editor.tool = tool;
    for (const button of buttons) button.setAttribute('aria-pressed', String(button.dataset.tool === tool));
    size.disabled = tool === 'pen';
  }

  function pointAt(event) {
    const bounds = canvas.getBoundingClientRect();
    return [Math.max(0, Math.min(width - 1, (event.clientX - bounds.left) * width / bounds.width)),
      Math.max(0, Math.min(height - 1, (event.clientY - bounds.top) * height / bounds.height))];
  }

  for (const button of buttons) button.onclick = () => pickTool(button.dataset.tool);
  canvas.onpointerdown = (event) => {
    if (!event.isPrimary || event.button !== 0) return;
    editor.keyboard = false;
    canvas.focus({ preventScroll: true });
    const point = pointAt(event);
    addPoint(point);
    if (editor.tool !== 'pen') {
      canvas.setPointerCapture(event.pointerId);
      stroke = point;
    }
  };
  canvas.onpointermove = (event) => {
    if (!stroke || !event.isPrimary) return;
    const next = pointAt(event);
    paint(stroke, next);
    stroke = next;
    draw();
  };
  canvas.onpointerup = canvas.onpointercancel = canvas.onlostpointercapture = () => { stroke = null; };
  canvas.onkeydown = (event) => {
    const keys = {ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1]};
    if (keys[event.key]) {
      event.preventDefault();
      const [dx, dy] = keys[event.key];
      const step = event.shiftKey ? 1 : 8;
      editor.cursor = [Math.max(0, Math.min(width - 1, editor.cursor[0] + dx * step)),
        Math.max(0, Math.min(height - 1, editor.cursor[1] + dy * step))];
      editor.keyboard = true;
      draw();
    } else if (event.key === 'Enter' || event.key === ' ') {
      event.preventDefault();
      addPoint(editor.cursor);
    }
  };
  close.onclick = closePolygon;
  undo.onclick = () => restore(editor.past, editor.future, 'Perubahan diurungkan.');
  redo.onclick = () => restore(editor.future, editor.past, 'Perubahan diulangi.');
  root.onkeydown = (event) => {
    if (!(event.ctrlKey || event.metaKey) || event.altKey) return;
    const key = event.key.toLowerCase();
    if (key !== 'z' && key !== 'y') return;
    event.preventDefault();
    (key === 'y' || event.shiftKey ? redo : undo).click();
  };
  reset.onclick = () => {
    remember();
    ink.clearRect(0, 0, width, height);
    editor.path = [];
    status.textContent = 'Seleksi dikosongkan.';
    draw();
  };
  apply.onclick = () => {
    if (editor.path.length && !closePolygon()) {
      status.textContent = 'Pen memerlukan minimal tiga titik.';
      return;
    }
    const rgba = ink.getImageData(0, 0, width, height).data;
    let selected = 0;
    for (let i = 3; i < rgba.length; i += 4) selected += Number(rgba[i] >= 128);
    if (!selected || selected === width * height) {
      status.textContent = 'Tandai sebagian foto sebagai objek, bukan seluruh foto.';
      return;
    }
    setTriggerValue('applied', editor.mask.toDataURL('image/png'));
  };
  if (!status.textContent) status.textContent = 'Tandai objek, lalu klik Pakai seleksi.';
  pickTool(editor.tool);
  draw();
}
