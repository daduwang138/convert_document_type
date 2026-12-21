/* ==========================================================================
   4. 格式转换工作区
   ========================================================================== */

function addFiles(incoming) {
  const known = new Set(state.files.map(fileKey));
  for (const file of incoming) {
    const key = fileKey(file);
    if (!known.has(key)) {
      state.files.push(file);
      known.add(key);
    }
  }
  renderFiles();
  renderTargets();
}

function clearFiles() {
  if (!state.files.length) return;
  state.files = [];
  renderFiles();
  renderTargets();
}

function renderFiles() {
  fileList.innerHTML = '';
  const totalBytes = state.files.reduce((sum, file) => sum + (file.size || 0), 0);
  if (fileSummary) {
    fileSummary.textContent = state.files.length
      ? `已添加 ${state.files.length} 个文件 · 共 ${humanSize(totalBytes)}`
      : '尚未添加文件';
  }
  if (clearFilesBtn) clearFilesBtn.hidden = !state.files.length;
  if (dropzone) dropzone.classList.toggle('has-files', state.files.length > 0);
  const hasPdf = state.files.some((file) => formatOf(file.name) === 'pdf');
  if (pdfPasswordField) pdfPasswordField.hidden = !hasPdf;
  if (!hasPdf && pdfPassword) pdfPassword.value = '';

  state.files.forEach((file, index) => {
    const item = el('li', 'file-item');
    const ext = el('span', 'file-ext', formatOf(file.name));
    const name = el('span', 'file-name', file.name);
    name.title = file.name;
    const size = el('span', 'file-size', humanSize(file.size));
    const remove = el('button', 'remove-btn', '×');
    remove.type = 'button';
    remove.title = '移除';
    remove.setAttribute('aria-label', `移除 ${file.name}`);
    remove.onclick = () => {
      state.files.splice(index, 1);
      renderFiles();
      renderTargets();
    };
    item.append(ext, name, size, remove);
    fileList.appendChild(item);
  });
}

function targetsFor(files) {
  const byTarget = new Map();
  for (const capability of state.capabilities) {
    if (!byTarget.has(capability.target)) byTarget.set(capability.target, new Set());
    byTarget.get(capability.target).add(capability.source);
  }
  return [...byTarget.entries()]
    .filter(([, sources]) => files.every((file) => sources.has(formatOf(file.name))))
    .map(([target]) => target)
    .sort();
}

let targetGalleryEntries = [];

function paintTargetGallery() {
  if (!targetGallery) return;
  targetGallery.innerHTML = '';
  if (!targetGalleryEntries.length) return;

  const groups = new Map(TARGET_GROUPS.map((group) => [group.id, group]));
  const extraTargets = targetGalleryEntries.filter((entry) => !groups.has(entry.meta.group));
  if (extraTargets.length) groups.set('other', { id: 'other', label: '其他格式' });

  for (const group of groups.values()) {
    const entries = targetGalleryEntries.filter((entry) => entry.meta.group === group.id);
    if (!entries.length) continue;
    const section = el('section', 'target-group');
    section.appendChild(el('h3', 'target-group-title', group.label));
    const grid = el('div', 'target-grid');
    for (const entry of entries) {
      const card = el('button', 'target-card');
      card.type = 'button';
      card.dataset.target = entry.target;
      card.setAttribute('role', 'radio');
      card.setAttribute('aria-checked', String(state.target === entry.target));
      card.classList.toggle('active', state.target === entry.target);
      card.disabled = !entry.enabled;
      if (!entry.enabled) card.classList.add('unavailable');

      const badge = el('span', 'target-ext', entry.target.toUpperCase());
      const copy = el('span', 'target-copy');
      copy.appendChild(el('strong', 'target-name', entry.meta.label));
      const noteText = entry.enabled
        ? (entry.primary && QUALITY[entry.primary.quality] ? QUALITY[entry.primary.quality] : '可用')
        : '当前不可用';
      copy.appendChild(el('small', 'target-note', noteText));
      card.append(badge, copy);
      if (!entry.enabled) {
        card.title = entry.primary?.reason || '当前不可用';
      } else {
        card.title = `${entry.meta.label}（${entry.target.toUpperCase()}）`;
      }
      card.addEventListener('click', () => selectTarget(entry.target));
      grid.appendChild(card);
    }
    section.appendChild(grid);
    targetGallery.appendChild(section);
  }
}

function paintTargetPlaceholder(message, isError = false) {
  targetGalleryEntries = [];
  if (targetGallery) {
    targetGallery.innerHTML = '';
    const empty = el('div', `target-empty${isError ? ' is-error' : ''}`);
    empty.appendChild(el('strong', '', message));
    empty.appendChild(el('span', '', '添加文件后，会自动筛选当前文件共同支持的输出格式。'));
    targetGallery.appendChild(empty);
  }
}

