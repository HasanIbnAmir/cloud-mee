(() => {
  'use strict';

  function formatBytes(bytes) {
    if (!Number.isFinite(bytes) || bytes < 0) return '0 B';
    const units = ['B', 'KB', 'MB', 'GB'];
    let size = bytes;
    let idx = 0;
    while (size >= 1024 && idx < units.length - 1) {
      size /= 1024;
      idx += 1;
    }
    return idx === 0 ? `${Math.round(size)} ${units[idx]}` : `${size.toFixed(1)} ${units[idx]}`;
  }

  function formatDuration(seconds) {
    const clamped = Math.max(0, Math.floor(seconds));
    const hrs = Math.floor(clamped / 3600);
    const mins = Math.floor((clamped % 3600) / 60);
    const secs = clamped % 60;
    if (hrs > 0) {
      return `${hrs}:${String(mins).padStart(2, '0')}:${String(secs).padStart(2, '0')}`;
    }
    return `${String(mins).padStart(2, '0')}:${String(secs).padStart(2, '0')}`;
  }

  function getCsrfToken() {
    const input = document.querySelector('input[name="csrfmiddlewaretoken"]');
    if (input && input.value) return input.value;
    const match = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
    return match ? decodeURIComponent(match[1]) : '';
  }

  async function copyToClipboard(text, button) {
    const originalLabel = button.dataset.originalLabel || button.textContent.trim();
    button.dataset.originalLabel = originalLabel;

    let copied = false;
    if (navigator.clipboard && window.isSecureContext) {
      try {
        await navigator.clipboard.writeText(text);
        copied = true;
      } catch (_) {
        copied = false;
      }
    }

    if (!copied) {
      const temp = document.createElement('textarea');
      temp.value = text;
      temp.setAttribute('readonly', '');
      temp.style.position = 'fixed';
      temp.style.left = '-9999px';
      document.body.appendChild(temp);
      temp.select();
      try {
        copied = document.execCommand('copy');
      } catch (_) {
        copied = false;
      }
      document.body.removeChild(temp);
    }

    if (copied && button) {
      button.textContent = 'Copied!';
      window.setTimeout(() => {
        button.textContent = originalLabel;
      }, 2000);
    }
  }

  function startCountdown({ remainingSeconds, totalSeconds, textEl, chipEl, barEl, onExpire }) {
    const deadlineMs = Date.now() + Math.max(0, remainingSeconds) * 1000;
    const safeTotal = Math.max(1, totalSeconds || remainingSeconds || 600);
    let stopped = false;

    function renderTick() {
      if (stopped) return;
      const leftMs = deadlineMs - Date.now();
      const leftSecs = Math.max(0, Math.ceil(leftMs / 1000));
      const pct = Math.max(0, Math.min(100, (leftMs / (safeTotal * 1000)) * 100));

      if (textEl) textEl.textContent = `${formatDuration(leftSecs)} left`;
      if (barEl) barEl.style.width = `${pct.toFixed(2)}%`;

      const urgencyClass = leftSecs <= 60 ? 'is-danger' : leftSecs <= 120 ? 'is-warning' : '';
      [chipEl, barEl].forEach((el) => {
        if (!el) return;
        el.classList.remove('is-warning', 'is-danger');
        if (urgencyClass) el.classList.add(urgencyClass);
      });

      if (leftSecs <= 0) {
        stopped = true;
        window.clearInterval(intervalId);
        if (typeof onExpire === 'function') onExpire();
      }
    }

    renderTick();
    const intervalId = window.setInterval(renderTick, 500);

    return () => {
      stopped = true;
      window.clearInterval(intervalId);
    };
  }

  // Generic [data-copy-target] & [data-copy-text] buttons
  document.querySelectorAll('[data-copy-target]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const target = document.getElementById(btn.dataset.copyTarget);
      if (target && target.value) {
        copyToClipboard(target.value, btn);
      }
    });
  });

  document.querySelectorAll('[data-copy-text]').forEach((btn) => {
    btn.addEventListener('click', () => {
      if (btn.dataset.copyText) {
        copyToClipboard(btn.dataset.copyText, btn);
      }
    });
  });

  // =========================================================================
  // 6-Digit Receive Code Bar Controller
  // =========================================================================
  const pickupForm = document.getElementById('pickup-form');
  if (pickupForm) {
    const pickupInput = document.getElementById('pickup-code-input');
    const pickupBtn = document.getElementById('pickup-submit-btn');
    const pickupError = document.getElementById('pickup-error');
    const pickupUrl = pickupForm.dataset.pickupUrl;

    function formatDigits(raw) {
      const digits = (raw || '').replace(/\D/g, '').slice(0, 6);
      if (digits.length > 3) {
        return `${digits.slice(0, 3)} ${digits.slice(3)}`;
      }
      return digits;
    }

    function showPickupError(msg) {
      pickupError.textContent = msg;
      pickupError.classList.remove('hidden');
    }

    function clearPickupError() {
      pickupError.textContent = '';
      pickupError.classList.add('hidden');
    }

    pickupInput.addEventListener('input', () => {
      clearPickupError();
      pickupInput.value = formatDigits(pickupInput.value);
    });

    pickupForm.addEventListener('submit', async (e) => {
      e.preventDefault();
      clearPickupError();
      const digits = pickupInput.value.replace(/\D/g, '');
      if (digits.length !== 6) {
        showPickupError('Please enter all 6 digits.');
        pickupInput.focus();
        return;
      }

      pickupBtn.disabled = true;
      pickupBtn.textContent = 'Opening...';
      try {
        const res = await fetch(pickupUrl, {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            'X-CSRFToken': getCsrfToken(),
          },
          credentials: 'same-origin',
          body: JSON.stringify({ code: digits }),
        });
        const data = await res.json().catch(() => ({}));
        if (res.ok && data.share_url) {
          window.location.href = data.share_url;
          return;
        }
        showPickupError(data.error || 'Transfer not found.');
      } catch (_) {
        showPickupError('Network error while checking code. Please try again.');
      } finally {
        pickupBtn.disabled = false;
        pickupBtn.textContent = 'Receive';
      }
    });
  }

  // =========================================================================
  // Upload & Text Snippet Page Controller (Batch + Ctrl+V Paste + Text Mode)
  // =========================================================================
  const uploadApp = document.getElementById('upload-app');
  if (uploadApp) {
    const uploadUrl = uploadApp.dataset.uploadUrl;
    const textUrl = uploadApp.dataset.textUrl;
    const maxBytes = Number(uploadApp.dataset.maxBytes || 100 * 1024 * 1024);
    const maxMb = Number(uploadApp.dataset.maxMb || 100);
    const maxFiles = Number(uploadApp.dataset.maxFiles || 25);
    const maxTextChars = Number(uploadApp.dataset.maxTextChars || 200000);

    const form = document.getElementById('upload-form');
    const modeInput = document.getElementById('send-mode-input');
    const tabFiles = document.getElementById('tab-files');
    const tabText = document.getElementById('tab-text');
    const panelFiles = document.getElementById('panel-files');
    const panelText = document.getElementById('panel-text');
    const burnLabelTitle = document.getElementById('burn-label-title');
    const burnLabelHint = document.getElementById('burn-label-hint');

    const fileInput = document.getElementById('file-input');
    const dropzone = document.getElementById('dropzone');
    const alertBox = document.getElementById('alert-box');
    const pasteToast = document.getElementById('paste-toast');

    const selectedPanel = document.getElementById('selected-files-panel');
    const selectedCountLabel = document.getElementById('selected-count-label');
    const selectedTotalSize = document.getElementById('selected-total-size');
    const selectedFilesList = document.getElementById('selected-files-list');
    const addMoreBtn = document.getElementById('add-more-btn');
    const clearAllBtn = document.getElementById('clear-all-btn');

    const textTitleInput = document.getElementById('text-title-input');
    const textContentInput = document.getElementById('text-content-input');
    const textCharCounter = document.getElementById('text-char-counter');

    const progressPanel = document.getElementById('progress-panel');
    const progressStatus = document.getElementById('progress-status');
    const progressPercent = document.getElementById('progress-percent');
    const progressBar = document.getElementById('progress-bar');
    const progressBytes = document.getElementById('progress-bytes');
    const cancelUploadBtn = document.getElementById('cancel-upload-btn');
    const submitBtn = document.getElementById('upload-submit-btn');

    const resultPanel = document.getElementById('result-panel');
    const resultPickupCode = document.getElementById('result-pickup-code');
    const copyCodeBtn = document.getElementById('copy-code-btn');
    const resultCountdownText = document.getElementById('result-countdown-text');
    const resultCountdownChip = document.getElementById('result-countdown-chip');
    const resultTimerBar = document.getElementById('result-timer-bar');
    const resultFileName = document.getElementById('result-file-name');
    const resultFileSize = document.getElementById('result-file-size');
    const resultCountBadge = document.getElementById('result-count-badge');
    const resultBurnBadge = document.getElementById('result-burn-badge');
    const resultFilesPreview = document.getElementById('result-files-preview');
    const shareUrlInput = document.getElementById('share-url-input');
    const copyLinkBtn = document.getElementById('copy-link-btn');
    const openShareLink = document.getElementById('open-share-link');
    const resultQrImg = document.getElementById('result-qr-img');
    const deleteNowBtn = document.getElementById('delete-now-btn');
    const uploadAnotherBtn = document.getElementById('upload-another-btn');
    const resultGoneOverlay = document.getElementById('result-gone-overlay');
    const resultGoneMessage = document.getElementById('result-gone-message');
    const goneUploadAnotherBtn = document.getElementById('gone-upload-another-btn');

    let currentMode = 'files'; // 'files' | 'text'
    let selectedItems = [];
    let nextItemId = 1;
    let activeXhr = null;
    let stopTimer = null;
    let currentDeleteUrl = null;
    let currentPickupCodeRaw = '';
    let pasteToastTimer = null;

    function showError(message) {
      alertBox.textContent = message;
      alertBox.classList.remove('hidden');
    }

    function clearError() {
      alertBox.textContent = '';
      alertBox.classList.add('hidden');
    }

    function showPasteToast(message) {
      pasteToast.textContent = message;
      pasteToast.classList.remove('hidden');
      if (pasteToastTimer) window.clearTimeout(pasteToastTimer);
      pasteToastTimer = window.setTimeout(() => {
        pasteToast.classList.add('hidden');
      }, 3200);
    }

    function updateSubmitState() {
      if (currentMode === 'text') {
        const hasText = textContentInput.value.trim().length > 0;
        submitBtn.disabled = !hasText;
        submitBtn.textContent = 'Share Text & Generate Code';
      } else {
        const count = selectedItems.length;
        submitBtn.disabled = count === 0;
        submitBtn.textContent =
          count <= 1
            ? 'Generate Share Link & Code'
            : `Upload ${count} Files & Generate Code`;
      }
    }

    function setMode(mode) {
      currentMode = mode === 'text' ? 'text' : 'files';
      modeInput.value = currentMode;
      clearError();

      const isText = currentMode === 'text';
      tabFiles.classList.toggle('is-active', !isText);
      tabFiles.setAttribute('aria-selected', String(!isText));
      tabText.classList.toggle('is-active', isText);
      tabText.setAttribute('aria-selected', String(isText));

      panelFiles.classList.toggle('hidden', isText);
      panelText.classList.toggle('hidden', !isText);

      if (isText) {
        burnLabelTitle.textContent = 'Delete after first view';
        burnLabelHint.textContent = 'One-time secret that self-destructs as soon as the recipient reveals it';
      } else {
        burnLabelTitle.textContent = 'Delete after first download';
        burnLabelHint.textContent = 'One-time link that self-destructs right after the file or ZIP is downloaded';
      }

      updateSubmitState();
    }

    tabFiles.addEventListener('click', () => setMode('files'));
    tabText.addEventListener('click', () => {
      setMode('text');
      textContentInput.focus();
    });

    textContentInput.addEventListener('input', () => {
      clearError();
      const len = textContentInput.value.length;
      textCharCounter.textContent = `${len.toLocaleString()} / ${maxTextChars.toLocaleString()}`;
      updateSubmitState();
    });

    function totalSelectedBytes() {
      return selectedItems.reduce((sum, item) => sum + item.file.size, 0);
    }

    function fileFingerprint(file) {
      return `${file.name}::${file.size}::${file.lastModified}`;
    }

    function clearAllFiles() {
      selectedItems.forEach((item) => {
        if (item.thumbUrl) URL.revokeObjectURL(item.thumbUrl);
      });
      selectedItems = [];
      fileInput.value = '';
      renderSelectedTray();
    }

    function removeFileById(id) {
      const idx = selectedItems.findIndex((item) => item.id === id);
      if (idx === -1) return;
      const [removed] = selectedItems.splice(idx, 1);
      if (removed.thumbUrl) URL.revokeObjectURL(removed.thumbUrl);
      clearError();
      renderSelectedTray();
    }

    function addFiles(fileList) {
      clearError();
      const incoming = Array.from(fileList || []);
      if (incoming.length === 0) return 0;

      const existingKeys = new Set(selectedItems.map((item) => fileFingerprint(item.file)));
      let runningBytes = totalSelectedBytes();
      const errors = [];
      let addedCount = 0;

      for (const file of incoming) {
        if (file.size <= 0) {
          errors.push(`Skipped empty file "${file.name}".`);
          continue;
        }
        const key = fileFingerprint(file);
        if (existingKeys.has(key)) {
          continue;
        }
        if (selectedItems.length >= maxFiles) {
          errors.push(`Limit reached: you can upload up to ${maxFiles} files per batch.`);
          break;
        }
        if (runningBytes + file.size > maxBytes) {
          errors.push(`"${file.name}" skipped: total batch size cannot exceed ${maxMb} MB.`);
          continue;
        }

        const isRasterImage = /^image\/(png|jpeg|gif|webp)$/i.test(file.type);
        const thumbUrl = isRasterImage ? URL.createObjectURL(file) : null;
        selectedItems.push({
          id: nextItemId++,
          file,
          thumbUrl,
        });
        existingKeys.add(key);
        runningBytes += file.size;
        addedCount += 1;
      }

      if (errors.length > 0) {
        showError(errors[0]);
      }

      fileInput.value = '';
      renderSelectedTray();
      return addedCount;
    }

    function renderSelectedTray() {
      const count = selectedItems.length;
      if (count === 0) {
        selectedPanel.classList.add('hidden');
        dropzone.classList.remove('hidden');
        selectedFilesList.innerHTML = '';
        updateSubmitState();
        return;
      }

      dropzone.classList.add('hidden');
      selectedPanel.classList.remove('hidden');

      const totalBytes = totalSelectedBytes();
      selectedCountLabel.textContent = count === 1 ? '1 file selected' : `${count} files selected`;
      selectedTotalSize.textContent = `${formatBytes(totalBytes)} / ${maxMb} MB`;
      addMoreBtn.disabled = count >= maxFiles;

      selectedFilesList.innerHTML = '';
      const fragment = document.createDocumentFragment();

      selectedItems.forEach((item) => {
        const li = document.createElement('li');
        li.className = 'selected-file-item';

        const left = document.createElement('div');
        left.className = 'file-preview-left';

        if (item.thumbUrl) {
          const img = document.createElement('img');
          img.className = 'file-thumb';
          img.src = item.thumbUrl;
          img.alt = item.file.name;
          left.appendChild(img);
        } else {
          const badge = document.createElement('div');
          badge.className = 'file-type-badge';
          badge.setAttribute('aria-hidden', 'true');
          badge.innerHTML =
            '<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/></svg>';
          left.appendChild(badge);
        }

        const meta = document.createElement('div');
        meta.className = 'file-meta';

        const nameEl = document.createElement('div');
        nameEl.className = 'file-name';
        nameEl.textContent = item.file.name;

        const sizeEl = document.createElement('div');
        sizeEl.className = 'file-size';
        sizeEl.textContent = `${formatBytes(item.file.size)}${item.file.type ? ` · ${item.file.type}` : ''}`;

        meta.appendChild(nameEl);
        meta.appendChild(sizeEl);
        left.appendChild(meta);

        const removeBtn = document.createElement('button');
        removeBtn.type = 'button';
        removeBtn.className = 'icon-remove-btn';
        removeBtn.setAttribute('aria-label', `Remove ${item.file.name}`);
        removeBtn.textContent = '×';
        removeBtn.addEventListener('click', () => removeFileById(item.id));

        li.appendChild(left);
        li.appendChild(removeBtn);
        fragment.appendChild(li);
      });

      selectedFilesList.appendChild(fragment);
      updateSubmitState();
    }

    function showShareResult(data) {
      form.classList.add('hidden');
      resultPanel.classList.remove('hidden');
      resultGoneOverlay.classList.add('hidden');
      pasteToast.classList.add('hidden');

      currentPickupCodeRaw = data.pickup_code || '';
      resultPickupCode.textContent = data.formatted_pickup_code || data.pickup_code || '------';

      resultFileName.textContent = data.display_title || data.original_name;
      resultFileSize.textContent = data.formatted_size;

      if (data.is_text) {
        resultCountBadge.textContent = `${data.line_count || 1} line${data.line_count === 1 ? '' : 's'} · Text`;
        resultCountBadge.classList.remove('hidden');
      } else if (data.is_batch) {
        resultCountBadge.textContent = `${data.file_count} files · ZIP ready`;
        resultCountBadge.classList.remove('hidden');
      } else {
        resultCountBadge.classList.add('hidden');
      }

      if (data.burn_after_download) {
        resultBurnBadge.textContent = data.is_text ? 'One-time secret' : 'One-time download';
        resultBurnBadge.classList.remove('hidden');
      } else {
        resultBurnBadge.classList.add('hidden');
      }

      resultFilesPreview.innerHTML = '';
      if (data.is_batch && Array.isArray(data.files) && data.files.length > 0) {
        data.files.slice(0, 8).forEach((f) => {
          const chip = document.createElement('span');
          chip.className = 'result-batch-chip';
          chip.textContent = f.original_name;
          resultFilesPreview.appendChild(chip);
        });
        if (data.files.length > 8) {
          const more = document.createElement('span');
          more.className = 'result-batch-chip';
          more.textContent = `+${data.files.length - 8} more`;
          resultFilesPreview.appendChild(more);
        }
        resultFilesPreview.classList.remove('hidden');
      } else {
        resultFilesPreview.classList.add('hidden');
      }

      shareUrlInput.value = data.share_url;
      openShareLink.href = data.share_url;
      resultQrImg.src = data.qr_url;
      currentDeleteUrl = data.delete_url;

      if (stopTimer) stopTimer();
      stopTimer = startCountdown({
        remainingSeconds: data.remaining_seconds,
        totalSeconds: data.total_lifetime_seconds,
        textEl: resultCountdownText,
        chipEl: resultCountdownChip,
        barEl: resultTimerBar,
        onExpire: () => markResultGone('Time is up — this transfer has been automatically deleted.'),
      });
    }

    function resetToUploadForm() {
      if (stopTimer) {
        stopTimer();
        stopTimer = null;
      }
      currentDeleteUrl = null;
      currentPickupCodeRaw = '';
      resultPanel.classList.add('hidden');
      resultGoneOverlay.classList.add('hidden');
      deleteNowBtn.disabled = false;
      deleteNowBtn.textContent = 'Delete Now';
      copyLinkBtn.disabled = false;
      copyCodeBtn.disabled = false;
      form.classList.remove('hidden');
      progressPanel.classList.add('hidden');
      clearError();
      clearAllFiles();
      textTitleInput.value = '';
      textContentInput.value = '';
      textCharCounter.textContent = `0 / ${maxTextChars.toLocaleString()}`;
      updateSubmitState();
    }

    function markResultGone(message) {
      if (stopTimer) {
        stopTimer();
        stopTimer = null;
      }
      resultGoneMessage.textContent = message;
      resultGoneOverlay.classList.remove('hidden');
      deleteNowBtn.disabled = true;
      copyLinkBtn.disabled = true;
      copyCodeBtn.disabled = true;
      resultCountdownText.textContent = 'Expired';
      resultTimerBar.style.width = '0%';
    }

    // =======================================================================
    // Ctrl+V Clipboard Paste for Screenshots & Files
    // =======================================================================
    function makeTimestampedClipboardFile(file, index) {
      const genericName = !file.name || /^image\.(png|jpe?g|webp|gif)$/i.test(file.name) || file.name === 'blob';
      if (!genericName) return file;

      const now = new Date();
      const pad = (n) => String(n).padStart(2, '0');
      const stamp = `${now.getFullYear()}${pad(now.getMonth() + 1)}${pad(now.getDate())}-${pad(now.getHours())}${pad(now.getMinutes())}${pad(now.getSeconds())}`;
      const extMap = {
        'image/png': 'png',
        'image/jpeg': 'jpg',
        'image/gif': 'gif',
        'image/webp': 'webp',
      };
      const ext = extMap[file.type] || 'png';
      const suffix = index > 0 ? `-${index + 1}` : '';
      const newName = `screenshot-${stamp}${suffix}.${ext}`;
      return new File([file], newName, {
        type: file.type || 'image/png',
        lastModified: Date.now() + index,
      });
    }

    document.addEventListener('paste', (e) => {
      // Only handle paste while the send form is visible
      if (form.classList.contains('hidden')) return;

      const clipboardData = e.clipboardData || window.clipboardData;
      if (!clipboardData) return;

      const pastedFiles = [];
      if (clipboardData.items && clipboardData.items.length > 0) {
        for (const item of Array.from(clipboardData.items)) {
          if (item.kind === 'file') {
            const f = item.getAsFile();
            if (f) pastedFiles.push(f);
          }
        }
      } else if (clipboardData.files && clipboardData.files.length > 0) {
        pastedFiles.push(...Array.from(clipboardData.files));
      }

      if (pastedFiles.length === 0) {
        return; // Let normal text paste work in inputs/textarea
      }

      e.preventDefault();
      const namedFiles = pastedFiles.map((f, idx) => makeTimestampedClipboardFile(f, idx));
      if (currentMode !== 'files') {
        setMode('files');
      }
      const added = addFiles(namedFiles);
      if (added > 0) {
        const label = added === 1 ? namedFiles[0].name : `${added} files`;
        showPasteToast(`Pasted ${label} from clipboard.`);
      }
    });

    function wireDropTarget(el) {
      ['dragenter', 'dragover'].forEach((evtName) => {
        el.addEventListener(evtName, (e) => {
          e.preventDefault();
          e.stopPropagation();
          el.classList.add('is-dragover');
        });
      });

      ['dragleave', 'drop'].forEach((evtName) => {
        el.addEventListener(evtName, (e) => {
          e.preventDefault();
          e.stopPropagation();
          el.classList.remove('is-dragover');
        });
      });

      el.addEventListener('drop', (e) => {
        const files = e.dataTransfer && e.dataTransfer.files;
        if (files && files.length > 0) {
          addFiles(files);
        }
      });
    }

    ['dragover', 'drop'].forEach((evtName) => {
      window.addEventListener(evtName, (e) => {
        e.preventDefault();
      });
    });

    wireDropTarget(dropzone);
    wireDropTarget(selectedPanel);

    dropzone.addEventListener('click', () => fileInput.click());
    dropzone.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' || e.key === ' ') {
        e.preventDefault();
        fileInput.click();
      }
    });

    addMoreBtn.addEventListener('click', () => fileInput.click());
    clearAllBtn.addEventListener('click', () => {
      clearError();
      clearAllFiles();
    });

    fileInput.addEventListener('change', () => {
      if (fileInput.files && fileInput.files.length > 0) {
        addFiles(fileInput.files);
      }
    });

    uploadAnotherBtn.addEventListener('click', resetToUploadForm);
    goneUploadAnotherBtn.addEventListener('click', resetToUploadForm);

    copyLinkBtn.addEventListener('click', () => {
      if (shareUrlInput.value) {
        copyToClipboard(shareUrlInput.value, copyLinkBtn);
      }
    });

    copyCodeBtn.addEventListener('click', () => {
      if (currentPickupCodeRaw) {
        copyToClipboard(currentPickupCodeRaw, copyCodeBtn);
      }
    });

    cancelUploadBtn.addEventListener('click', () => {
      if (activeXhr) {
        activeXhr.abort();
      }
    });

    deleteNowBtn.addEventListener('click', async () => {
      if (!currentDeleteUrl) return;
      deleteNowBtn.disabled = true;
      deleteNowBtn.textContent = 'Deleting...';
      try {
        const res = await fetch(currentDeleteUrl, {
          method: 'POST',
          headers: { 'X-CSRFToken': getCsrfToken() },
          credentials: 'same-origin',
        });
        if (!res.ok) {
          throw new Error('Could not delete transfer.');
        }
        markResultGone('Permanently deleted from Cloud Mee.');
      } catch (err) {
        showError(err.message || 'Could not delete transfer.');
        deleteNowBtn.disabled = false;
        deleteNowBtn.textContent = 'Delete Now';
      }
    });

    async function submitTextSnippet() {
      const content = textContentInput.value;
      if (!content.trim()) {
        showError('Please enter some text or code first.');
        return;
      }

      const selectedExpiry = form.querySelector('input[name="expiry_minutes"]:checked');
      const burnCheckbox = document.getElementById('burn-after-download');

      submitBtn.disabled = true;
      submitBtn.textContent = 'Generating code...';

      try {
        const res = await fetch(textUrl, {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            'X-CSRFToken': getCsrfToken(),
          },
          credentials: 'same-origin',
          body: JSON.stringify({
            text_title: textTitleInput.value.trim(),
            text_content: content,
            expiry_minutes: selectedExpiry ? selectedExpiry.value : '10',
            burn_after_download: Boolean(burnCheckbox && burnCheckbox.checked),
          }),
        });
        const data = await res.json().catch(() => ({}));
        if (res.ok && data.share_url) {
          showShareResult(data);
        } else {
          showError(data.error || 'Could not create text snippet.');
          updateSubmitState();
        }
      } catch (_) {
        showError('Network error while saving text. Please try again.');
        updateSubmitState();
      }
    }

    function submitFilesBatch() {
      if (selectedItems.length === 0) {
        showError('Please select at least one file first.');
        return;
      }

      const formData = new FormData();
      selectedItems.forEach((item) => {
        formData.append('files', item.file, item.file.name);
      });

      const selectedExpiry = form.querySelector('input[name="expiry_minutes"]:checked');
      if (selectedExpiry) {
        formData.append('expiry_minutes', selectedExpiry.value);
      }
      const burnCheckbox = document.getElementById('burn-after-download');
      if (burnCheckbox && burnCheckbox.checked) {
        formData.append('burn_after_download', '1');
      }

      const totalBytes = totalSelectedBytes();
      const count = selectedItems.length;

      progressPanel.classList.remove('hidden');
      progressStatus.textContent = count === 1 ? 'Uploading file...' : `Uploading ${count} files...`;
      progressPercent.textContent = '0%';
      progressBar.style.width = '0%';
      progressBytes.textContent = `0 B / ${formatBytes(totalBytes)}`;
      submitBtn.disabled = true;
      addMoreBtn.disabled = true;
      clearAllBtn.disabled = true;

      const xhr = new XMLHttpRequest();
      activeXhr = xhr;
      xhr.open('POST', uploadUrl, true);
      xhr.setRequestHeader('X-CSRFToken', getCsrfToken());
      xhr.setRequestHeader('X-Requested-With', 'XMLHttpRequest');

      xhr.upload.onprogress = (evt) => {
        if (!evt.lengthComputable) return;
        const pct = Math.min(100, Math.round((evt.loaded / evt.total) * 100));
        progressBar.style.width = `${pct}%`;
        progressPercent.textContent = `${pct}%`;
        progressBytes.textContent = `${formatBytes(evt.loaded)} / ${formatBytes(evt.total)}`;
        if (pct >= 100) {
          progressStatus.textContent = 'Generating secure link & code...';
        }
      };

      const finishUi = () => {
        activeXhr = null;
        progressPanel.classList.add('hidden');
        addMoreBtn.disabled = selectedItems.length >= maxFiles;
        clearAllBtn.disabled = false;
      };

      xhr.onload = () => {
        finishUi();
        let data = {};
        try {
          data = JSON.parse(xhr.responseText || '{}');
        } catch (_) {
          data = {};
        }

        if (xhr.status >= 200 && xhr.status < 300 && data.share_url) {
          showShareResult(data);
        } else {
          updateSubmitState();
          showError(data.error || 'Upload failed. Please try again.');
        }
      };

      xhr.onerror = () => {
        finishUi();
        updateSubmitState();
        showError('Network error while uploading. Please try again.');
      };

      xhr.onabort = () => {
        finishUi();
        updateSubmitState();
        showError('Upload cancelled.');
      };

      xhr.send(formData);
    }

    form.addEventListener('submit', (e) => {
      e.preventDefault();
      clearError();
      if (currentMode === 'text') {
        submitTextSnippet();
      } else {
        submitFilesBatch();
      }
    });
  }

  // =========================================================================
  // Share / Download Page Controller + Text Reveal + Batch Image Lightbox
  // =========================================================================
  const sharePage = document.getElementById('share-page');
  if (sharePage) {
    const activeView = document.getElementById('share-active-view');
    const expiredView = document.getElementById('share-expired-view');
    const expiredTitle = document.getElementById('share-expired-title');
    const expiredDesc = document.getElementById('share-expired-desc');
    const countdownText = document.getElementById('share-countdown-text');
    const countdownChip = document.getElementById('share-countdown-chip');
    const timerBar = document.getElementById('share-timer-bar');
    const downloadBtn = document.getElementById('download-file-btn');
    const deleteBtn = document.getElementById('share-delete-btn');

    const copyTextBtn = document.getElementById('copy-text-btn');
    const sharedTextBody = document.getElementById('shared-text-body');
    const revealTextBtn = document.getElementById('reveal-text-btn');
    const burnTextGate = document.getElementById('burn-text-gate');
    const revealedTextContainer = document.getElementById('revealed-text-container');

    const remainingSeconds = Number(sharePage.dataset.remainingSeconds || 0);
    const totalSeconds = Number(sharePage.dataset.totalSeconds || 600);
    const isBurn = sharePage.dataset.burn === 'true';
    const isText = sharePage.dataset.isText === 'true';
    const revealUrl = sharePage.dataset.revealUrl;
    const deleteUrl = sharePage.dataset.deleteUrl;

    let textAlreadyRevealed = false;

    function showExpired(title, desc) {
      if (stopShareTimer) {
        stopShareTimer();
        stopShareTimer = null;
      }
      if (title) expiredTitle.textContent = title;
      if (desc) expiredDesc.textContent = desc;
      activeView.classList.add('hidden');
      expiredView.classList.remove('hidden');
    }

    let stopShareTimer = startCountdown({
      remainingSeconds,
      totalSeconds,
      textEl: countdownText,
      chipEl: countdownChip,
      barEl: timerBar,
      onExpire: () => {
        if (textAlreadyRevealed) return;
        showExpired(
          'This transfer has expired',
          'The countdown reached zero and everything has been permanently deleted from Cloud Mee.'
        );
      },
    });

    if (copyTextBtn && sharedTextBody) {
      copyTextBtn.addEventListener('click', () => {
        copyToClipboard(sharedTextBody.textContent || '', copyTextBtn);
      });
    }

    if (revealTextBtn && revealUrl) {
      revealTextBtn.addEventListener('click', async () => {
        revealTextBtn.disabled = true;
        revealTextBtn.textContent = 'Revealing...';
        try {
          const res = await fetch(revealUrl, {
            method: 'POST',
            headers: { 'X-CSRFToken': getCsrfToken() },
            credentials: 'same-origin',
          });
          const data = await res.json().catch(() => ({}));
          if (!res.ok) {
            showExpired(
              'Snippet no longer available',
              data.error || 'This one-time text snippet was already viewed or has expired.'
            );
            return;
          }
          textAlreadyRevealed = true;
          sharedTextBody.textContent = data.text_content || '';
          burnTextGate.classList.add('hidden');
          revealedTextContainer.classList.remove('hidden');
          if (stopShareTimer) {
            stopShareTimer();
            stopShareTimer = null;
          }
          countdownText.textContent = 'Deleted from server';
          timerBar.style.width = '0%';
        } catch (_) {
          revealTextBtn.disabled = false;
          revealTextBtn.textContent = 'Reveal One-Time Text';
        }
      });
    }

    if (downloadBtn && isBurn && !isText) {
      downloadBtn.addEventListener('click', () => {
        window.setTimeout(() => {
          showExpired(
            'Download started — transfer deleted',
            'This was a one-time link. Your download has started and all files have been erased from the server.'
          );
        }, 1200);
      });
    }

    if (deleteBtn && deleteUrl) {
      deleteBtn.addEventListener('click', async () => {
        deleteBtn.disabled = true;
        deleteBtn.textContent = 'Deleting...';
        try {
          const res = await fetch(deleteUrl, {
            method: 'POST',
            headers: { 'X-CSRFToken': getCsrfToken() },
            credentials: 'same-origin',
          });
          if (!res.ok) throw new Error('Delete failed');
          showExpired(
            'Transfer deleted',
            'You deleted this transfer early. Its share link and 6-digit code are no longer active.'
          );
        } catch (_) {
          deleteBtn.disabled = false;
          deleteBtn.textContent = 'Delete Now';
        }
      });
    }

    // Batch Image Gallery Lightbox
    const tiles = Array.from(document.querySelectorAll('.gallery-tile'));
    const lightbox = document.getElementById('lightbox-modal');
    if (tiles.length > 0 && lightbox) {
      const lbImg = document.getElementById('lightbox-img');
      const lbCaption = document.getElementById('lightbox-caption');
      const lbDownload = document.getElementById('lightbox-download');
      const lbClose = document.getElementById('lightbox-close');
      const lbPrev = document.getElementById('lightbox-prev');
      const lbNext = document.getElementById('lightbox-next');
      let currentIdx = 0;

      function openLightbox(idx) {
        currentIdx = (idx + tiles.length) % tiles.length;
        const tile = tiles[currentIdx];
        lbImg.src = tile.dataset.lightboxSrc;
        lbImg.alt = tile.dataset.lightboxName || '';
        lbCaption.textContent = `${tile.dataset.lightboxName || ''} (${currentIdx + 1} / ${tiles.length})`;
        if (lbDownload) lbDownload.href = tile.dataset.lightboxDownload || '#';
        lightbox.classList.remove('hidden');
        lbPrev.classList.toggle('hidden', tiles.length <= 1);
        lbNext.classList.toggle('hidden', tiles.length <= 1);
      }

      function closeLightbox() {
        lightbox.classList.add('hidden');
        lbImg.src = '';
      }

      tiles.forEach((tile, index) => {
        tile.addEventListener('click', () => openLightbox(index));
      });

      lbClose.addEventListener('click', closeLightbox);
      lbPrev.addEventListener('click', () => openLightbox(currentIdx - 1));
      lbNext.addEventListener('click', () => openLightbox(currentIdx + 1));

      lightbox.addEventListener('click', (e) => {
        if (e.target === lightbox) closeLightbox();
      });

      document.addEventListener('keydown', (e) => {
        if (lightbox.classList.contains('hidden')) return;
        if (e.key === 'Escape') closeLightbox();
        if (e.key === 'ArrowLeft') openLightbox(currentIdx - 1);
        if (e.key === 'ArrowRight') openLightbox(currentIdx + 1);
      });
    }
  }
})();
