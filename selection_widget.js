const ZOOM_STEPS = [1, 1.5, 2, 3, 4];
const TOOL_HINTS = {
  detect: 'Drag a box around the object. Leave a little background.',
  brush: 'Brush over an area to detect only the object pixels beneath the stroke.',
  eraser: 'Brush over the mask to remove pixels.',
  pan: 'Drag to move around the zoomed photo.',
};
const ARROWS = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] };

function newCanvas(width, height) {
  const canvas = document.createElement('canvas');
  canvas.width = width;
  canvas.height = height;
  return canvas;
}

export default function ({ parentElement, data, setTriggerValue }) {
  const root = parentElement.querySelector('.selection');
  const viewport = root.querySelector('.viewport');
  const stage = root.querySelector('.stage');
  const canvas = stage.querySelector('canvas');
  const size = root.querySelector('input');
  const tools = root.querySelectorAll('button[data-tool]');
  const undo = root.querySelector('[data-undo]');
  const redo = root.querySelector('[data-redo]');
  const apply = root.querySelector('[data-apply]');
  const status = root.querySelector('[role=status]');
  const hint = root.querySelector('#tool-hint');
  const zoomOut = root.querySelector('[data-zoom=out]');
  const zoomFit = root.querySelector('[data-zoom=fit]');
  const zoomIn = root.querySelector('[data-zoom=in]');
  const view = canvas.getContext('2d');
  const { width, height, minSide, detection } = data;
  const opening = !root.editor;
  if (opening) {
    canvas.width = width;
    canvas.height = height;
    const photo = stage.querySelector('img');
    photo.width = width;
    photo.height = height;
    photo.src = data.image;
    root.editor = {
      mask: newCanvas(width, height), history: [], index: 0,
      tool: 'detect', cursor: [width / 2, height / 2], zoom: 0,
    };
  }
  const editor = root.editor;
  const ink = editor.mask.getContext('2d', { willReadFrequently: true });
  const busy = () => Boolean(editor.pending !== undefined || editor.loading || editor.saving);
  const painting = () => editor.tool === 'brush' || editor.tool === 'eraser';

  function outline() {
    view.strokeStyle = '#111';
    view.lineWidth = 3;
    view.stroke();
    view.strokeStyle = '#fff';
    view.lineWidth = 1.5;
    view.stroke();
  }

  function paintView() {
    view.clearRect(0, 0, width, height);
    view.drawImage(editor.mask, 0, 0);
    view.globalCompositeOperation = 'source-in';
    view.fillStyle = '#00dcaa';
    view.fillRect(0, 0, width, height);
    view.globalCompositeOperation = 'source-over';
    if (editor.brushing) {
      view.globalAlpha = .45;
      view.drawImage(editor.guide, 0, 0);
      view.globalAlpha = 1;
    }
    if (editor.anchor) {
      const [x, y] = editor.anchor;
      view.beginPath();
      view.rect(x, y, editor.cursor[0] - x, editor.cursor[1] - y);
      view.setLineDash([5, 4]);
      outline();
      view.setLineDash([]);
    } else if (!busy() && ((editor.hover && painting()) || editor.keyboard)) {
      view.beginPath();
      view.arc(...editor.cursor, painting() ? Number(size.value) / 2 : 4, 0, 2 * Math.PI);
      outline();
    }
  }

  function render() {
    const locked = busy();
    canvas.setAttribute('aria-busy', String(locked));
    canvas.dataset.tool = editor.tool;
    status.textContent = editor.message || '';
    hint.textContent = TOOL_HINTS[editor.tool];
    for (const button of tools) {
      button.disabled = locked;
      button.setAttribute('aria-pressed', String(button.dataset.tool === editor.tool));
    }
    size.hidden = !painting();
    size.disabled = locked;
    undo.disabled = !editor.index || locked;
    redo.disabled = editor.index === editor.history.length || locked;
    apply.disabled = !editor.index || locked;
    zoomOut.disabled = !editor.zoom;
    zoomFit.disabled = !editor.zoom;
    zoomIn.disabled = editor.zoom === ZOOM_STEPS.length - 1;
    zoomFit.textContent = `${ZOOM_STEPS[editor.zoom] * 100}%`;
    paintView();
  }

  function fitStage() {
    const scale = Math.min(viewport.clientWidth / width, viewport.clientHeight / height) * ZOOM_STEPS[editor.zoom];
    stage.style.width = `${Math.floor(width * scale)}px`;
    stage.style.height = `${Math.floor(height * scale)}px`;
  }

  function zoomTo(index, clientX, clientY) {
    const next = Math.max(0, Math.min(index, ZOOM_STEPS.length - 1));
    if (next === editor.zoom || editor.pointer !== undefined) return;
    const frame = viewport.getBoundingClientRect();
    const x = clientX ?? frame.left + frame.width / 2;
    const y = clientY ?? frame.top + frame.height / 2;
    const before = stage.getBoundingClientRect();
    const u = (x - before.left) / before.width;
    const v = (y - before.top) / before.height;
    editor.zoom = next;
    editor.hover = editor.keyboard = false;
    editor.anchor = null;
    fitStage();
    const after = stage.getBoundingClientRect();
    viewport.scrollBy(after.left + u * after.width - x, after.top + v * after.height - y);
    render();
  }

  function paint(context, diameter, from, to) {
    context.fillStyle = context.strokeStyle = '#fff';
    context.lineCap = 'round';
    context.lineWidth = diameter;
    context.beginPath();
    if (from === to) {
      context.arc(...to, diameter / 2, 0, 2 * Math.PI);
      context.fill();
    } else {
      context.moveTo(...from);
      context.lineTo(...to);
      context.stroke();
    }
  }

  function erase(diameter, from, to) {
    ink.globalCompositeOperation = 'destination-out';
    paint(ink, diameter, from, to);
    ink.globalCompositeOperation = 'source-over';
  }

  function remember(action) {
    editor.history.length = editor.index;
    editor.history.push(action);
    editor.index++;
  }

  function replay() {
    ink.clearRect(0, 0, width, height);
    for (let i = 0; i < editor.index; i++) {
      const action = editor.history[i];
      if (action.bitmap) ink.drawImage(action.bitmap, action.left, action.top);
      else {
        const points = action.points;
        for (let j = 0; j < points.length; j++) erase(action.size, points[Math.max(0, j - 1)], points[j]);
      }
    }
    render();
  }

  async function loadLayer(src, left, top, announce) {
    editor.loading = true;
    try {
      const bitmap = new Image();
      bitmap.src = src;
      await bitmap.decode();
      remember({ bitmap, left, top });
      ink.drawImage(bitmap, left, top);
      editor.message = announce ? 'Object detected.' : '';
    } catch {
      editor.message = 'Could not read the mask.';
    } finally {
      editor.loading = false;
      render();
    }
  }

  function submitArea(x0, y0, x1, y1, brushDiameter) {
    const pad = brushDiameter ? Math.max(brushDiameter, minSide) : 0;
    const box = [Math.max(0, Math.floor(Math.min(x0, x1) - pad)),
      Math.max(0, Math.floor(Math.min(y0, y1) - pad)),
      Math.min(width, Math.ceil(Math.max(x0, x1) + pad)),
      Math.min(height, Math.ceil(Math.max(y0, y1) + pad))];
    const [left, top, right, bottom] = box;
    const w = right - left;
    const h = bottom - top;
    if (Math.min(w, h) < minSide) {
      editor.anchor = null;
      editor.message = 'Draw a larger box.';
      render();
      return;
    }
    const request = { id: Date.now(), box };
    if (brushDiameter) {
      const crop = newCanvas(w, h);
      crop.getContext('2d').drawImage(editor.guide, left, top, w, h, 0, 0, w, h);
      request.brush = crop.toDataURL('image/png');
    }
    editor.message = 'Detecting object…';
    editor.pending = request.id;
    render();
    setTriggerValue('region', request);
  }

  function pointAt(event) {
    const bounds = canvas.getBoundingClientRect();
    return [Math.max(0, Math.min(width, (event.clientX - bounds.left) * width / bounds.width)),
      Math.max(0, Math.min(height, (event.clientY - bounds.top) * height / bounds.height))];
  }

  function startBrush(point) {
    editor.guide ??= newCanvas(width, height);
    const ctx = editor.guide.getContext('2d');
    ctx.clearRect(0, 0, width, height);
    const sizePx = Number(size.value);
    const [x, y] = point;
    editor.brushing = { ctx, size: sizePx, last: point, bounds: [x, y, x, y] };
    paint(ctx, sizePx, point, point);
  }

  function brushTo(point) {
    const stroke = editor.brushing;
    const [x, y] = point;
    const bounds = stroke.bounds;
    bounds[0] = Math.min(x, bounds[0]);
    bounds[1] = Math.min(y, bounds[1]);
    bounds[2] = Math.max(x, bounds[2]);
    bounds[3] = Math.max(y, bounds[3]);
    paint(stroke.ctx, stroke.size, stroke.last, point);
    stroke.last = point;
  }

  function startErase(point) {
    editor.erasing = { size: Number(size.value), points: [point] };
    remember(editor.erasing);
    erase(editor.erasing.size, point, point);
  }

  for (const button of tools) button.onclick = () => {
    editor.tool = button.dataset.tool;
    editor.anchor = null;
    editor.hover = editor.keyboard = false;
    editor.message = '';
    render();
  };
  size.oninput = paintView;
  zoomIn.onclick = () => zoomTo(editor.zoom + 1);
  zoomOut.onclick = () => zoomTo(editor.zoom - 1);
  zoomFit.onclick = () => zoomTo(0);
  viewport.onwheel = event => {
    if (!event.ctrlKey && !event.metaKey) return;
    event.preventDefault();
    if (event.deltaY) zoomTo(editor.zoom + (event.deltaY < 0 ? 1 : -1), event.clientX, event.clientY);
  };
  canvas.onpointerdown = event => {
    if (!event.isPrimary || event.button !== 0 || busy()) return;
    canvas.focus({ preventScroll: true });
    canvas.setPointerCapture(event.pointerId);
    editor.pointer = event.pointerId;
    if (editor.tool === 'pan') {
      editor.pan = [event.clientX, event.clientY];
      canvas.setAttribute('data-panning', '');
      return;
    }
    editor.cursor = pointAt(event);
    editor.hover = true;
    editor.keyboard = false;
    editor.message = '';
    if (editor.tool === 'detect') editor.anchor = editor.cursor;
    else if (editor.tool === 'brush') startBrush(editor.cursor);
    else startErase(editor.cursor);
    render();
  };
  canvas.onpointermove = event => {
    if (busy() || !event.isPrimary) return;
    if (editor.pan) {
      viewport.scrollBy(editor.pan[0] - event.clientX, editor.pan[1] - event.clientY);
      editor.pan = [event.clientX, event.clientY];
      return;
    }
    if (!painting() && !editor.anchor) return;
    editor.hover = true;
    editor.keyboard = false;
    editor.cursor = pointAt(event);
    if (editor.brushing) brushTo(editor.cursor);
    else if (editor.erasing) {
      const { points, size: diameter } = editor.erasing;
      erase(diameter, points.at(-1), editor.cursor);
      points.push(editor.cursor);
    }
    paintView();
  };
  canvas.onpointerup = event => {
    if (event.pointerId !== editor.pointer || busy()) return;
    if (editor.anchor) {
      editor.cursor = pointAt(event);
      submitArea(...editor.anchor, ...editor.cursor);
    } else if (editor.brushing) {
      const { bounds, size: diameter } = editor.brushing;
      brushTo(pointAt(event));
      submitArea(...bounds, diameter);
    }
    editor.pointer = editor.erasing = editor.pan = undefined;
    canvas.removeAttribute('data-panning');
    render();
  };
  canvas.onpointercancel = canvas.onlostpointercapture = () => {
    editor.pointer = editor.erasing = editor.pan = undefined;
    canvas.removeAttribute('data-panning');
    if (!busy()) editor.anchor = editor.brushing = null;
    render();
  };
  canvas.onpointerleave = () => {
    editor.hover = false;
    paintView();
  };
  canvas.onblur = () => {
    editor.keyboard = false;
    paintView();
  };
  canvas.onkeydown = event => {
    if (busy() || event.ctrlKey || event.metaKey || event.altKey) return;
    if (Object.hasOwn(ARROWS, event.key)) {
      event.preventDefault();
      const [dx, dy] = ARROWS[event.key];
      if (editor.tool === 'pan') {
        viewport.scrollBy(32 * dx, 32 * dy);
        return;
      }
      const step = event.shiftKey ? 1 : 8;
      editor.cursor = [Math.max(0, Math.min(width, editor.cursor[0] + dx * step)),
        Math.max(0, Math.min(height, editor.cursor[1] + dy * step))];
      editor.keyboard = true;
      paintView();
    } else if ((event.key === 'Enter' || event.key === ' ') && editor.tool !== 'pan') {
      event.preventDefault();
      if (editor.tool === 'brush') {
        startBrush(editor.cursor);
        submitArea(...editor.brushing.bounds, editor.brushing.size);
      } else if (editor.tool === 'eraser') {
        startErase(editor.cursor);
        editor.erasing = undefined;
      } else if (editor.anchor) submitArea(...editor.anchor, ...editor.cursor);
      else editor.anchor = editor.cursor;
      render();
    }
  };
  undo.onclick = () => {
    editor.index--;
    editor.message = '';
    replay();
  };
  redo.onclick = () => {
    editor.index++;
    editor.message = '';
    replay();
  };
  root.onkeydown = event => {
    if (!(event.ctrlKey || event.metaKey) || event.altKey) return;
    const key = event.key.toLowerCase();
    if (key !== 'z' && key !== 'y') return;
    event.preventDefault();
    (key === 'y' || event.shiftKey ? redo : undo).click();
  };
  apply.onclick = () => {
    const rgba = ink.getImageData(0, 0, width, height).data;
    let selected = false;
    let background = false;
    for (let i = 3; i < rgba.length && !(selected && background); i += 4) {
      if (rgba[i] >= 128) selected = true;
      else background = true;
    }
    if (!selected || !background) {
      editor.message = 'The mask needs both object and background pixels.';
      render();
      return;
    }
    editor.saving = true;
    render();
    setTriggerValue('applied', editor.mask.toDataURL('image/png'));
  };
  fitStage();
  const resize = new ResizeObserver(fitStage);
  resize.observe(viewport);
  if (opening && data.saved) loadLayer(data.saved, 0, 0, false);
  if (detection && detection.id === editor.pending) {
    editor.pending = undefined;
    editor.anchor = editor.brushing = null;
    if (detection.error) editor.message = detection.error;
    else loadLayer(detection.mask, detection.left, detection.top, true);
  }
  render();
  return () => resize.disconnect();
}