function selectTarget(target) {
  if (!target) return;
  state.target = target;
  if (targetSelect) targetSelect.value = target;
  if (convertBtnLabel) convertBtnLabel.textContent = `开始转换为 ${target.toUpperCase()}`;
  paintTargetGallery();
  renderTargetInfo();
  setHint('');
}

function renderTargets() {
  targetSelect.innerHTML = '';

  const showPlaceholder = (message, { hintText = message, isError = false } = {}) => {
    targetSelect.appendChild(new Option(message, ''));
    targetSelect.disabled = true;
    state.target = '';
    convertBtn.disabled = true;
    if (convertBtnLabel) convertBtnLabel.textContent = '开始转换';
    targetInfo.hidden = true;
    if (layoutField) layoutField.hidden = true;
    renderImageExportField();
    paintTargetPlaceholder(message, isError);
    setHint(hintText, isError);
  };

  if (!state.capabilitiesLoaded) {
    const message = state.capabilitiesError || '正在加载转换能力…';
    showPlaceholder(message, { isError: Boolean(state.capabilitiesError) });
    return;
  }
  if (!state.files.length) {
    showPlaceholder('请先添加文件', { hintText: '添加文件后选择目标格式，即可开始本地转换' });
    return;
  }

  const sources = [...new Set(state.files.map((file) => formatOf(file.name)))];
  const unsupported = state.files
    .map((file) => file.name)
    .filter((name) => !state.capabilities.some((item) => item.source === formatOf(name)));
  const targets = targetsFor(state.files);

  if (!targets.length) {
    showPlaceholder('所选文件暂无共同的目标格式', {
      hintText: unsupported.length
        ? `暂不支持这些文件：${unsupported.join('、')}`
        : '所选文件组合暂无共同目标格式',
      isError: true,
    });
    return;
  }

  const previous = state.target;
  let firstEnabled = null;
  targetGalleryEntries = [];
  for (const target of targets) {
    const rows = state.capabilities.filter(
      (item) => item.target === target && sources.includes(item.source)
    );
    const enabled = sources.every((source) =>
      rows.some((item) => item.source === source && item.available)
    );
    const primary = rows.find((item) => item.source === sources[0] && item.available)
      || rows.find((item) => item.source === sources[0])
      || rows.find((item) => item.available)
      || rows[0];
    if (enabled && !firstEnabled) firstEnabled = target;

    const option = new Option(enabled ? target.toUpperCase() : `${target.toUpperCase()}（不可用）`, target);
    option.disabled = !enabled;
    targetSelect.appendChild(option);
    targetGalleryEntries.push({ target, enabled, primary, meta: targetMeta(target) });
  }

  const availableTargets = new Set(targets.filter((target) =>
    sources.every((source) => state.capabilities.some((item) =>
      item.target === target && item.source === source && item.available))
  ));
  state.target = availableTargets.has(previous) ? previous : (firstEnabled || '');
  targetSelect.value = state.target;
  targetSelect.disabled = !firstEnabled;
  convertBtn.disabled = !state.target || unsupported.length > 0;
  if (convertBtnLabel) {
    convertBtnLabel.textContent = state.target
      ? `开始转换为 ${state.target.toUpperCase()}`
      : '开始转换';
  }
  paintTargetGallery();
  setHint(
    unsupported.length
      ? `请先移除暂不支持的文件：${unsupported.join('、')}`
      : (!firstEnabled ? '当前文件组合没有可用目标格式' : ''),
    Boolean(unsupported.length) || !firstEnabled
  );
  renderTargetInfo();
}

function renderLayoutField() {
  if (!layoutField) return;
  const sources = [...new Set(state.files.map((file) => formatOf(file.name)))];
  const visible = state.target === 'docx' && sources.includes('pdf');
  layoutField.hidden = !visible;
  if (!visible) return;
  layoutRadios.forEach((radio) => {
    radio.checked = radio.value === state.layout;
  });
}

function renderImageExportField() {
  if (!imageExportField) return;
  const sources = [...new Set(state.files.map((file) => formatOf(file.name)))];
  const visible = Boolean(state.target)
    && IMAGE_EXPORT_TARGETS.has(state.target)
    && sources.length > 0
    && sources.every((source) => IMAGE_EXPORT_SOURCES.has(source));
  imageExportField.hidden = !visible;
  if (!visible) return;
  const background = $('img-background');
  const customWrap = $('img-bg-custom-wrap');
  if (background && customWrap) customWrap.hidden = background.value !== 'custom';
  const presetSelect = $('img-preset');
  const badge = $('image-preset-badge');
  if (presetSelect && badge) {
    badge.textContent = IMAGE_PRESET_LABELS[presetSelect.value] || '自定义';
  }
}

function applyImagePreset(name) {
  const preset = IMAGE_PRESETS[name];
  if (!preset) {
    renderImageExportField();
    return;
  }
  for (const [key, id] of Object.entries(IMAGE_FIELD_IDS)) {
    const node = $(id);
    if (node) node.value = preset[key];
  }
  renderImageExportField();
}

