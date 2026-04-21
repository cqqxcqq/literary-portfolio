/* ═══════════════════════════════════════════════════
   Literary Portfolio — JavaScript
   ═══════════════════════════════════════════════════ */

document.addEventListener('DOMContentLoaded', function () {

    // ─── Drag & Drop Upload ────────────────────────

    const dropZone = document.getElementById('drop-zone');
    const fileInput = document.getElementById('file-input');
    const uploadForm = document.getElementById('upload-form');

    if (dropZone && fileInput && uploadForm) {
        // Click to upload
        dropZone.addEventListener('click', function (e) {
            if (e.target.tagName !== 'LABEL' && e.target.tagName !== 'INPUT') {
                fileInput.click();
            }
        });

        // File selected
        fileInput.addEventListener('change', function () {
            if (this.files.length > 0) {
                showUploadProgress(this.files.length);
                uploadForm.submit();
            }
        });

        // Drag events
        ['dragenter', 'dragover'].forEach(event => {
            dropZone.addEventListener(event, function (e) {
                e.preventDefault();
                e.stopPropagation();
                dropZone.classList.add('dragover');
            });
        });

        ['dragleave', 'drop'].forEach(event => {
            dropZone.addEventListener(event, function (e) {
                e.preventDefault();
                e.stopPropagation();
                dropZone.classList.remove('dragover');
            });
        });

        dropZone.addEventListener('drop', function (e) {
            const files = e.dataTransfer.files;
            if (files.length > 0) {
                fileInput.files = files;
                showUploadProgress(files.length);
                uploadForm.submit();
            }
        });
    }

    function showUploadProgress(count) {
        if (dropZone) {
            dropZone.innerHTML = `
                <div class="upload-icon" style="animation: pulse 1s infinite">↑</div>
                <p class="upload-text">正在上传 ${count} 个文件……</p>
            `;
        }
    }

    // ─── Flash message auto-dismiss ────────────────

    const flashes = document.querySelectorAll('.flash');
    flashes.forEach(flash => {
        setTimeout(() => {
            flash.style.opacity = '0';
            flash.style.transform = 'translateY(-10px)';
            flash.style.transition = 'all 0.3s ease';
            setTimeout(() => flash.remove(), 300);
        }, 4000);
    });

    // ─── Stats mini (sidebar) ──────────────────────

    const statsMini = document.getElementById('stats-mini');
    if (statsMini) {
        fetch('/api/stats')
            .then(res => res.json())
            .then(data => {
                statsMini.innerHTML = `
                    <span class="stat-item">${data.total_works} 篇 · ${data.total_chars.toLocaleString()} 字</span>
                `;
            })
            .catch(() => {
                statsMini.innerHTML = '<span class="stat-item">—</span>';
            });
    }

    // ─── Drag reorder (export page) ────────────────

    const exportList = document.getElementById('export-works-list');
    if (exportList) {
        let dragItem = null;

        exportList.querySelectorAll('.export-work-item').forEach(item => {
            const handle = item.querySelector('.export-work-handle');
            if (!handle) return;

            handle.addEventListener('mousedown', function () {
                dragItem = item;
                item.style.opacity = '0.5';
            });
        });

        document.addEventListener('mouseup', function () {
            if (dragItem) {
                dragItem.style.opacity = '1';
                dragItem = null;
            }
        });

        // Simple sort by dragging (basic implementation)
        exportList.addEventListener('dragover', function (e) {
            e.preventDefault();
        });
    }

    // ─── Smooth page transitions ───────────────────

    // Add a subtle entrance animation to main content
    const mainContent = document.querySelector('.main-content');
    if (mainContent) {
        mainContent.style.opacity = '0';
        mainContent.style.transform = 'translateY(8px)';
        requestAnimationFrame(() => {
            mainContent.style.transition = 'opacity 0.35s ease, transform 0.35s ease';
            mainContent.style.opacity = '1';
            mainContent.style.transform = 'translateY(0)';
        });
    }

    // ─── Textarea auto-height ──────────────────────

    document.querySelectorAll('.paste-textarea, .content-editor').forEach(textarea => {
        textarea.addEventListener('input', function () {
            this.style.height = 'auto';
            this.style.height = Math.min(this.scrollHeight, 500) + 'px';
        });
    });

    // ─── Keyboard shortcut ─────────────────────────

    document.addEventListener('keydown', function (e) {
        // Ctrl/Cmd + E = export
        if ((e.ctrlKey || e.metaKey) && e.key === 'e') {
            e.preventDefault();
            window.location.href = '/export';
        }
    });

    // ─── Theme: Force Ink (水墨) ──────────────────────
    // Always apply ink theme, remove any existing theme
    document.body.removeAttribute('data-theme');
    document.body.classList.remove('dark-mode');
    document.body.setAttribute('data-theme', 'ink');
    localStorage.setItem('literary_theme', 'ink');

});