function appendImageExportOptions(form) {
  const addOptional = (name, id) => {
    const node = $(id);
    if (node && String(node.value).trim() !== '') form.append(name, String(node.value).trim());
  };
  const preset = $('img-preset');
  form.append('image_preset', preset ? preset.value : 'custom');
  addOptional('quality', 'img-quality');
  addOptional('target_size_kb', 'img-target-kb');
  addOptional('width', 'img-width');
  addOptional('height', 'img-height');
  addOptional('dpi', 'img-dpi');
  addOptional('rotate', 'img-rotate');
  addOptional('flip', 'img-flip');
  const background = $('img-background');
  const customColor = $('img-bg-custom');
  const backgroundValue = background ? background.value : 'keep';
  form.append(
    'background',
    backgroundValue === 'custom' && customColor ? customColor.value : backgroundValue
  );
  addOptional('color_mode', 'img-color-mode');
  addOptional('chroma_subsampling', 'img-subsampling');
  addOptional('metadata', 'img-metadata');
  addOptional('bit_depth', 'img-bit-depth');
  addOptional('palette_colors', 'img-palette-colors');
  addOptional('dither', 'img-dither');
  addOptional('tiff_compression', 'img-tiff-compression');
  addOptional('frames', 'img-frames');
  addOptional('ico_multi_size', 'img-ico-multi-size');
  addOptional('icc', 'img-icc');
}

function renderTargetInfo() {
  const target = state.target;
  renderLayoutField();
  renderImageExportField();
  const sources = [...new Set(state.files.map((file) => formatOf(file.name)))];
  const item = state.capabilities.find(
    (cap) => cap.target === target && sources.includes(cap.source)
  );
  if (!target || !item) {
    targetInfo.hidden = true;
    return;
  }
  targetInfo.hidden = false;
  $('ti-source').textContent = sources.join(' + ');
  $('ti-target').textContent = target.toUpperCase();
  $('ti-quality').textContent = QUALITY[item.quality] || item.quality || '';
  $('ti-quality').hidden = !item.quality;
  const available = sources.every((source) =>
    state.capabilities.some((cap) =>
      cap.target === target && cap.source === source && cap.available)
  );
  const stateNode = $('ti-state');
  stateNode.textContent = available ? '可用' : (item.reason || '当前不可用');
  stateNode.className = available ? 'state-ok' : 'state-off';
  $('ti-desc').textContent = item.label;
  const hintNode = $('ti-hint');
  if (item.hint) {
    hintNode.textContent = item.hint;
    hintNode.hidden = false;
  } else {
    hintNode.textContent = '';
    hintNode.hidden = true;
  }
}

targetSelect.addEventListener('change', () => selectTarget(targetSelect.value));

layoutRadios.forEach((radio) => {
  radio.addEventListener('change', () => {
    if (radio.checked) state.layout = radio.value;
  });
});

async function startConversion() {
  const target = state.target;
  if (!target || !state.files.length) return;

  const snapshot = [...state.files];
  const form = new FormData();
  snapshot.forEach((file) => form.append('files', file));
  form.append('target_format', target);
  if (target === 'docx' && state.files.some((file) => formatOf(file.name) === 'pdf')) {
    form.append('layout', state.layout || 'flow');
  }
  if (imageExportField && !imageExportField.hidden) appendImageExportOptions(form);
  if (pdfPassword && pdfPassword.value) form.append('password', pdfPassword.value);

  const previousLabel = convertBtnLabel ? convertBtnLabel.textContent : '';
  convertBtn.disabled = true;
  if (convertBtnLabel) convertBtnLabel.textContent = '正在提交…';
  setHint('正在提交任务…');
  try {
    const response = await apiFetch('/api/conversions', { method: 'POST', body: form });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) {
      const code = payload && payload.error && payload.error.code;
      if ((code === 'pdf_password_required' || code === 'pdf_password_invalid') && pdfPassword) {
        pdfPassword.focus();
        pdfPassword.select();
      }
      throw new Error(errorMessage(payload, '提交失败'));
    }

    const taskIds = payload.task_ids || [];
    if (pdfPassword) pdfPassword.value = '';
    taskIds.forEach((id, index) => {
      const file = snapshot[index];
      state.tasks.set(id, {
        id,
        source_name: file ? file.name : '未命名文件',
        source_format: file ? formatOf(file.name) : '',
        target_format: target,
        status: 'pending',
        progress: 0,
        created_at: coreNowIso(index),
      });
    });
    state.taskTotal += taskIds.length;
    setHint(`已提交 ${taskIds.length} 个任务，可在下方查看进度`);
    renderTasks();
    state.pollFailures = 0;
    clearPolling();
    poll();
    if (convertBtnLabel) convertBtnLabel.textContent = previousLabel;
  } catch (error) {
    renderTargets();
    setHint(error.message, true);
    toast(error.message, true);
  }
}
